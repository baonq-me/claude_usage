"""Forecast: will a usage limit likely reach 100% well before it resets?

Pure maths on live readings and token counts: no I/O, no network. When in doubt the answer is
"not likely": a missed warning is better than a false one.
"""
import datetime as dt
import math
from bisect import bisect_left
from collections.abc import Iterable
from itertools import accumulate
from statistics import median

from .shapes import (DAY, FIVE_HOURS, HOUR, METHOD_CHOICES, METHODS, WEEK, Estimate, Reply,
                     Sample, Window)

MINUTE = 60.0
LEAD = {FIVE_HOURS: 15 * MINUTE, WEEK: 3 * HOUR}    # 100% must come at least this long before the reset
ODDS_MIN = {FIVE_HOURS: 0.7, WEEK: 0.5}

PACE_SPAN = 30 * MINUTE + 90    # how far back the 5-hour pace looks (30 min plus a late reading)
PACE_MIN_SPAN = 14 * MINUTE     # shortest stretch of readings that gives a pace
PACE_MAX_AGE = 15 * MINUTE      # the newest reading may be this old
PACE_FAR = 65 * MINUTE          # with rare readings, the one before may be this old (hourly updates)
PACE_MARGIN = 1.5               # 5-hour pace must overshoot what is left by this factor
WEEK_MIN_ELAPSED = 12 * HOUR

MIN_USED = 3.0                  # % used before tokens can be converted to %
ROUTINE_WEEKS = 4
ODDS_WEEKS, ODDS_MIN_WEEKS = 8, 4
CHECK_GAP = 2 * MINUTE          # checks closer together than this count as one
ODDS_WINDOWS = 20               # past 5-hour windows compared
RECENT_WEEKLY, RECENT_5H = 3 * DAY, 30 * MINUTE

SAMPLES_KEEP = DAY
FALL = 0.5                      # % points: a bigger fall means a new window
RESET_MOVE = 10 * MINUTE        # a bigger move of the reset time means a new window

LIMIT_REACHED = "limit reached"
WINDOW_OVER = "window has ended"
NO_READING = "no usable reading"
NEEDS_READINGS = "needs 15 min of readings"
NEEDS_12H = "needs 12 h since the window started"
NEEDS_LOGS = "needs Claude Code's local logs"
NEEDS_USE = "needs more use in this window"
NEEDS_WEEKS = "needs 4 weeks of history"
NEEDS_WEEKS_ODDS = "needs 4 weeks and 3 days of history"
NEEDS_WINDOWS = "needs 20 past 5-hour windows"

PRICES = (("fable", 8.0), ("mythos", 8.0), ("opus", 4.0), ("sonnet", 2.0), ("haiku", 0.1))
PRICE_UNKNOWN = 4.0


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _timestamp(text) -> float | None:
    """ISO text as Unix seconds, or None if it doesn't parse."""
    if not isinstance(text, str):
        return None
    try:
        return dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def windows(summary: dict | None, now: float) -> list[Window]:
    """The windows running now, from usage.summarize(). Idle and already reset ones are left out."""
    out = []
    for key, entry in (summary or {}).items():
        if not isinstance(entry, dict):
            continue
        weekly_model = entry.get("weekly") is True
        if key == "five_hour":
            length = FIVE_HOURS
        elif key == "seven_day" or weekly_model:
            length = WEEK
        else:
            continue
        used, resets_at = entry.get("used"), _timestamp(entry.get("resets_at"))
        if not _finite(used) or resets_at is None or not resets_at > now:
            continue
        label = entry.get("label") or key
        out.append(Window(key, label, float(used), resets_at, length, label if weekly_model else None))
    return out


def _price(model: str) -> float:
    return next((price for name, price in PRICES if name in model), PRICE_UNKNOWN)


