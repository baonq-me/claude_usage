"""Combines replies from several machines without counting any reply twice.

Pure: no I/O. `parse` reads the CSV of report.rows_csv() made on another machine and trusts
nothing in it. `combine` keeps one entry per reply id, whatever the order of the sources.
"""
import codecs
import csv
import datetime as dt
import io
import re
from collections import deque
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import chain, islice

from . import report
from .history_logs import HOMES, UNKNOWN
from .shapes import LOCAL, ImportResult, Reply

MAX_BYTES = 50 * 1024 * 1024
MAX_TEXT = 300              # characters in a text cell
_MAX_LINE = 1 << 17         # bytes; a longer line is damage
_MAX_ROW_LINES = 20         # lines one quoted row may span; a stray quote is given up after this
_TOO_LONG = "\0"            # stands for a line that was too long to read

_TIME = re.compile(r"2[01][0-9]{2}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{3}(?:[0-9]{3})?)?)?"
                   r"(?:Z|[+-][0-9]{2}:[0-9]{2})")
_COUNT = re.compile(r"[0-9]{1,12}")
_ID = re.compile(r"[0-9a-f]{16}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_UNDECODED = re.compile(r"[\ud800-\udfff]")     # what "surrogateescape" makes of bytes that are not UTF-8


@dataclass(frozen=True)
class Parsed:
    """What was in one file."""
    replies: list[Reply]
    unreadable: int = 0         # damaged rows
    error: str | None = None    # why the whole file was refused, display-safe


def parse(data: bytes, own_name: str) -> Parsed:
    """Read another machine's replies.csv. Never raises. own_name is this computer's name in exports."""
    if len(data) > MAX_BYTES:
        return Parsed([], error=f"larger than {MAX_BYTES // (1024 * 1024)} MB")
    rows = _rows(data)
    header = next(rows, [])
    error = _refusal(header)
    if error:
        return Parsed([], error=error)
    read = _RowReader(header, own_name)
    replies, unreadable = [], 0
    for cells in rows:
        reply = read(cells) if cells else None
        if reply:
            replies.append(reply)
        else:
            unreadable += 1
    return Parsed(replies, unreadable)


def combine(*sources: Iterable[Reply]) -> list[Reply]:
    """One entry per reply id, sorted by (at, id). Replies without an id are all kept.

    Where and when come from one copy, the token counts from the fullest one. The two are chosen
    separately, so the order of sources does not matter and results can be combined again.
    """
    best: dict[str, tuple[Reply, Reply]] = {}   # id -> (copy that says where and when, fullest copy)
    result = []
    for r in chain.from_iterable(sources):
        if not r.id:
            result.append(r)
        elif r.id in best:
            origin, full = best[r.id]
            best[r.id] = min(origin, r, key=_origin), max(full, r, key=_tokens)
        else:
            best[r.id] = r, r
    result += (origin if origin is full else
               replace(origin, input=full.input, output=full.output,
                       cache_write=full.cache_write, cache_read=full.cache_read)
               for origin, full in best.values())
    return sorted(result, key=lambda r: (r.at, r.id, _origin(r), _tokens(r)))


def describe(name: str, parsed: Parsed, known: Collection[str]) -> ImportResult:
    """The import's result for the page. known: ids counted before; name: the file's name."""
    machines = {r.machine for r in parsed.replies}
    if machines:
        name = machines.pop() if len(machines) == 1 else f"{len(machines)} machines"
    rows = len(parsed.replies)
    new = len({r.id for r in parsed.replies}.difference(known))
    return ImportResult(name, rows=rows, new=new, known=rows - new,
                        unreadable=parsed.unreadable, error=parsed.error)


def _origin(r: Reply) -> tuple:
    """Smallest first: this computer, then machines from A to Z."""
    return r.machine != LOCAL, r.machine, r.at, r.session, r.project, r.model


def _tokens(r: Reply) -> tuple[int, int, int, int]:
    return r.output, r.input, r.cache_write, r.cache_read


def _rows(data: bytes) -> Iterator[list[str] | None]:
    """The cells of each row, None for a damaged one. Blank lines are left out.

    A stray quote would swallow the rows after it, so a row that does not end properly costs only
    its first line and reading goes on with the next one.
    """
    lines = _lines(data)
    ahead: deque[str] = deque()
    while True:
        line = ahead.popleft() if ahead else next(lines, None)
        if line is None:
            return
        if not line.strip():
            continue
        if '"' not in line:
            cells = line.rstrip("\r\n").split(",")
        else:
            ahead.extend(islice(lines, _MAX_ROW_LINES - 1 - len(ahead)))
            reader = csv.reader([line, *ahead], strict=True)
            try:
                cells = next(reader)
            except csv.Error:
                yield None
                continue
            for _ in range(reader.line_num - 1):
                ahead.popleft()
        yield None if any(not c.isascii() and _UNDECODED.search(c) for c in cells) else cells


def _lines(data: bytes) -> Iterator[str]:
    """Lines with their ends, split only at \\n."""
    for raw in io.BytesIO(data.removeprefix(codecs.BOM_UTF8)):
        yield raw.decode("utf-8", "surrogateescape") if len(raw) <= _MAX_LINE else _TOO_LONG


def _refusal(header: list[str] | None) -> str | None:
    """Why a file with this header can't be imported. Never quotes the file."""
    if header == []:
        return "empty file"
    if header is None or any("\0" in name for name in header):
        return "not a CSV text file"
    missing = [name for name in report.REPLY_COLUMNS if name not in header]
    if not missing:
        return None
    if {"week", "start", "end", "sessions"}.issubset(header):
        return "has only totals; import replies.csv instead"
    if "reply_id" in missing and set(missing) <= {"reply_id", "machine"}:
        return "made by an older version; export it again"
    if len(missing) == len(report.REPLY_COLUMNS):
        return "not a replies.csv file"
    return f"missing the column {missing[0]}"


class _RowReader:
    """Turns the cells of a row into a Reply, or None if anything in it is damaged."""

    def __init__(self, header: list[str], own_name: str):
        self._width = len(header)
        self._places = [header.index(name) for name in report.REPLY_COLUMNS]
        self._own = {own_name, report._safe(own_name)}
        self._seen: dict[tuple[str, str], str | None] = {}  # names repeat: clean each one once

    def __call__(self, cells: list[str]) -> Reply | None:
        if len(cells) != self._width:
            return None
        when, model, project, session, *counts, ident, machine = (cells[i] for i in self._places)
        at = _time(when)
        if at is None or not _ID.fullmatch(ident) or not all(map(_COUNT.fullmatch, counts)):
            return None
        names = [self._name(*item) for item in (("model", model), ("session", session),
                                                ("project", project), ("machine", machine))]
        if None in names:
            return None
        model, session, project, machine = names
        return Reply(at, model, session, project, *map(int, counts), id=ident, machine=machine)

    def _name(self, column: str, cell: str) -> str | None:
        key = column, cell
        if key not in self._seen:
            self._seen[key] = self._clean(column, cell)
        return self._seen[key]

    def _clean(self, column: str, cell: str) -> str | None:
        """The text of a cell, None if damaged."""
        text = _unguard(cell)
        if _CONTROL.search(text):
            return None
        if column == "project":
            text = _folder(text)
        if not text.strip():
            return None if column == "model" else UNKNOWN
        if len(text) > MAX_TEXT:
            return None
        if column == "machine":
            if cell in self._own or text in self._own:
                return LOCAL
            if text == LOCAL:   # the other machine's own logs, not ours
                return UNKNOWN
        return text


def _unguard(cell: str) -> str:
    """Undo report._safe()."""
    return cell[1:] if cell.startswith("'") and cell[1:].startswith(report._FORMULA_STARTS) else cell


def _folder(text: str) -> str:
    """The last folder name only, like history_logs._project(): never let a full path in."""
    if "/" not in text and "\\" not in text:
        return text
    if HOMES.fullmatch(text):
        return "home"
    return next((part for part in reversed(re.split(r"[\\/]", text)) if part), "")


def _time(text: str) -> float | None:
    if not _TIME.fullmatch(text):
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()  # Python 3.10 can't read "Z"
    except (ValueError, OverflowError):
        return None
