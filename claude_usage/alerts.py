"""Early-limit alerts: joins live readings, the chosen method and (if needed) the local logs.

The console and the web server feed every successful update to a Forecaster and show its
`alerts`. Only the "routine", "odds" and "all" methods and the web page use the logs;
"pace" never touches them. Everything stays in memory.
"""
import threading
import time

from . import forecast, history_logs, shapes

LOG_DAYS = 70  # the methods look back 8 weeks, plus the running week and a margin


def needs_logs(method: str) -> bool:
    return method != "pace"


class LogFeed:
    """The latest log contents, refreshed in a background thread (the first read takes seconds)."""

    def __init__(self, reader=None, days: float = LOG_DAYS):
        self.reader = reader or history_logs.LogReader()
        self.days = days
        self.replies: list[shapes.Reply] | None = None  # None until the first read is done
        self.error: str | None = None
        self._volumes: dict[str | None, forecast.Volume] = {}
        self._thread: threading.Thread | None = None

    def refresh(self) -> None:
        """Read what is new, now. Never raises."""
        try:
            replies = self.reader.refresh(time.time() - self.days * shapes.DAY)
            error = self.reader.error
        except Exception as e:  # noqa: BLE001 - the logs are optional; they must not stop the console
            replies, error = self.replies or [], f"can't read the logs ({type(e).__name__})"
        self._volumes = {}
        self.replies, self.error = replies, error

    def start(self) -> None:
        """Refresh in the background, unless a refresh is still running."""
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self.refresh, daemon=True)
            self._thread.start()

    def volume(self, model: str | None = None) -> forecast.Volume | None:
        """Token volume for all models or one, or None when there is nothing to work with."""
        if not self.replies:
            return None
        volumes = self._volumes  # refresh() swaps in a new dict, so this one stays consistent
        if model not in volumes:
            volumes[model] = forecast.Volume(self.replies, model)
        return volumes[model]


class Forecaster:
    """Keeps readings and alert state across updates."""

    def __init__(self, method: str = "pace", feed: LogFeed | None = None):
        self.method = method
        self.feed = feed if feed is not None else LogFeed() if needs_logs(method) else None
        self.samples = forecast.Samples()
        self.tracker = forecast.AlertTracker()
        self.alerts: list[tuple[str, float]] = []
        self.reasons: dict[str, str] = {}  # window label -> why it has no estimate

    def estimates(self, method: str, summary: dict | None, now: float) -> dict[str, shapes.Estimate]:
        """One method's answer for every running window."""
        out = {}
        for w in forecast.windows(summary, now):
            volume = self.feed.volume(w.model) if self.feed and needs_logs(method) else None
            out[w.key] = forecast.estimate(method, w, self.samples.get(w.key), volume, now)
        return out

    def update(self, summary: dict | None, now: float) -> list[tuple[str, float]]:
        """Call once per successful update. Returns the windows to alert about and when."""
        if self.feed:
            self.feed.start()
        self.samples.record(summary, now)
        found = self.estimates(self.method, summary, now)
        self.alerts = self.tracker.update(found, now)
        self.reasons = {summary[k].get("label") or k: e.reason for k, e in found.items() if e.reason}
        return self.alerts


def once(method: str, summary: dict, now: float) -> list[tuple[str, float]]:
    """Alerts from a single reading (--once): weekly windows only, as 5-hour pace needs several."""
    caster = Forecaster(method)
    if caster.feed:
        caster.feed.refresh()
    found = caster.estimates(method, summary, now)
    return sorted(((k, e.at) for k, e in found.items() if k != "five_hour" and e.likely and e.at), key=lambda a: a[1])