class Volume:
    """Token volume over time, weighted by price, with fast sums over any time range."""

    def __init__(self, replies: Iterable[Reply], model: str | None = None):
        wanted = model.lower() if model else None
        rows, prices = [], {}
        for r in replies:
            name = (r.model or "").lower()
            if wanted and wanted not in name:
                continue
            if name not in prices:
                prices[name] = _price(name)
            weight = prices[name] * (r.input + 5 * r.output + 1.25 * r.cache_write + 0.05 * r.cache_read)
            if math.isfinite(r.at) and math.isfinite(weight):
                rows.append((r.at, max(0.0, weight)))
        rows.sort()
        self._times = [at for at, _ in rows]
        self._sums = list(accumulate((w for _, w in rows), initial=0.0))    # _sums[i]: the first i replies
        self._starts: list[float] | None = None

    @property
    def first(self) -> float | None:
        """Time of the oldest reply, or None without replies."""
        return self._times[0] if self._times else None

    def total(self, a: float, b: float) -> float:
        """Weighted volume of the replies with a <= at < b."""
        if not a < b:
            return 0.0
        return self._sums[bisect_left(self._times, b)] - self._sums[bisect_left(self._times, a)]

    def crossing(self, a: float, b: float, amount: float) -> float | None:
        """Time of the reply that brings the volume since a up to amount, or None if not before b."""
        if not self.total(a, b) >= amount:
            return None
        if amount <= 0:
            return a
        i, j = bisect_left(self._times, a), bisect_left(self._times, b)
        # min(): rounding may put the target a hair above the last sum
        return self._times[min(bisect_left(self._sums, self._sums[i] + amount, i + 1, j + 1), j) - 1]

    def starts(self) -> list[float]:
        """Starts of the 5-hour windows, rebuilt from the replies, oldest first.

        A window starts at the first reply at or after the previous window's end.
        """
        if self._starts is None:
            self._starts, i = [], 0
            while i < len(self._times):
                self._starts.append(self._times[i])
                i = bisect_left(self._times, self._times[i] + FIVE_HOURS, i + 1)
        return list(self._starts)


class Samples:
    """Live readings of each window, in memory, for the current window only (24 h at most)."""

    def __init__(self):
        self._samples: dict[str, list[Sample]] = {}
        self._resets: dict[str, float] = {}     # reset time when the window was first seen

    def record(self, summary: dict | None, now: float) -> set[str]:
        """Add one reading; returns the keys whose window was replaced by a new one.

        None (no update yet) changes nothing; idle or absent windows are cleared.
        """
        replaced = set()
        if summary is None or not _finite(now):
            return replaced
        running = {w.key: w for w in windows(summary, now)}
        for key in list(self._samples):
            if key not in running:
                del self._samples[key], self._resets[key]
        for key, w in running.items():
            old = self._samples.get(key, [])
            if old and (old[-1].used - w.used > FALL or abs(w.resets_at - self._resets[key]) > RESET_MOVE):
                old = []
                replaced.add(key)
            if not old:
                self._resets[key] = w.resets_at
            # at < now: if the clock went back, readings "from the future" are dropped
            self._samples[key] = [s for s in old if now - SAMPLES_KEEP <= s.at < now] + [Sample(now, w.used)]
        return replaced

    def get(self, key: str) -> list[Sample]:
        """Readings of one window, oldest first."""
        return list(self._samples.get(key, ()))


def _answer(method: str, window: Window, enough: bool, at: float | None, now: float,
            odds: float | None = None) -> Estimate:
    """An estimate that is likely only when 100% comes early enough before the reset."""
    likely = (enough and at is not None and math.isfinite(at)
              and now <= at <= window.resets_at - LEAD[window.length])
    return Estimate(method, likely, at if likely else None, odds)


