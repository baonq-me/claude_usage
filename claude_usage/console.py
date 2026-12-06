"""Interactive console: shows usage and updates it every POLL_INTERVAL_S.

Keys: r = update now, q = quit. Without a terminal (e.g. run as a service),
it prints one summary line per update instead.
"""
import datetime as dt
import os
import select
import sys
import time

import requests

from . import oauth, usage

LABELS = {"five_hour": "5-hour", "seven_day": "7-day"}
BAR_WIDTH = 30


def _fetch() -> tuple[dict | None, str | None]:
    try:
        return usage.summarize(usage.fetch_raw()), None
    except (oauth.AuthError, requests.RequestException, ValueError) as e:
        return None, str(e)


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


def render(summary: dict | None, error: str | None, last_ok: float | None,
           next_at: float, fetching: bool, st: _Style) -> list[str]:
    now = time.time()
    lines = [st.bold("Claude usage"), ""]
    if summary is None:
        lines.append(st.dim("  (no data yet)"))
    else:
        for key, w in summary.items():
            used = w["used"]
            filled = round(BAR_WIDTH * min(max(used, 0.0), 100.0) / 100)
            bar = st.level(used, "█" * filled) + st.dim("░" * (BAR_WIDTH - filled))
            lines.append(f"  {LABELS.get(key, key):7} {bar} {used:5.1f}% used  {w['left']:5.1f}% left")
            reset = _parse_ts(w["resets_at"])
            when = (f"resets {reset:%a %d %b %H:%M} (in {_fmt_span(reset.timestamp() - now)})"
                    if reset else "reset time unknown")
            lines.append(st.dim(f"  {'':7} {when}"))
            lines.append("")
    if error:
        lines.append(st.red(f"  error: {error}"))
        lines.append("")
    updated = dt.datetime.fromtimestamp(last_ok).strftime("%H:%M:%S") if last_ok else "never"
    status = "updating…" if fetching else f"next update in {_fmt_span(next_at - now)}"
    lines.append(st.dim(f"  updated {updated} · {status}"))
    lines.append(st.dim("  [r] update now   [q] quit"))
    return lines


def _draw(lines: list[str]) -> None:
    # Home the cursor and overwrite in place (no full clear, so no flicker).
    sys.stdout.write("\033[H" + "".join(f"{l}\033[K\n" for l in lines) + "\033[J")
    sys.stdout.flush()


def _run_plain(interval: int) -> None:
    while True:
        summary, err = _fetch()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if err:
            print(f"{stamp} error: {err}", flush=True)
        else:
            parts = [f"{LABELS[k]} {w['used']:.1f}% used (resets {w['resets_at']})" for k, w in summary.items()]
            print(f"{stamp} " + " | ".join(parts), flush=True)
        time.sleep(interval)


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
    summary = error = last_ok = None
    next_at = 0.0
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?25l\033[2J")  # hide cursor, clear once
        while True:
            if time.time() >= next_at:
                _draw(render(summary, error, last_ok, next_at, True, st))
                new, error = _fetch()
                if new is not None:  # on failure keep showing the last good data
                    summary, last_ok = new, time.time()
                next_at = time.time() + interval
            _draw(render(summary, error, last_ok, next_at, False, st))
            ready, _, _ = select.select([sys.stdin], [], [], 1.0)
            if ready:
                key = sys.stdin.read(1).lower()
                if key == "q":
                    break
                if key == "r":
                    next_at = 0.0
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\033[?25h\n")
        sys.stdout.flush()
    return 0
