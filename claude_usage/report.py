"""Weekly report from the local logs: totals per week, model and project, and CSV exports.

Pure: no I/O. Weeks run Monday to Sunday in local time, and the unfinished week is left out.
"""
import csv
import datetime as dt
import io
from collections import Counter
from collections.abc import Iterable

from .shapes import LOCAL, Machine, Reply, Report, Week

FAMILIES = ("Opus", "Fable", "Sonnet", "Haiku", "Mythos")
OTHER = "Other"
TOKEN_COLUMNS = ["input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens"]
REPLY_COLUMNS = ["time", "model", "project", "session", *TOKEN_COLUMNS, "reply_id", "machine"]
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def family(model_id: str) -> str:
    """"claude-opus-5-5" -> "Opus"."""
    lowered = model_id.lower()
    return next((name for name in FAMILIES if name.lower() in lowered), OTHER)


def week_starts(now: float, weeks: int) -> list[dt.date]:
    """Mondays of the last full weeks, oldest first."""
    monday = _this_monday(now)
    return [monday - dt.timedelta(weeks=n) for n in range(weeks, 0, -1)]


def since(now: float, weeks: int) -> float:
    """The first instant of the range."""
    return _midnight(_this_monday(now) - dt.timedelta(weeks=weeks))


def build(replies: Iterable[Reply], now: float, weeks: int = 8, model: str | None = None,
          project: str | None = None, machine: str | None = None) -> Report:
    replies = list(replies)
    everything = _in_range(replies, now, weeks)
    all_machines = _filter(everything, model, project)
    chosen = _filter(all_machines, machine=machine)
    starts = week_starts(now, weeks)
    per_week: list[list[Reply]] = [[] for _ in starts]
    heat = [[0] * 24 for _ in range(7)]
    for r in chosen:
        when = dt.datetime.fromtimestamp(r.at)
        per_week[(when.date() - starts[0]).days // 7].append(r)
        heat[when.weekday()][when.hour] += 1
    return Report(
        weeks=[_total(start, group) for start, group in zip(starts, per_week)],
        sessions=len({r.session for r in chosen}),
        models=_by_output(chosen, _family_of),
        projects=_by_output(chosen, _project_of),
        heat=heat, model=model, project=project,
        all_models=[name for name, _ in _by_output(everything, _family_of)],
        all_projects=[name for name, _ in _by_output(everything, _project_of)],
        machines=_machines(replies, all_machines), machine=machine)


def _machines(replies: list[Reply], chosen: list[Reply]) -> list[Machine]:
    """Every machine that has any reply, even outside the range."""
    last: dict[str, float] = {}
    for r in replies:
        last[r.machine] = max(r.at, last.get(r.machine, r.at))
    output = dict(_by_output(chosen, lambda r: r.machine))
    return sorted((Machine(name, output.get(name, 0), at) for name, at in last.items()),
                  key=lambda m: (not m.live, -m.output, m.name))


def weekly_csv(report: Report) -> str:
    return _totals_csv(((w, w.end) for w in report.weeks), [name for name, _ in report.models])


def daily_csv(replies: Iterable[Reply], now: float, weeks: int = 8, model: str | None = None,
              project: str | None = None, machine: str | None = None) -> str:
    """Same columns as the weekly file, one row per day (start and end are that day)."""
    chosen = _filter(_in_range(replies, now, weeks), model, project, machine)
    first = _this_monday(now) - dt.timedelta(weeks=weeks)
    days: dict[dt.date, list[Reply]] = {first + dt.timedelta(days=n): [] for n in range(7 * weeks)}
    for r in chosen:
        days[dt.date.fromtimestamp(r.at)].append(r)
    return _totals_csv(((_total(day, group), day) for day, group in days.items()),
                       [name for name, _ in _by_output(chosen, _family_of)])


def replies_csv(replies: Iterable[Reply], now: float, weeks: int = 8, model: str | None = None,
                project: str | None = None, machine: str | None = None, own_name: str = LOCAL) -> str:
    """One row per reply in the full weeks, oldest first."""
    return rows_csv(_filter(_in_range(replies, now, weeks), model, project, machine), own_name)


def rows_csv(replies: Iterable[Reply], own_name: str) -> str:
    """The file other machines can import. own_name stands for this computer in it."""
    return _csv(REPLY_COLUMNS,
                ([dt.datetime.fromtimestamp(r.at, dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
                  r.model, r.project, r.session, r.input, r.output, r.cache_write, r.cache_read,
                  r.id, own_name if r.machine == LOCAL else r.machine]
                 for r in sorted(replies, key=lambda r: (r.at, r.id))))


def _this_monday(now: float) -> dt.date:
    today = dt.date.fromtimestamp(now)
    return today - dt.timedelta(days=today.weekday())


def _midnight(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time()).timestamp()  # naive = local time, so DST is right


def _in_range(replies: Iterable[Reply], now: float, weeks: int) -> list[Reply]:
    start, end = since(now, weeks), _midnight(_this_monday(now))
    return [r for r in replies if start <= r.at < end]


def _filter(replies: list[Reply], model: str | None = None, project: str | None = None,
            machine: str | None = None) -> list[Reply]:
    return [r for r in replies if (model is None or family(r.model) == model)
            and (project is None or r.project == project) and (machine is None or r.machine == machine)]


def _family_of(r: Reply) -> str:
    return family(r.model)


def _project_of(r: Reply) -> str:
    return r.project


def _by_output(replies: list[Reply], name_of) -> list[tuple[str, int]]:
    """(name, output tokens), largest first, then by name."""
    totals: Counter[str] = Counter()
    for r in replies:
        totals[name_of(r)] += r.output
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def _total(start: dt.date, replies: list[Reply]) -> Week:
    return Week(start, sessions=len({r.session for r in replies}),
                input=sum(r.input for r in replies), output=sum(r.output for r in replies),
                cache_write=sum(r.cache_write for r in replies), cache_read=sum(r.cache_read for r in replies),
                by_model=dict(_by_output(replies, _family_of)))


def _totals_csv(rows: Iterable[tuple[Week, dt.date]], families: list[str]) -> str:
    return _csv(["week", "start", "end", "sessions", *TOKEN_COLUMNS, *(f"output_{name}" for name in families)],
                ([w.name, w.start.isoformat(), end.isoformat(), w.sessions, w.input, w.output,
                  w.cache_write, w.cache_read, *(w.by_model.get(name, 0) for name in families)]
                 for w, end in rows))


def _csv(header: list[str], rows: Iterable[list]) -> str:
    """CSV text with \\r\\n line ends. Write it with newline="" so they are not doubled."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([_safe(cell) for cell in row] for row in rows)
    return out.getvalue()


def _safe(cell):
    """Stop spreadsheets from running a text cell as a formula."""
    return "'" + cell if isinstance(cell, str) and cell.startswith(_FORMULA_STARTS) else cell