def _pace(window: Window, samples: list[Sample], now: float) -> Estimate:
    if window.length == WEEK:
        elapsed, margin = now - window.start, 1.0
        if elapsed < WEEK_MIN_ELAPSED:
            return Estimate("pace", reason=NEEDS_12H)
        slope = window.used / elapsed
    else:
        usable = [s for s in samples if max(now - PACE_FAR, window.start) <= s.at <= now and _finite(s.used)]
        recent = [s for s in usable if s.at >= now - PACE_SPAN]
        if len(recent) == 1:  # updates are rare: use the reading before
            recent = usable[-2:]
        if (not recent or recent[-1].at - recent[0].at < PACE_MIN_SPAN
                or now - recent[-1].at > PACE_MAX_AGE):
            return Estimate("pace", reason=NEEDS_READINGS)
        slope = (recent[-1].used - recent[0].used) / (recent[-1].at - recent[0].at)
        margin = PACE_MARGIN
    if slope <= 0:
        return Estimate("pace")
    left = 100 - window.used
    return _answer("pace", window, slope * (window.resets_at - now) >= margin * left, now + left / slope, now)


def _needed(window: Window, volume: Volume, now: float) -> float | None:
    """Weighted tokens from now to 100%, at this window's tokens per %. None: too little use to tell."""
    spent = volume.total(window.start, now)
    if window.used < MIN_USED or spent <= 0:
        return None
    return (100 - window.used) * spent / window.used


def _routine(window: Window, volume: Volume, need: float, now: float) -> Estimate:
    if volume.first is None or volume.first > now - ROUTINE_WEEKS * WEEK:
        return Estimate("routine", reason=NEEDS_WEEKS)

    def average(until: float) -> float:
        return sum(volume.total(now - w * WEEK, until - w * WEEK)
                   for w in range(1, ROUTINE_WEEKS + 1)) / ROUTINE_WEEKS

    if average(window.resets_at) < need:
        return Estimate("routine")
    low, high = now, window.resets_at
    while high - low > 1:   # to the second
        middle = (low + high) / 2
        low, high = (low, middle) if average(middle) >= need else (middle, high)
    return _answer("routine", window, True, high, now)


def _weekly_crossings(window: Window, volume: Volume, need: float, now: float) -> list[float | None] | None:
    """For each past week, when it would have reached need (None: it would not)."""
    # The 3 days before each week's span are compared too, so they must be in the history.
    weeks = [w for w in range(1, ODDS_WEEKS + 1)
             if volume.first is not None and volume.first <= now - w * WEEK - RECENT_WEEKLY]
    if len(weeks) < ODDS_MIN_WEEKS:
        return None
    recent, out = volume.total(now - RECENT_WEEKLY, now), []
    for w in weeks:
        then = now - w * WEEK
        before = volume.total(then - RECENT_WEEKLY, then)
        ratio = min(3.0, max(1 / 3, recent / before)) if before > 0 else 1.0
        at = volume.crossing(then, window.resets_at - w * WEEK, need / ratio)
        out.append(None if at is None else at + w * WEEK)
    return out


def _five_hour_crossings(window: Window, volume: Volume, need: float, now: float) -> list[float | None] | None:
    """The same for the past 5-hour windows that were most like this one at this point."""
    elapsed = now - window.start
    past = [s for s in volume.starts() if s + FIVE_HOURS <= now]
    if len(past) < ODDS_WINDOWS:
        return None
    recent = volume.total(now - RECENT_5H, now)
    past.sort(key=lambda s: (abs(volume.total(s + elapsed - RECENT_5H, s + elapsed) - recent), -s))
    out = []
    for s in past[:ODDS_WINDOWS]:
        at = volume.crossing(s + elapsed, s + FIVE_HOURS, need)
        out.append(None if at is None else now + at - (s + elapsed))
    return out


def _odds(window: Window, volume: Volume, need: float, now: float, odds_min: float | None) -> Estimate:
    weekly = window.length == WEEK
    crossings = (_weekly_crossings if weekly else _five_hour_crossings)(window, volume, need, now)
    if crossings is None:
        return Estimate("odds", reason=NEEDS_WEEKS_ODDS if weekly else NEEDS_WINDOWS)
    reached = [at for at in crossings if at is not None]
    odds = len(reached) / len(crossings)
    enough = odds >= (ODDS_MIN[window.length] if odds_min is None else odds_min)
    return _answer("odds", window, enough, median(reached) if reached else None, now, odds)


