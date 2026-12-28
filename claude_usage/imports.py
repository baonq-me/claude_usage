"""The data folder: exports from other machines, read by the dashboard, written by `export`.

By default ~/.claude_usage. Every *.csv in it is read, so a folder synced between machines
(iCloud, Dropbox) needs no import at all. Files hold token counts, never message text.
"""
import hashlib
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Collection
from pathlib import Path

from . import history_logs, merge, report
from .shapes import LOCAL, ImportResult, Reply

NAME_MAX = 60
CANT_READ = "can't read this file"


def _machine_seed() -> str:
    """Something that stays the same on one machine: its hardware or install id, else its address or name."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                                 capture_output=True, text=True, timeout=5).stdout
            found = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
            if found:
                return found.group(1)
        else:
            text = Path("/etc/machine-id").read_text().strip()
            if text:
                return text
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    node = uuid.getnode()
    return socket.gethostname() if node >> 40 & 1 else str(node)  # that bit marks a random number, new each time


def machine_name(chosen: str | None = None) -> str:
    """The name this computer's exports carry: the chosen one, or a code that names nobody.

    The computer's own name is not used, because it often contains its owner's. Raises ValueError.
    """
    if chosen:
        name = " ".join(chosen.split())
        if not name.isprintable() or not 0 < len(name) <= NAME_MAX or name == LOCAL:
            raise ValueError(f"use a machine name of 1-{NAME_MAX} ordinary characters")
        return name
    return "machine-" + hashlib.sha256(f"claude_usage\n{_machine_seed()}".encode()).hexdigest()[:6]


def _file_part(name: str) -> str:
    """The name as part of a file name; a short code keeps names apart that would look the same."""
    part = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")[:NAME_MAX]
    return part if part == name else f"{part or 'machine'}-{hashlib.sha256(name.encode()).hexdigest()[:6]}"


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


def _texts(replies: list[Reply], name: str) -> list[str]:
    """The replies as one CSV text, or several when one would be too large to read back."""
    text = report.rows_csv(replies, name)
    if len(text.encode()) <= merge.MAX_BYTES or len(replies) < 2:
        return [text]
    half = len(replies) // 2
    return _texts(replies[:half], name) + _texts(replies[half:], name)


def export(folder: Path, name: str, weeks: int | None = None, reader=None, now: float | None = None) -> tuple[Path, int]:
    """Write this computer's replies for other machines; returns (file, number of replies in it).

    There is one file per machine. A new export extends it and never cuts it, so it also keeps
    replies whose logs are gone. Raises ValueError without replies, or when an earlier file can't
    be read (it is left alone), and OSError when the folder can't be written.
    """
    now = time.time() if now is None else now
    reader = reader or history_logs.LogReader()
    replies = reader.refresh(report.since(now, weeks) if weeks else 0.0)
    if not replies:
        raise ValueError(reader.error or "no replies in that time")
    stem = f"claude-usage_{_file_part(name)}"

    def part(n: int) -> Path:
        return folder / (f"{stem}.csv" if n == 1 else f"{stem}.part{n}.csv")

    n = 1
    while part(n).exists():
        old = merge.parse(part(n).read_bytes(), name)
        if old.error:
            raise ValueError(f"{part(n)} is there already but can't be extended ({old.error}). Move it away and try again")
        replies = merge.combine(replies, old.replies)
        n += 1
    for n, text in enumerate(_texts(sorted(replies, key=lambda r: (r.at, r.id)), name), 1):
        _write(part(n), text)
    return part(1), len(replies)


class Folder:
    """Reads the *.csv files in the data folder again whenever they change.

    refresh() and add() may take seconds: call them from one thread at a time. `replies` and
    `problems` are replaced, never changed, so any thread may read them.
    """

    def __init__(self, path: Path, own_name: str):
        self.path, self.own_name = path, own_name
        self.replies: list[Reply] = []          # a new list after every change
        self.problems: list[ImportResult] = []  # refused files
        self._files: dict[str, tuple[tuple, merge.Parsed]] = {}

    def refresh(self) -> None:
        """Pick up new, changed and removed files. One bad file never hides the others."""
        files, broken = {}, []
        for name in self._names(broken):
            try:
                info = os.stat(self.path / name)
                if not stat.S_ISREG(info.st_mode):
                    continue
                stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
                old = self._files.get(name)
                files[name] = old if old and old[0] == stamp else (stamp, self._read(name))
            except OSError:  # not remembered, so it is tried again next time
                broken.append(ImportResult(name, error=CANT_READ))
        if {n: s for n, (s, _) in files.items()} != {n: s for n, (s, _) in self._files.items()}:
            self.replies = merge.combine(*(p.replies for _, p in files.values()))
        self._files = files
        refused = [ImportResult(n, error=p.error) for n, (_, p) in files.items() if p.error]
        self.problems = sorted(refused + broken, key=lambda r: r.name)

    def _names(self, broken: list[ImportResult]) -> list[str]:
        try:  # hidden files are temporary ones, or macOS's "._" companions on other file systems
            return [n for n in os.listdir(self.path) if n.lower().endswith(".csv") and not n.startswith(".")]
        except FileNotFoundError:
            return []
        except OSError as e:
            broken.append(ImportResult("data folder", error=f"can't read it ({type(e).__name__})"))
            return []

    def _read(self, name: str) -> merge.Parsed:
        with open(self.path / name, "rb") as f:
            return merge.parse(f.read(merge.MAX_BYTES + 1), self.own_name)

    def add(self, name: str, data: bytes, known: Collection[str]) -> ImportResult:
        """Check an uploaded file and keep what the folder doesn't have yet.

        Rows known only from the local logs are kept too: Claude Code deletes old logs.
        """
        parsed = merge.parse(data, self.own_name)
        if parsed.error:
            return ImportResult(name, error=parsed.error)
        result = merge.describe(name, parsed, known)
        held = {r.id: r for r in self.replies}
        missing = [r for r in merge.combine(parsed.replies)
                   if r.id not in held or merge.combine([held[r.id], r]) != [held[r.id]]]
        try:
            for text in _texts(missing, self.own_name) if missing else []:
                code = hashlib.sha256(text.encode()).hexdigest()[:10]
                _write(self.path / f"import_{_file_part(result.name)}_{code}.csv", text)
        except OSError as e:
            return ImportResult(name, error=f"can't save it in the data folder ({type(e).__name__})")
        return result
