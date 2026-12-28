"""The data folder: exports from other machines, read by the dashboard, written by `export`.

By default ~/.claude_usage. Every *.csv in it is read, so a folder synced between machines
(iCloud, Dropbox) needs no import at all. Files hold token counts, never message text.
"""
import datetime as dt
import hashlib
import os
import re
import socket
import tempfile
import time
import uuid
from collections.abc import Collection
from pathlib import Path

from . import history_logs, merge, report
from .shapes import LOCAL, ImportResult, Reply

NAME_MAX = 60
CHANGED = "can't read this file"


def machine_name(chosen: str | None = None) -> str:
    """The name this computer's exports carry: the chosen one, or a code that names nobody.

    The computer's own name is not used, because it often contains its owner's. Raises ValueError.
    """
    if chosen:
        name = " ".join(chosen.split())
        if not name.isprintable() or not 0 < len(name) <= NAME_MAX or name == LOCAL:
            raise ValueError(f"use a machine name of 1-{NAME_MAX} ordinary characters")
        return name
    node = uuid.getnode()
    seed = socket.gethostname() if node >> 40 & 1 else str(node)  # that bit marks a random number, new each time
    return "machine-" + hashlib.sha256(f"claude_usage\n{seed}".encode()).hexdigest()[:6]


def _file_part(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")[:NAME_MAX] or "machine"


def _write(path: Path, text: str) -> None:
    """Replace the file in one step, readable by this user only."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # mkstemp files are 0600; not *.csv, so never read
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def export(folder: Path, name: str, weeks: int | None = None, reader=None, now: float | None = None) -> tuple[Path, int]:
    """Write this computer's replies for other machines; returns (file, number of replies).

    An export of the same day is extended, never cut, so a shorter one can't lose history.
    Raises ValueError without replies and OSError when the file can't be written.
    """
    now = time.time() if now is None else now
    reader = reader or history_logs.LogReader()
    replies = reader.refresh(report.since(now, weeks) if weeks else 0.0)
    if not replies:
        raise ValueError(reader.error or "no replies in that time")
    path = folder / f"claude-usage_{_file_part(name)}_{dt.date.fromtimestamp(now)}.csv"
    if path.exists():
        replies = merge.combine(replies, merge.parse(path.read_bytes(), name).replies)
    _write(path, report.rows_csv(replies, name))
    return path, len(replies)


class Folder:
    """Reads the *.csv files in the data folder again whenever they change."""

    def __init__(self, path: Path, own_name: str):
        self.path, self.own_name = path, own_name
        self.replies: list[Reply] = []          # a new list after every change
        self.problems: list[ImportResult] = []  # refused files
        self._files: dict[str, tuple[tuple, merge.Parsed]] = {}

    def refresh(self) -> None:
        """Pick up new, changed and removed files. Never raises for a bad file or a missing folder."""
        try:
            entries = [(e.name, e.stat()) for e in os.scandir(self.path) if e.name.lower().endswith(".csv") and e.is_file()]
        except OSError:
            entries = []
        files = {}
        for name, info in entries:
            stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
            old = self._files.get(name)
            files[name] = old if old and old[0] == stamp else (stamp, self._read(name, info.st_size))
        if {n: s for n, (s, _) in files.items()} != {n: s for n, (s, _) in self._files.items()}:
            self.replies = merge.combine(*(p.replies for _, p in files.values()))
            self.problems = [ImportResult(n, error=p.error) for n, (_, p) in sorted(files.items()) if p.error]
        self._files = files

    def _read(self, name: str, size: int) -> merge.Parsed:
        try:
            with open(self.path / name, "rb") as f:
                return merge.parse(f.read(merge.MAX_BYTES + 1), self.own_name)
        except OSError:
            return merge.Parsed([], error=CHANGED)

    def add(self, name: str, data: bytes, known: Collection[str]) -> ImportResult:
        """Check an uploaded file and keep its rows in the folder, unless they are all known already."""
        parsed = merge.parse(data, self.own_name)
        if parsed.error:
            return ImportResult(name, error=parsed.error)
        result = merge.describe(name, parsed, known)
        if result.new:
            text = report.rows_csv(parsed.replies, self.own_name)
            code = hashlib.sha256(text.encode()).hexdigest()[:10]
            try:
                _write(self.path / f"import_{_file_part(result.name)}_{code}.csv", text)
            except OSError as e:
                return ImportResult(name, error=f"can't save it in the data folder ({type(e).__name__})")
        return result
