"""The console screen after htop, as pure functions: (state, width, height) -> lines.

Meters (one `[|||| 24.0% 6h59m]` row per window) and the account and session details, then a
scrollable history panel (newest first; the mouse wheel scrolls it), then a clickable
function-key bar on the last row.

Nothing here touches the terminal; console.run() feeds these lines to tui.Screen.
The history is kept in memory only and holds usage numbers, never secrets.
"""
import collections
import datetime as dt
import re
import time
from dataclasses import dataclass, field

from . import config, profile, tui, usage
from .shapes import UpdateInfo

HISTORY_MAX = 288  # 24 h of 5-minute updates
FUNCTION_BAR = tui.FunctionBar([
    ("F1", "Help  ", "help"),
    ("F2", "Setup ", "setup"),
    ("F5", "Update", "update"),
    ("F9", "Clear ", "clear"),
    ("F10", "Quit  ", "quit"),
])
HELP = [
    "claude_usage keys",
    " F1 ?       this help              wheel ↑ ↓   scroll history",
    " F2 s       setup                  ↑ ↓         scroll a row",
    " F5 r       update now             PgUp PgDn   scroll a page",
    " F9         clear history          Home End    newest / oldest",
    " F10 q      quit                   click       function bar",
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


IDLE = "idle"      # the 5-hour window starts with the first message; until then there is no reset time
NO_RESET = "–"     # another window without a reset time
UNKNOWN = "?"      # a reset time in a format we can't read


def until(ts, now: float, key: str | None = None) -> str:
    """Countdown to a window's reset, or a word saying why there is none."""
    if ts is None or ts == "":
        return IDLE if key == "five_hour" else NO_RESET
    when = parse_ts(ts)
    return short_span(when.timestamp() - now) if when else UNKNOWN


def reset_label(key: str, ts) -> str:
    """Reset time for log and --once output: the ISO text, or why there is none."""
    if ts is None or ts == "":
        return "not started" if key == "five_hour" else "unknown"  # the 5-hour window starts with the next message
    return str(ts)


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
    # account and session (htop's right-hand text meters)
    profile: dict | None = None        # profile.summarize(): name, email, plan, tier, org
    profile_error: str | None = None
    extra: dict | None = None          # usage.extra_usage(): enabled, used, limit, pct, currency
    ok_count: int = 0
    fail_count: int = 0
    started_at: float | None = None
    show_email: bool = False
    web: str | None = None             # the dashboard's address, or "off · why"; None = not started
    version: UpdateInfo | None = None  # what is known about new versions of this tool
    update_auto: bool = False          # it installs itself at the next start
    # early-limit alerts (alerts.Forecaster)
    alerts: list = field(default_factory=list)    # (window key, expected time), soonest first
    method: str = "pace"
    reasons: dict = field(default_factory=dict)   # window label -> why it has no estimate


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


# --- htop-style text meters (right column) ---------------------------------------------------------

WIDE = 96  # from this width the header has two columns, like htop; below it the text meters stack
SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "AUD": "A$", "CAD": "C$"}


def money(amount: float, currency: str) -> str:
    decimals = usage.CURRENCY_DECIMALS.get(currency, 2)
    number = f"{amount:,.{decimals}f}"
    sym = SYMBOLS.get(currency)
    return f"{sym}{number}" if sym else f"{number} {currency}"


def meter_account(state: State, st: Style) -> str | None:
    p = state.profile
    if p is None:
        return st.dim("unavailable") if state.profile_error else st.dim("…")
    email = p.get("email") if state.show_email else profile.mask_email(p.get("email"))
    parts = [st.bold(p["name"]) if p.get("name") else None, st.dim(email) if email else None]
    return " ".join(x for x in parts if x) or st.dim("unknown")


def meter_plan(state: State, st: Style) -> str | None:
    p = state.profile
    if p is None:
        return None
    parts = [st.bold(p["plan"]) if p.get("plan") else None, p.get("org")]
    return " · ".join(x for x in parts if x) or None


