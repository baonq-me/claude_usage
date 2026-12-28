"""Reads Claude Code's local session logs: when, which model, how many tokens.

Read-only. Message text is never kept: only the fields of `Reply`, plus the message and
request ids needed to count each reply once. The first refresh reads every recent file; later
ones read only what was added.
"""
import datetime as dt
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from .shapes import Reply, reply_id

NO_LOGS = "no Claude Code logs found"
UNKNOWN = "unknown"
SYNTHETIC = "<synthetic>"   # lines Claude Code writes itself, no model was called
HOMES = re.compile(r"(?:/Users|/home|/export/home|[A-Za-z]:[\\/]Users)[\\/][^\\/]+[\\/]*", re.IGNORECASE)
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
TEXT_MAX = 300
_BUFFER = 1 << 20
_TAIL = 64                  # bytes before the offset that must be unchanged to read on from there

Key = tuple[str, str]       # (message.id, requestId)


def default_root() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base).expanduser() if base else Path.home() / ".claude") / "projects"


@dataclass
class _File:
    """What is remembered about one log file."""
    inode: int
    created: float
    size: int = -1
    mtime: int = -1         # nanoseconds
    offset: int = 0         # end of the last complete line read
    tail: int = 0           # hash of the bytes just before the offset
    replies: dict[Key, Reply] = field(default_factory=dict)


class LogReader:
    """Finds the replies in <root>/**/*.jsonl. Not thread-safe: use it from one thread."""

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root is not None else default_root()
        self.error: str | None = None
        self._files: dict[str, _File] = {}
        self._merged: list[Reply] | None = None

    def refresh(self, since: float) -> list[Reply]:
        """Replies at or after `since`, oldest first, each one once."""
        found = set()
        for path in self._paths():
            try:
                info = os.stat(path)
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            found.add(path)
            if path in self._files or info.st_mtime >= since:
                self._update(path, info)
        for path in self._files.keys() - found:
            del self._files[path]
            self._merged = None
        self.error = None if found else NO_LOGS
        if self._merged is None:
            self._merged = self._merge()
        return [r for r in self._merged if r.at >= since]

    def _paths(self):
        for folder, _, names in os.walk(self.root):  # unreadable folders are skipped
            for name in names:
                if name.endswith(".jsonl"):
                    yield os.path.join(folder, name)

    def _update(self, path: str, info: os.stat_result) -> None:
        """Read what is new in one file. A file that cannot be read keeps its last state."""
        known = self._files.get(path)
        if known and (known.inode, known.size, known.mtime) == (info.st_ino, info.st_size, info.st_mtime_ns):
            return
        try:
            with open(path, "rb", buffering=_BUFFER) as f:
                if not (known and known.inode == info.st_ino and _continues(f, known, info.st_size)):
                    # Linux has no st_birthtime; the modification time is the next best thing.
                    known = _File(info.st_ino, getattr(info, "st_birthtime", info.st_mtime))
                    self._files[path] = known
                self._merged = None
                f.seek(known.offset)
                for line in f:
                    if not line.endswith(b"\n"):
                        break  # still being written: read it again next time
                    known.offset += len(line)
                    if b'"usage"' in line:
                        _add(known.replies, line)
                known.tail = _tail(f, known.offset)
                known.size, known.mtime = info.st_size, info.st_mtime_ns
        except OSError:
            return

    def _merge(self) -> list[Reply]:
        """One reply per key across files. A resumed session copies lines into a new file."""
        merged: dict[Key, Reply] = {}
        for _, file in sorted(self._files.items(), key=lambda item: (item[1].created, item[0])):
            for key, reply in file.replies.items():
                old = merged.get(key)
                merged[key] = _combine(old, reply) if old else reply
        return sorted(merged.values(), key=lambda r: r.at)


def _continues(f, known: _File, size: int) -> bool:
    """True if the part already read is unchanged, so reading can go on from the offset."""
    return size > known.size and size >= known.offset and _tail(f, known.offset) == known.tail


def _tail(f, offset: int) -> int:
    start = max(0, offset - _TAIL)
    f.seek(start)
    return hash(f.read(offset - start))


def _combine(first: Reply, second: Reply) -> Reply:
    """The token counts of the fuller line, the time, session and project of the earlier one."""
    origin = second if second.at < first.at else first
    full = second if _tokens(second) > _tokens(first) else first
    return replace(full, at=origin.at, session=origin.session, project=origin.project)


def _tokens(r: Reply) -> tuple[int, int, int, int]:
    return r.output, r.input, r.cache_write, r.cache_read


def _add(replies: dict[Key, Reply], line: bytes) -> None:
    parsed = _parse(line)
    if parsed:
        key, reply = parsed
        old = replies.get(key)
        replies[key] = _combine(old, reply) if old else reply


def _parse(line: bytes) -> tuple[Key, Reply] | None:
    """The reply on one log line, or None if the line is something else or damaged."""
    try:
        data = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("type") != "assistant" or data.get("isApiErrorMessage"):
        return None
    message = data.get("message")
    if not isinstance(message, dict):
        return None
    ident, model, usage = message.get("id"), message.get("model"), message.get("usage")
    if not (ident and isinstance(ident, str) and model and isinstance(model, str)
            and usage and isinstance(usage, dict)) or model == SYNTHETIC:
        return None
    counts = [_count(usage.get(name)) for name in ("input_tokens", "output_tokens",
                                                   "cache_creation_input_tokens", "cache_read_input_tokens")]
    at = _time(data.get("timestamp"))
    if at is None or None in counts:
        return None
    request = data.get("requestId")
    key = ident, request if isinstance(request, str) else ""
    return key, Reply(at, _text(model), _text(data.get("sessionId")), _project(data.get("cwd")), *counts,
                      id=reply_id(*key))


def _count(value) -> int | None:
    """A token count; missing or null is 0, anything but a whole number >= 0 is None (damaged)."""
    if value is None:
        return 0
    return value if type(value) is int and 0 <= value < 10 ** 12 else None


def _time(value) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))  # Python 3.10 can't read "Z"
        return (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).timestamp()
    except (ValueError, OverflowError):
        return None


def _text(value) -> str:
    """A short label without control characters, so that every export can be read back."""
    if not value or not isinstance(value, str):
        return UNKNOWN
    value = CONTROL.sub(" ", value.encode("utf-8", "replace").decode())[:TEXT_MAX].strip()
    return sys.intern(value or UNKNOWN)


def _project(cwd) -> str:
    """The last folder name only, never the full path. A home folder is named after its user: "home"."""
    if not isinstance(cwd, str):
        return UNKNOWN
    parts = [p for p in (cwd.split("/") if cwd.startswith("/") else re.split(r"[\\/]", cwd)) if p]
    if HOMES.fullmatch(cwd) or cwd.rstrip("/\\") == str(Path.home()):
        return "home"
    return _text(parts[-1] if parts else None)
