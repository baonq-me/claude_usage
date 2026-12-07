"""Interactive console: shows usage and updates it every POLL_INTERVAL_S.

Keys: r = update now, q = quit. Without a terminal (e.g. run as a service),
it prints one summary line per update instead.

Bad networks: a failed update keeps the last good numbers on screen and is retried
sooner (CONSOLE_RETRY_MIN_S, doubling, up to the interval). Updates run in a
background thread, so the screen and keys stay responsive while a request waits.
"""
import datetime as dt
import os
import select
import sys
import threading
import time

import requests

from . import config, oauth, store, usage

LABELS = {"five_hour": "5-hour", "seven_day": "7-day"}
BAR_WIDTH = 30


def _fetch() -> tuple:
    """(data, None) on success, (None, error) on failure, (None, error, hold_s) when rate limited."""
    try:
        return usage.summarize(usage.fetch_raw()), None
    except usage.RateLimited as e:
        return None, str(e), e.hold_s
    except (oauth.AuthError, requests.RequestException, ValueError) as e:
        return None, str(e)


def retry_delay(failures: int, interval: float, base: float | None = None) -> float:
    """Wait before the next try after `failures` failed updates in a row: base, 2x, 4x, ... <= interval."""
    base = config.CONSOLE_RETRY_MIN_S if base is None else base
    if failures <= 0:
        return interval
    return min(interval, base * 2 ** (failures - 1))


class Poller:
    """Update state and schedule, independent of the screen (so it can be tested with a fake clock)."""

    def __init__(self, interval: float, fetch=None, clock=time.time):
        self.interval = interval
        self.fetch = fetch or (lambda: _fetch())
        self.clock = clock
        self.summary: dict | None = None
        self.error: str | None = None
        self.last_ok: float | None = None
        self.failures = 0
        self.next_at = 0.0
        self.held_until: float | None = None  # set after a 429: no request before this

    def due(self) -> bool:
        return self.clock() >= self.next_at

    def apply(self, new: dict | None, error: str | None, hold_s: float | None = None) -> None:
        now = self.clock()
        self.held_until = None
        if new is not None:
            self.summary, self.last_ok, self.error, self.failures = new, now, None, 0
        else:  # keep the last good numbers; try again sooner
            self.error, self.failures = error or "update failed", self.failures + 1
        self.next_at = now + retry_delay(self.failures, self.interval)
        if hold_s:  # rate limited: wait exactly as long as the server asked, no fast retries
            self.next_at = self.held_until = now + hold_s

    def poll(self) -> None:
        self.apply(*self.fetch())

    def update_now(self) -> None:
        """Update at once, unless a rate-limit hold is still running."""
        if self.held_until is None or self.clock() >= self.held_until:
            self.next_at = 0.0


def _label(key: str, w: dict) -> str:
    return w.get("label") or LABELS.get(key, key)


