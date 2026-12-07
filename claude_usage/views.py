"""Screen layouts for the console, as pure functions: (state, width, height) -> lines.

Three layouts, cycled with F2 / l in this order (htop -> compact -> line -> htop):

- htop:    htop-style. Meters (one `[|||| 24.0% 6h59m]` row per window) and a status row,
           then a scrollable history panel (newest first; the mouse wheel scrolls it),
           then a clickable function-key bar on the last row.
- compact: one line per window plus a footer. For a small fixed display.
- line:    a single status-bar line.

Nothing here touches the terminal; console.run() feeds these lines to tui.Screen.
The history is kept in memory only and holds usage numbers, never secrets.
"""
import collections
import datetime as dt
import re
import time
from dataclasses import dataclass, field

from . import tui

LAYOUTS = ("htop", "compact", "line")
HISTORY_MAX = 288  # 24 h of 5-minute updates
SHORT = {"five_hour": "5h", "seven_day": "7d"}
FUNCTION_BAR = tui.FunctionBar([
    ("F1", "Help  ", "help"),
    ("F2", "Layout", "layout"),
    ("F5", "Update", "update"),
    ("F9", "Clear ", "clear"),
    ("F10", "Quit  ", "quit"),
])
HELP = [
    "claude_usage keys",
    " F2 l       switch layout          wheel ↑ ↓   scroll history",
    " F5 r       update now             ↑ ↓         scroll a row",
    " F9         clear history          PgUp PgDn   scroll a page",
    " F10 q      quit                   Home End    newest / oldest",
    " F1 ?       this help              click       function bar",
    " Shift-drag selects text while mouse mode is on · any key closes",
]


