"""Data shapes shared by the forecast, the log reader, the console and the web page.

Only plain data: no I/O and no logic beyond small helpers. Times are Unix seconds (float)
unless a field says otherwise.
"""
import datetime as dt
from dataclasses import dataclass, field

METHODS = ("pace", "routine", "odds")      # single estimation methods
METHOD_CHOICES = METHODS + ("all",)        # "all": likely when at least two methods agree
HOUR, DAY = 3600.0, 86400.0
FIVE_HOURS, WEEK = 5 * HOUR, 7 * DAY


@dataclass(frozen=True)
class Reply:
    """One model reply from Claude Code's local logs. Token counts only, never message text."""
    at: float
    model: str          # model id, e.g. "claude-opus-5-5"
    session: str
    project: str        # folder name only, never the full path
    input: int = 0      # uncached input tokens
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0


@dataclass(frozen=True)
class Sample:
    """One live reading of a window's % used."""
    at: float
    used: float


@dataclass(frozen=True)
class Window:
    """A usage limit window that is running now (it has a reset time)."""
    key: str            # "five_hour", "seven_day", "fable_7d", ...
    label: str          # "5-hour", "7-day", "Fable"
    used: float         # % used now, 0-100
    resets_at: float
    length: float       # FIVE_HOURS or WEEK
    model: str | None = None  # for a per-model weekly limit: the model name ("Fable"), else None

    @property
    def start(self) -> float:
        return self.resets_at - self.length


@dataclass(frozen=True)
class Estimate:
    """What one method says about one window."""
    method: str                 # one of METHOD_CHOICES
    likely: bool = False        # 100% is likely, and early enough before the reset to matter
    at: float | None = None     # when 100% is expected; set whenever likely
    odds: float | None = None   # 0-1, only for "odds" (also when not likely)
    reason: str | None = None   # why there is no estimate, e.g. "needs 15 min of readings"; None = there is one


@dataclass(frozen=True)
class Week:
    """Totals for one calendar week, Monday to Sunday, local time."""
    start: dt.date
    sessions: int = 0
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0
    by_model: dict[str, int] = field(default_factory=dict)  # family ("Opus") -> output tokens

    @property
    def end(self) -> dt.date:
        return self.start + dt.timedelta(days=6)

    @property
    def name(self) -> str:
        return f"W{self.start.isocalendar().week:02d}"


@dataclass(frozen=True)
class Report:
    """The last N full weeks, oldest first, after the model and project filters."""
    weeks: list[Week]
    sessions: int                       # distinct sessions in the whole range (not the sum of the weeks)
    models: list[tuple[str, int]]       # (family, output tokens), largest first
    projects: list[tuple[str, int]]     # (project, output tokens), largest first
    heat: list[list[int]]               # replies: heat[weekday 0=Monday][hour 0-23], local time
    model: str | None = None            # active filters; None = all
    project: str | None = None
    all_models: list[str] = field(default_factory=list)     # choices for the filters
    all_projects: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PageData:
    """Everything the dashboard page shows. Never an account name or email."""
    now: float
    summary: dict | None                    # usage.summarize(); None before the first update
    plan: str | None = None
    last_ok: float | None = None
    next_at: float = 0.0
    error: str | None = None                # last failed update, display-safe
    alerts: list[tuple[str, float]] = field(default_factory=list)   # (window key, expected time) shown as the banner
    method: str = "pace"                    # active method, one of METHOD_CHOICES
    estimates: dict[str, dict[str, Estimate]] = field(default_factory=dict)  # method -> window key -> Estimate
    report: Report | None = None            # None while the logs are being read
    report_error: str | None = None         # e.g. "no Claude Code logs found"