def _parse_ts(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def _fmt_span(seconds: float) -> str:
    s = max(0, int(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s"


class _Style:
    def __init__(self, enabled: bool):
        self.on = enabled

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text

    def dim(self, t): return self._c("2", t)
    def bold(self, t): return self._c("1", t)
    def red(self, t): return self._c("31", t)

    def level(self, pct: float, t: str) -> str:
        return self._c("31" if pct >= 90 else "33" if pct >= 70 else "32", t)


def _login_status() -> dict | None:
    return store.load(store.TOKENS)


def relogin_text(tokens: dict | None, now: float) -> str | None:
    """'login again by …' line from the stored token record, or None if not logged in."""
    if not tokens:
        return None
    at = tokens.get("relogin_at")
    if not at:
        return "login again by: unknown"
    when = dt.datetime.fromtimestamp(at).astimezone()
    approx = " (estimated)" if tokens.get("relogin_estimated") else ""
    if at <= now:
        return f"login expired {when:%a %d %b %Y %H:%M}: restart to log in again"
    return f"login again by {when:%a %d %b %Y %H:%M} (in {_fmt_span(at - now)}){approx}"


def render(summary: dict | None, error: str | None, last_ok: float | None,
           next_at: float, fetching: bool, st: _Style, tokens: dict | None = None,
           failures: int = 0, held: bool = False) -> list[str]:
    now = time.time()
    lines = [st.bold("Claude usage"), ""]
    if summary is None:
        lines.append(st.dim("  (no data yet)"))
    else:
        for key, w in summary.items():
            used = w["used"]
            filled = round(BAR_WIDTH * min(max(used, 0.0), 100.0) / 100)
            bar = st.level(used, "█" * filled) + st.dim("░" * (BAR_WIDTH - filled))
            lines.append(f"  {_label(key, w):7} {bar} {used:5.1f}% used  {w['left']:5.1f}% left")
            reset = _parse_ts(w["resets_at"])
            when = (f"resets {reset:%a %d %b %H:%M} (in {_fmt_span(reset.timestamp() - now)})"
                    if reset else "reset time unknown")
            # Per-model rows are weekly windows; say so, so they aren't read as 5-hour ones.
            lines.append(st.dim(f"  {'weekly' if w.get('weekly') else '':7} {when}"))
            lines.append("")
    if error:
        lines.append(st.red(f"  error: {error}"))
        lines.append("")
    relogin = relogin_text(tokens, now)
    if relogin:
        at = (tokens or {}).get("relogin_at")
        urgent = at is not None and at - now < 3 * 86400
        lines.append(st.red(f"  {relogin}") if urgent else st.dim(f"  {relogin}"))
    updated = dt.datetime.fromtimestamp(last_ok).strftime("%H:%M:%S") if last_ok else "never"
    if fetching:
        status = "updating…"
    elif held:
        status = f"rate limited, next try in {_fmt_span(next_at - now)}"
    elif failures:
        status = f"retrying in {_fmt_span(next_at - now)} ({failures} failed in a row)"
    else:
        status = f"next update in {_fmt_span(next_at - now)}"
    lines.append(st.dim(f"  updated {updated} · {status}"))
    lines.append(st.dim("  [r] update now   [q] quit"))
    return lines


def _draw(lines: list[str]) -> None:
    # Home the cursor and overwrite in place (no full clear, so no flicker).
    sys.stdout.write("\033[H" + "".join(f"{l}\033[K\n" for l in lines) + "\033[J")
    sys.stdout.flush()


def _run_plain(interval: int) -> None:
    poller = Poller(interval)
    while True:
        poller.poll()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if poller.error:
            wait = _fmt_span(poller.next_at - time.time())
            print(f"{stamp} error: {poller.error} (retrying in {wait})", flush=True)
        else:
            parts = [f"{_label(k, w)}{' 7-day' if w.get('weekly') else ''} {w['used']:.1f}% used "
                     f"(resets {w['resets_at']})" for k, w in poller.summary.items()]
            relogin = relogin_text(_login_status(), time.time())
            print(f"{stamp} " + " | ".join(parts + ([relogin] if relogin else [])), flush=True)
        time.sleep(max(0.0, poller.next_at - time.time()))


class _Worker:
    """Runs one fetch in a daemon thread; never lets an exception kill the console."""

    def __init__(self, fetch):
        self.result: tuple[dict | None, str | None] | None = None
        self._thread = threading.Thread(target=self._run, args=(fetch,), daemon=True)
        self._thread.start()

    def _run(self, fetch):
        try:
            self.result = fetch()
        except Exception as e:  # noqa: BLE001 - shown on screen, console keeps running
            self.result = (None, f"{type(e).__name__}: {e}")

    def done(self) -> bool:
        return not self._thread.is_alive()


def run(interval: int) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        try:
            _run_plain(interval)
        except KeyboardInterrupt:
            pass
        return 0

    import termios
    import tty

    st = _Style(enabled="NO_COLOR" not in os.environ)
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    poller = Poller(interval)
    tokens = _login_status()
    worker: _Worker | None = None
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?25l\033[2J")  # hide cursor, clear once
        while True:
            if worker is None and poller.due():
                worker = _Worker(poller.fetch)
            if worker is not None and worker.done():
                poller.apply(*worker.result)
                tokens = _login_status()  # a fetch may have refreshed (and replaced) tokens
                worker = None
            _draw(render(poller.summary, poller.error, poller.last_ok, poller.next_at,
                         worker is not None, st, tokens, poller.failures, poller.held_until is not None))
            ready, _, _ = select.select([sys.stdin], [], [], 0.25)
            if ready:
                key = sys.stdin.read(1).lower()
                if key == "q":
                    break  # a pending request is abandoned (daemon thread)
                if key == "r" and worker is None:
                    poller.update_now()
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\033[?25h\n")
        sys.stdout.flush()
    return 0