_ANSI = re.compile(r"\x1b\[[0-9;?<]*[ -/]*[@-~]|\x1b[@-_]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
MESSAGE_MAX = 200


def clean_message(text, limit: int = MESSAGE_MAX) -> str:
    """One display-safe line from any error text (e.g. a server's HTML error page).

    Escape sequences and control characters are removed and whitespace runs become one
    space, so a message can never break a screen row; long text is cut with an ellipsis.
    """
    text = _ANSI.sub(" ", str(text or ""))
    text = " ".join(_CONTROL.sub(" ", text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def short_reason(error: str | None, limit: int = 32) -> str:
    return clean_message(error, limit) if error else ""


def next_layout(current: str) -> str:
    """htop -> compact -> line -> htop. Unknown names start over at htop."""
    try:
        return LAYOUTS[(LAYOUTS.index(current) + 1) % len(LAYOUTS)]
    except ValueError:
        return LAYOUTS[0]


# --- styling ------------------------------------------------------------------------------------

class Style:
    """ANSI colours, or plain text when disabled (NO_COLOR or tests)."""

    def __init__(self, enabled: bool):
        self.on = enabled

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on and text else text

    def dim(self, t): return self._c("2", t)
    def bold(self, t): return self._c("1", t)
    def red(self, t): return self._c("31", t)
    def yellow(self, t): return self._c("33", t)
    def cyan(self, t): return self._c("36", t)
    def header(self, t): return self._c("30;46", t)  # htop's black-on-teal panel header

    def level(self, pct: float, t: str) -> str:
        return self._c("31" if pct >= 90 else "33" if pct >= 70 else "32", t)


# --- formatting helpers ---------------------------------------------------------------------------

def short_span(seconds: float) -> str:
    """The two largest units, no spaces: 2d16h, 6h59m, 4m56s, 45s."""
    s = max(0, int(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d{h}h"
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


def parse_ts(ts) -> dt.datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def short_when(ts, now: float) -> str:
    """Reset time as 'Tue 05:00', or '12 Dec' when more than 6 days away; '' if unknown."""
    when = parse_ts(ts)
    if when is None:
        return ""
    return f"{when:%d %b}" if when.timestamp() - now > 6 * 86400 else f"{when:%a %H:%M}"


def until(ts, now: float) -> str:
    when = parse_ts(ts)
    return short_span(when.timestamp() - now) if when else "?"


def _label(key: str, w: dict) -> str:
    return w.get("label") or {"five_hour": "5-hour", "seven_day": "7-day"}.get(key, key)


# --- state and history ------------------------------------------------------------------------------

@dataclass
class State:
    """What the screen shows, gathered from the Poller and the token record."""
    summary: dict | None = None
    error: str | None = None
    last_ok: float | None = None
    next_at: float = 0.0
    fetching: bool = False
    failures: int = 0
    held: bool = False
    tokens: dict | None = None
    now: float = field(default_factory=time.time)


@dataclass
class Entry:
    at: float
    values: dict          # window key -> % used (only for successful updates)
    event: str            # "ok", or the error / rate-limit text
    level: str = "ok"     # ok | error | held


class History:
    """Last HISTORY_MAX updates and events, newest first. Memory only."""

    def __init__(self, maxlen: int = HISTORY_MAX):
        self.entries: collections.deque[Entry] = collections.deque(maxlen=maxlen)
        self.columns: list[tuple[str, str]] = []  # (key, header label) in first-seen order

    def record(self, at: float, summary: dict | None, error: str | None, held: bool = False) -> None:
        if summary is not None:
            for key, w in summary.items():
                if key not in dict(self.columns):
                    self.columns.append((key, _label(key, w).upper()))
            self.entries.appendleft(Entry(at, {k: w["used"] for k, w in summary.items()}, "ok"))
        else:
            self.entries.appendleft(Entry(at, {}, clean_message(error) or "update failed", "held" if held else "error"))

    def clear(self) -> None:
        self.entries.clear()

    def __len__(self) -> int:
        return len(self.entries)

    def _widths(self) -> list[int]:
        return [max(6, len(label)) for _, label in self.columns]

    def header(self) -> str:
        cols = "".join(f" {label:>{w}}" for (_, label), w in zip(self.columns, self._widths()))
        return f" {'TIME':<8}{cols}  EVENT"

    def rows(self, st: Style) -> list[str]:
        out = []
        for e in self.entries:
            stamp = dt.datetime.fromtimestamp(e.at).strftime("%H:%M:%S")
            cells = "".join(
                f" {e.values[k]:>{w}.1f}" if k in e.values else f" {'-':>{w}}"
                for (k, _), w in zip(self.columns, self._widths()))
            event = st.red(e.event) if e.level == "error" else st.yellow(e.event) if e.level == "held" else st.dim(e.event)
            out.append(f" {stamp:<8}{cells}  {event}")
        return out


# --- status pieces shared by the layouts --------------------------------------------------------------

def login_part(state: State, st: Style, short: bool = False) -> str:
    """'Login 28d23h' (red under 3 days), 'Login expired', '' when there is no token record."""
    t = state.tokens
    if not t:
        return ""
    at = t.get("relogin_at")
    if not at:
        return "login ?" if short else f"{st.cyan('Login')} ?"
    left = at - state.now
    if left <= 0:
        return st.red("login expired" if short else "Login expired")
    text = short_span(left)
    urgent = left < 3 * 86400
    if short:
        return st.red(f"login {text}") if urgent else f"login {text}"
    return f"{st.cyan('Login')} {st.red(text) if urgent else text}"


def schedule_part(state: State, st: Style, short: bool = False) -> str:
    wait = short_span(state.next_at - state.now)
    if state.fetching:
        return "updating…" if short else st.cyan("Updating…")
    if state.held:
        return st.yellow(f"rate limited {wait}" if short else f"Rate limited · next {wait}")
    if state.failures:
        reason = short_reason(state.error)
        if short:
            return st.red(f"!retry {wait}" + (f" · {reason}" if reason else ""))
        return st.red(f"Retry {wait} ({state.failures}× failed)" + (f": {reason}" if reason else ""))
    return f"↻{wait}" if short else f"{st.cyan('Next')} {wait}"


# --- layouts ---------------------------------------------------------------------------------------

def _meter(label: str, lw: int, used: float, text: str, width: int, st: Style) -> str:
    """htop meter: ' 5-hour [||||||||        24.0% 6h59m]' sized to `width`."""
    inner = width - (1 + lw + 1 + 2)
    if inner < len(text) + 1:  # too narrow for a bar: just the numbers
        return f" {label:<{lw}} {text}"
    filled = round(inner * min(max(used, 0.0), 100.0) / 100)
    room = inner - len(text) - 1  # keep a space between the bar and the number
    bar = "|" * min(filled, room)
    pad = " " * (room - len(bar) + 1)
    return f" {label:<{lw}} {st.dim('[')}{st.level(used, bar)}{pad}{st.dim(text)}{st.dim(']')}"


def render_htop(state: State, history: History, panel: tui.Panel, width: int, height: int,
                st: Style, show_help: bool = False) -> list[str]:
    lines = []
    summary = state.summary or {}
    labels = [_label(k, w) for k, w in summary.items()]
    lw = max([6] + [len(x) for x in labels])
    if not summary:
        lines.append(st.dim(" waiting for first update…"))
    for key, w in summary.items():
        text = f"{w['used']:.1f}% {until(w['resets_at'], state.now)}"
        lines.append(_meter(_label(key, w), lw, w["used"], text, width, st))
    updated = dt.datetime.fromtimestamp(state.last_ok).strftime("%H:%M:%S") if state.last_ok else "never"
    parts = [p for p in (login_part(state, st), f"{st.cyan('Updated')} {updated}", schedule_part(state, st)) if p]
    lines.append(" " + "  ".join(parts))

    room = height - len(lines) - 1  # rows left for the panel, keeping the function bar
    if room >= 1:
        if show_help:
            body = [st.bold(HELP[0])] + [st.cyan(h) if i < len(HELP) - 2 else st.dim(h)
                                         for i, h in enumerate(HELP[1:], 1)]
            lines += body[:room] + [""] * max(0, room - len(body))
        else:
            lines.append(st.header(tui.fit(history.header(), width)))
            panel.set_rows(history.rows(st))
            panel.set_height(room - 1)
            visible = panel.visible()
            lines += visible + [""] * (room - 1 - len(visible))
    else:
        lines = lines[:max(0, height - 1)]
    if height >= 1:
        lines.append(FUNCTION_BAR.render(width, st.on))
    return lines


def render_compact(state: State, width: int, height: int, st: Style) -> list[str]:
    summary = state.summary or {}
    lw = max([6] + [len(_label(k, w)) for k, w in summary.items()])
    bar_w = 16
    lines = [] if summary else [st.dim("waiting for first update…")]
    for key, w in summary.items():
        filled = round(bar_w * min(max(w["used"], 0.0), 100.0) / 100)
        bar = st.level(w["used"], "█" * filled) + st.dim("░" * (bar_w - filled))
        when = short_when(w["resets_at"], state.now)
        lines.append(f"{_label(key, w):<{lw}} {bar} {w['used']:>3.0f}% {st.dim('│')} "
                     f"{until(w['resets_at'], state.now):>6}  {st.dim(when)}")
    updated = dt.datetime.fromtimestamp(state.last_ok).strftime("%H:%M") if state.last_ok else "--:--"
    footer = [updated, schedule_part(state, st, short=True), login_part(state, st, short=True), "r q l"]
    lines.append(st.dim(" · ").join(p for p in footer if p))
    return lines[:max(1, height)]


def render_line(state: State, width: int, height: int, st: Style) -> list[str]:
    summary = state.summary or {}
    parts = []
    for key, w in summary.items():
        pct = st.level(w["used"], f"{w['used']:.0f}%")
        parts.append(f"{SHORT.get(key, _label(key, w))} {pct} {until(w['resets_at'], state.now)}")
    parts = parts or ["waiting…"]
    tail = schedule_part(state, st, short=True)
    login = login_part(state, st, short=True)
    t = state.tokens or {}
    if login and t.get("relogin_at") and t["relogin_at"] - state.now >= 3 * 86400:
        login = ""  # only shown when it matters
    return [st.dim(" │ ").join(parts + [p for p in (tail, login) if p])]


def render(layout: str, state: State, history: History, panel: tui.Panel, width: int, height: int,
           st: Style, show_help: bool = False) -> list[str]:
    if layout == "compact":
        return render_compact(state, width, height, st)
    if layout == "line":
        return render_line(state, width, height, st)
    return render_htop(state, history, panel, width, height, st, show_help)


# --- input -> action --------------------------------------------------------------------------------

KEY_ACTIONS = {
    "q": "quit", "f10": "quit",
    "r": "update", "f5": "update",
    "l": "layout", "f2": "layout",
    "?": "help", "h": "help", "f1": "help",
    "f9": "clear",
    "up": "scroll_up", "down": "scroll_down", "pgup": "page_up", "pgdn": "page_down",
    "home": "home", "end": "end", "esc": "close",
}
HTOP_ONLY = {"scroll_up", "scroll_down", "page_up", "page_down", "home", "end", "clear",
             "wheel_up", "wheel_down"}


def action_for(event, layout: str, height: int) -> str | None:
    """Map a decoded Key/Mouse event to an action name (None = ignore)."""
    if isinstance(event, tui.Key):
        action = KEY_ACTIONS.get(event.name)
    elif isinstance(event, tui.Mouse):
        if event.kind in ("wheel_up", "wheel_down"):
            action = event.kind
        elif event.kind == "click" and layout == "htop" and event.y == height - 1:
            action = FUNCTION_BAR.hit(event.x)
        else:
            action = None
    else:
        action = None
    if action in HTOP_ONLY and layout != "htop":
        return None
    return action
