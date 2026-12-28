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
        self.asleep = False  # True: start() reads nothing yet (the dashboard page hasn't been opened)
        self.error: str | None = None
        self.started = self.finished = 0  # number of refreshes
        # Replies and the volumes made from them are swapped together, so they always match.
        self._data: tuple[list[shapes.Reply] | None, dict[str | None, forecast.Volume]] = (None, {})
        self._thread: threading.Thread | None = None
        self._starting = threading.Lock()  # the console and a page request may both ask for a refresh

    @property
    def replies(self) -> list[shapes.Reply] | None:
        """All recent replies, or None until the first read is done."""
        return self._data[0]

    def refresh(self) -> None:
        """Read what is new, now. Never raises."""
        self.started += 1
        self._read()

    def _read(self) -> None:
        try:
            replies = self.reader.refresh(time.time() - self.days * shapes.DAY)
            error = self.reader.error
        except Exception as e:  # noqa: BLE001 - the logs are optional; they must not stop the console
            replies, error = self.replies or [], f"can't read the logs ({type(e).__name__})"
        self._data, self.error = (replies, {}), error
        self.finished += 1

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Refresh in the background, unless a refresh is still running or nobody needs the logs yet."""
        with self._starting:
            if not self.asleep and not self.running():
                self.started += 1
                self._thread = threading.Thread(target=self._read, daemon=True)
                self._thread.start()

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()

    def volume(self, model: str | None = None) -> forecast.Volume | None:
        """Token volume for all models or one, or None when there is nothing to work with."""
        replies, volumes = self._data
        if not replies:
            return None
        if model not in volumes:
            since = replies[-1].at - LOG_DAYS * shapes.DAY  # the web page reads more, but older habits don't count
            volumes[model] = forecast.Volume((r for r in replies if r.at >= since), model)
        return volumes[model]


class Forecaster:
    """Keeps readings and alert state across updates.

    Call update() after every successful usage update and settle() often (each screen tick).
    The log methods compare % used with tokens, so both must be from the same moment: their
    check waits until the logs have been read again after the update.
    """

    def __init__(self, method: str = "pace", feed: LogFeed | None = None):
        self.method = method
        self.feed = feed if feed is not None else LogFeed() if needs_logs(method) else None
        self.samples = forecast.Samples()
        self.tracker = forecast.AlertTracker()
        self.alerts: list[tuple[str, float]] = []
        self.reasons: dict[str, str] = {}  # window label -> why it has no estimate
        self.table: dict[str, dict[str, shapes.Estimate]] = {}  # every method's answer (only with a feed)
        self._latest: tuple[dict, float] | None = None  # the update still to be judged with the logs
        self._need = 0  # the log refresh it waits for

    def estimates(self, method: str, summary: dict | None, now: float) -> dict[str, shapes.Estimate]:
        """One method's answer for every running window."""
        out = {}
        for w in forecast.windows(summary, now):
            volume = self.feed.volume(w.model) if self.feed and needs_logs(method) else None
            out[w.key] = forecast.estimate(method, w, self.samples.get(w.key), volume, now)
        return out

    @property
    def pending(self) -> bool:
        """True while an update still waits for the logs, which are being read."""
        return self._latest is not None and not self.feed.asleep

    def _fill_table(self, summary: dict | None, now: float) -> None:
        """The log methods' answers for the web page. A bug in one of them must not stop the console."""
        for m in shapes.METHODS:
            if needs_logs(m):
                try:
                    self.table[m] = self.estimates(m, summary, now)
                except Exception as e:  # noqa: BLE001
                    why = f"can't be estimated ({type(e).__name__})"
                    self.table[m] = {w.key: shapes.Estimate(m, reason=why) for w in forecast.windows(summary, now)}

    def update(self, summary: dict | None, now: float) -> list[tuple[str, float]]:
        """Take one successful update. Returns the windows to alert about and when."""
        for key in self.samples.record(summary, now):  # a new window: the old one's alert is over
            self.tracker.forget(key)
        self.alerts = [(k, at) for k, at in self.alerts
                       if k in self.tracker.alerting and (summary or {}).get(k, {}).get("used", 0) < 100]
        if self.feed:
            self._need = self.feed.started + 1  # a refresh already running may have missed the newest replies
            self._latest = (summary, now)
            self.feed.start()
            self.table["pace"] = self.estimates("pace", summary, now)
            if self.feed.replies is None or len(self.table) < len(shapes.METHODS):
                self._fill_table(summary, now)
        if not needs_logs(self.method):
            self._judge(summary, now)
        return self.alerts

    def settle(self) -> None:
        """Finish the latest update once the logs have caught up with it. Cheap when there is nothing to do."""
        if self._latest is None:
            return
        if self.feed.finished < self._need:
            self.feed.start()
            return
        summary, now = self._latest
        self._latest = None
        self._fill_table(summary, now)
        if needs_logs(self.method):
            self._judge(summary, now)

    def finish(self) -> None:
        """Wait for the logs and settle (for callers without a screen to keep alive)."""
        while self._latest is not None:
            self.feed.wait()
            self.settle()

    def _judge(self, summary: dict | None, now: float) -> None:
        found = self.estimates(self.method, summary, now)
        self.alerts = self.tracker.update(found, now)
        self.reasons = {summary[k].get("label") or k: e.reason for k, e in found.items() if e.reason}


def once(method: str, summary: dict, now: float) -> list[tuple[str, float]]:
    """Alerts from a single reading (--once): weekly windows only, as 5-hour pace needs several."""
    caster = Forecaster(method)
    if caster.feed:
        caster.feed.refresh()
    found = caster.estimates(method, summary, now)
    return sorted(((k, e.at) for k, e in found.items() if k != "five_hour" and e.likely and e.at), key=lambda a: a[1])