def alert_when(key: str, at: float, now: float) -> str:
    """'23:20', or 'Wed 10:30' on another day (a 5-hour window never needs the day)."""
    when, today = dt.datetime.fromtimestamp(at), dt.datetime.fromtimestamp(now)
    return f"{when:%H:%M}" if key == "five_hour" or when.date() == today.date() else f"{when:%a %H:%M}"


def current_alerts(state: State) -> list[tuple[str, float]]:
    """Alerts for windows still on screen whose expected time hasn't passed."""
    return [(k, at) for k, at in state.alerts if k in (state.summary or {}) and at > state.now]


def alert_text(state: State, room: int | None = None) -> str | None:
    """One line for all alerts, or None. With `room`, the longest wording that fits.

    One limit: '7-day limit likely ~Wed 10:30, 1d4h early'. Several share the line:
    '5-hour ~23:20 + 7-day ~Wed 10:30'.
    """
    found = current_alerts(state)
    if not found:
        return None
    names = [f"{_label(k, state.summary[k])} ~{alert_when(k, at, state.now)}" for k, at in found]
    if len(found) == 1:
        key, at = found[0]
        label, when = _label(key, state.summary[key]), alert_when(key, at, state.now)
        reset = parse_ts(state.summary[key]["resets_at"])
        early = f", {short_span(reset.timestamp() - at)} early" if reset else ""
        forms = [f"{label} limit likely ~{when}{early}", f"{label} likely ~{when}{early}", f"{label} limit ~{when}", names[0]]
    else:
        forms = [" + ".join(names)] + [" + ".join(names[:n]) + f" +{len(names) - n}" for n in range(len(names) - 1, 0, -1)]
    return next((f for f in forms if room is None or len(f) <= room), forms[-1])


def meter_extra(state: State, st: Style) -> str | None:
    e = state.extra
    if e is None or not e.get("enabled"):
        return None  # nothing to show, so no row
    cur = e.get("currency") or "USD"
    used, limit, pct = e.get("used"), e.get("limit"), e.get("pct")
    if used is None:
        return "on"
    text = st.bold(money(used, cur))
    if limit is not None:
        text += f" of {money(limit, cur)}"
    if pct is not None:
        text += f" ({st.level(pct, f'{pct:.0f}%')})"
    return text


def meter_signin(state: State, st: Style) -> str | None:
    t = state.tokens
    if not t:
        return None
    at = t.get("relogin_at")
    if not at:
        login = "?"
    elif at <= state.now:
        return st.red("expired · restart to sign in")
    else:
        left = short_span(at - state.now)
        login = st.red(left) if at - state.now < 3 * 86400 else st.bold(left)
    text = f"{login} left"
    exp = t.get("expires_at")
    if isinstance(exp, (int, float)):
        text += f" · token refresh {short_span(exp - config.REFRESH_MARGIN_S - state.now)}"
    return text


def meter_updates(state: State, st: Style) -> str:
    counts = f"{st.bold(str(state.ok_count))} ok · " + (st.red(str(state.fail_count)) if state.fail_count else "0") + " failed"
    wait = short_span(state.next_at - state.now)
    if state.fetching:
        tail = st.cyan("updating…")
    elif state.held:
        tail = st.yellow(f"rate limited, next {wait}")
    elif state.failures:
        reason = short_reason(state.error)
        tail = st.red(f"retry {wait}" + (f": {reason}" if reason else ""))
    else:
        tail = f"next {st.bold(wait)}"
    return f"{counts} · {tail}"


def meter_version(state: State, st: Style) -> str | None:
    """Only when there is news."""
    v = state.version
    if v is None or not v.newer:
        return None
    then = "git pull" if v.kind == "git" else "installs at next start" if v.kind == "package" and state.update_auto else "see F2"
    return f"{st.bold(clean_message(v.latest, 20))} · {then}"


def meter_uptime(state: State, st: Style) -> str | None:
    return st.bold(short_span(state.now - state.started_at)) if state.started_at else None