def _all(window: Window, samples, volume: Volume | None, now: float, odds_min: float | None) -> Estimate:
    each = [estimate(m, window, samples, volume, now, odds_min) for m in METHODS]
    missing = [e.reason for e in each if e.reason]
    if len(missing) > 1:
        return Estimate("all", reason=NEEDS_LOGS if volume is None else missing[0])
    times = [e.at for e in each if e.likely]
    return _answer("all", window, len(times) >= 2, median(times) if times else None, now)


def estimate(method: str, window: Window, samples: Samples | Iterable[Sample] | None,
             volume: Volume | None, now: float, odds_min: float | None = None) -> Estimate:
    """What one method says about one window.

    samples: a Samples, or this window's readings oldest first. volume: None without local
    logs; for a per-model window, build it with Volume(replies, model=window.model).
    """
    if method not in METHOD_CHOICES:
        raise ValueError(f"unknown method {method!r}")
    if not all(map(_finite, (window.used, window.resets_at, now))):
        return Estimate(method, reason=NO_READING)
    if window.used >= 100:
        return Estimate(method, reason=LIMIT_REACHED)
    if window.resets_at <= now:
        return Estimate(method, reason=WINDOW_OVER)
    samples = samples.get(window.key) if isinstance(samples, Samples) else list(samples or ())
    if method == "pace":
        return _pace(window, samples, now)
    if method == "all":
        return _all(window, samples, volume, now, odds_min)
    if volume is None:
        return Estimate(method, reason=NEEDS_LOGS)
    need = _needed(window, volume, now)
    if need is None:
        return Estimate(method, reason=NEEDS_USE)
    if method == "routine":
        return _routine(window, volume, need, now)
    return _odds(window, volume, need, now, odds_min)


class AlertTracker:
    """Turns estimates into steady alerts: 2 likely in a row to start, 2 not likely to stop."""

    IN_A_ROW = 2

    def __init__(self):
        self._streak: dict[str, int] = {}       # > 0: likely in a row, < 0: not likely in a row
        self._alerts: dict[str, float] = {}     # alerting windows -> last expected time
        self._counted: dict[str, float] = {}    # when a check last counted

    @property
    def alerting(self) -> set[str]:
        return set(self._alerts)

    def update(self, estimates: dict[str, Estimate], now: float) -> list[tuple[str, float]]:
        """Take one round of estimates; return (key, expected time) of the alerts, soonest first."""
        for key in (self._streak.keys() | self._alerts.keys()) - estimates.keys():
            self.forget(key)
        for key, e in estimates.items():
            if e.reason == LIMIT_REACHED:
                self.forget(key)
                continue
            streak = self._streak.get(key, 0)
            # A manual update seconds later sees almost the same data, so it is no second opinion.
            repeat = 0 <= now - self._counted.get(key, -math.inf) < CHECK_GAP
            if e.likely and _finite(e.at) and e.at > now:
                if not (repeat and streak > 0):
                    self._streak[key], self._counted[key] = max(streak, 0) + 1, now
                if key in self._alerts or self._streak[key] >= self.IN_A_ROW:
                    self._alerts[key] = e.at
                continue
            if not (repeat and streak < 0):
                self._streak[key], self._counted[key] = min(streak, 0) - 1, now
            # The expected time is always before the reset, so this also covers a window that ended.
            if self._streak[key] <= -self.IN_A_ROW or self._alerts.get(key, math.inf) <= now:
                self._alerts.pop(key, None)
        return sorted(self._alerts.items(), key=lambda item: (item[1], item[0]))

    def forget(self, key: str) -> None:
        """Start over for one window: its limit was reached, or a new window began."""
        self._counted.pop(key, None)
        self._streak.pop(key, None)
        self._alerts.pop(key, None)
