"""Saved settings: ~/.claude_usage/settings.json, written only by the Setup screen (F2).

Order of priority: command-line flag, environment variable, saved setting, default. The file
never holds tokens, a name or an email address. A damaged file or value is ignored, and `load`
says so; settings of a newer version are kept when saving.
"""
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .shapes import LOCAL, METHOD_CHOICES

FILE_MAX = 100_000


@dataclass(frozen=True)
class Field:
    kind: str                       # "bool", "int", "choice" or "text"
    default: object
    env: str                        # environment variable that overrides the saved value
    live: bool = False              # True: a change applies at once; False: at the next start
    low: int = 0                    # for "int"
    high: int = 0
    choices: tuple[str, ...] = ()   # for "choice"
    limit: int = 0                  # for "text": most characters


FIELDS: dict[str, Field] = {
    "interval": Field("int", 300, "CLAUDE_USAGE_INTERVAL", live=True, low=30, high=86400),
    "mouse": Field("bool", True, "CLAUDE_USAGE_MOUSE", live=True),
    "show_email": Field("bool", False, "CLAUDE_USAGE_SHOW_EMAIL", live=True),
    "method": Field("choice", "pace", "CLAUDE_USAGE_METHOD", choices=METHOD_CHOICES),
    "web": Field("bool", True, "CLAUDE_USAGE_WEB"),
    "port": Field("int", 8765, "CLAUDE_USAGE_PORT", low=1, high=65535),
    "data_dir": Field("text", "~/.claude_usage", "CLAUDE_USAGE_DATA_DIR", limit=1000),
    "machine": Field("text", "", "CLAUDE_USAGE_MACHINE", limit=60),     # "" = machine- and a short code
    "update_check": Field("bool", False, "CLAUDE_USAGE_UPDATE_CHECK", live=True),
    "update_auto": Field("bool", False, "CLAUDE_USAGE_AUTO_UPDATE", live=True),
}


def path() -> Path:
    return Path(os.environ.get("CLAUDE_USAGE_SETTINGS") or "~/.claude_usage/settings.json").expanduser()


def clean(name: str, value: object) -> object:
    """The value in its proper form. Text for a number is fine. Raises ValueError with a short reason."""
    f = FIELDS[name]
    if f.kind == "bool":
        if isinstance(value, bool):
            return value
        raise ValueError("must be on or off")
    if f.kind == "int":
        if isinstance(value, str) and re.fullmatch(r"\s*[0-9]{1,9}\s*", value):
            value = int(value)
        if isinstance(value, int) and not isinstance(value, bool) and f.low <= value <= f.high:
            return value
        raise ValueError(f"must be a whole number from {f.low} to {f.high}")
    if f.kind == "choice":
        if value in f.choices:
            return value
        raise ValueError(f"must be one of {', '.join(f.choices)}")
    text = value.strip() if isinstance(value, str) else None
    if text and name == "machine":
        text = " ".join(text.split())
    if text is None or not text.isprintable() or len(text) > f.limit or name == "machine" and text == LOCAL:
        raise ValueError(f"must be up to {f.limit} ordinary characters")
    if not text and f.default:
        raise ValueError("can't be empty")
    if name == "data_dir":
        folder(text)
    return text


def folder(text: str) -> Path:
    """A folder as typed, with "~" filled in. Raises ValueError when that names an unknown user."""
    try:
        return Path(text).expanduser()
    except RuntimeError:
        raise ValueError("starts with ~ and an unknown user") from None


def _read(file: Path) -> dict:
    """Everything in the file. Raises OSError or ValueError."""
    with open(file, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("not a file")
        data = f.read(FILE_MAX + 1)
    found = json.loads(data.decode("utf-8")) if len(data) <= FILE_MAX else None
    if not isinstance(found, dict):
        raise ValueError("not a settings file")
    return found


def load(file: Path | None = None) -> tuple[dict[str, object], str | None]:
    """(the usable saved settings, what is wrong or None). Never raises."""
    try:
        found = _read(file or path())
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError, RecursionError) as e:
        return {}, f"saved settings ignored: can't read the file ({type(e).__name__})"
    good, bad = {}, []
    for name in FIELDS:
        if name in found:
            try:
                good[name] = clean(name, found[name])
            except (ValueError, TypeError):
                bad.append(name)
    return good, f"saved settings ignored: {', '.join(bad)}" if bad else None


def save(changes: dict[str, object], file: Path | None = None) -> None:
    """Add these settings to the file, in one step, readable by this user only.

    A damaged file is replaced. Raises ValueError for a bad value and OSError when it can't be written.
    """
    file = Path(os.path.realpath(file or path()))   # a link to a file kept elsewhere stays a link
    changes = {name: clean(name, value) for name, value in changes.items()}
    try:
        found = _read(file)
    except (OSError, ValueError, RecursionError):
        found = {}
    text = json.dumps({**found, **changes}, indent=2, sort_keys=True) + "\n"
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(temp, file)
    except BaseException:
        os.unlink(temp)
        raise