def text_meters(state: State, st: Style, room: int | None = None) -> list[tuple[str, str]]:
    """(label, value) pairs in htop's right-column order; meters with nothing to say are left out."""
    alert = alert_text(state, room - len("Alert: ") if room else None)
    rows = [("Account", meter_account(state, st)), ("Plan", meter_plan(state, st)),
            ("Alert", st.red(alert) if alert else None),
            ("Extra usage", meter_extra(state, st)), ("Sign-in", meter_signin(state, st)),
            ("Updates", meter_updates(state, st)), ("Web", state.web),
            ("New version", meter_version(state, st)), ("Uptime", meter_uptime(state, st))]
    return [(label, value) for label, value in rows if value]


def _text_meter(label: str, value: str, st: Style) -> str:
    return f"{(st.red if label == 'Alert' else st.cyan)(label + ':')} {value}"


def header(state: State, width: int, st: Style) -> list[str]:
    """htop header: bar meters on the left, text meters on the right (stacked when narrow)."""
    left_w = width // 2
    right_w = width - left_w - 1
    texts = [_text_meter(l, v, st) for l, v in text_meters(state, st, right_w if width >= WIDE else width - 1)]
    if width >= WIDE:
        bars = bar_meters(state, left_w, st)
        rows = max(len(bars), len(texts))
        bars += [""] * (rows - len(bars))
        texts += [""] * (rows - len(texts))
        return [tui.fit(b, left_w) + " " + tui.fit(t, right_w).rstrip() for b, t in zip(bars, texts)]
    lines = bar_meters(state, width, st)
    i = 0
    while i < len(texts):  # two short meters per row where they fit
        a = " " + texts[i]
        if i + 1 < len(texts) and tui.visible_len(a) + 2 + tui.visible_len(texts[i + 1]) <= width:
            lines.append(a + "  " + texts[i + 1])
            i += 2
        else:
            lines.append(a)
            i += 1
    return lines


def bar_meters(state: State, width: int, st: Style) -> list[str]:
    summary = state.summary or {}
    if not summary:
        return [st.dim(" waiting for first update…")]
    lw = max([6] + [len(_label(k, w)) for k, w in summary.items()])
    return [_meter(_label(k, w), lw, w["used"], f"{w['used']:.1f}% {until(w['resets_at'], state.now, k)}", width, st)
            for k, w in summary.items()]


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


def alert_help(state: State) -> list[str]:
    """Help lines about the alerts: the method in use, and windows without an estimate."""
    return [f" Alerts use '{state.method}' (--method): shown when a limit is likely well before its reset"] + [
        f"   {label}: no estimate, {reason}" for label, reason in state.reasons.items()]


def render(state: State, history: History, panel: tui.Panel, width: int, height: int,
           st: Style, show_help: bool = False) -> list[str]:
    lines = header(state, width, st)

    room = height - len(lines) - 1  # rows left for the panel, keeping the function bar
    if room >= 1:
        if show_help:
            body = [st.bold(HELP[0])] + [st.cyan(h) if i < len(HELP) - 2 else st.dim(h)
                                         for i, h in enumerate(HELP[1:], 1)]
            body += [tui.fit(h, width).rstrip() for h in alert_help(state)]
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


# --- input -> action --------------------------------------------------------------------------------

KEY_ACTIONS = {
    "q": "quit", "f10": "quit",
    "s": "setup", "f2": "setup",
    "r": "update", "f5": "update",
    "?": "help", "h": "help", "f1": "help",
    "f9": "clear",
    "up": "scroll_up", "down": "scroll_down", "pgup": "page_up", "pgdn": "page_down",
    "home": "home", "end": "end", "esc": "close",
}


def action_for(event, height: int) -> str | None:
    """Map a decoded Key/Mouse event to an action name (None = ignore)."""
    if isinstance(event, tui.Key):
        action = KEY_ACTIONS.get(event.name)
    elif isinstance(event, tui.Mouse):
        if event.kind in ("wheel_up", "wheel_down"):
            action = event.kind
        elif event.kind == "click" and event.y == height - 1:
            action = FUNCTION_BAR.hit(event.x)
        else:
            action = None
    else:
        action = None
    return action
