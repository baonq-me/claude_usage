"""Console screen, history and input-to-action mapping.

Checks: The screen at many sizes (never wider or taller than the terminal), meters
and bars, the history panel and scrolling, status states, colours, help, keys, wheel and function-bar clicks to actions.
"""
import re

import pytest

from claude_usage import tui, views
from claude_usage.shapes import UpdateInfo

NOW = 1_800_000_000.0  # fixed clock so countdowns are exact
H = 3600
D = 86400


def iso(ts: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SUMMARY = {
    "five_hour": {"used": 24.0, "left": 76.0, "resets_at": iso(NOW + 6 * H + 59 * 60), "label": "5-hour"},
    "seven_day": {"used": 91.0, "left": 9.0, "resets_at": iso(NOW + 2 * D + 16 * H), "label": "7-day"},
    "fable_7d": {"used": 40.0, "left": 60.0, "resets_at": iso(NOW + 4 * D + 10 * H), "label": "Fable", "weekly": True},
}
PLAN_ONLY = {k: v for k, v in SUMMARY.items() if k != "fable_7d"}
TOKENS = {"relogin_at": NOW + 28 * D + 23 * H}
PLAIN = views.Style(False)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def state(**kw):
    base = dict(summary=SUMMARY, last_ok=NOW - 4, next_at=NOW + 4 * 60 + 56, tokens=TOKENS, now=NOW)
    base.update(kw)
    return views.State(**base)


def htop(width=60, height=12, st=PLAIN, history=None, panel=None, **kw):
    history = history or views.History()
    panel = panel or tui.Panel()
    return views.render(state(**kw), history, panel, width, height, st), history, panel


def strip(lines):
    return [ANSI.sub("", l) for l in lines]


def top(lines) -> int:
    """Index of the history panel's header row (the header above it can change height)."""
    return next(i for i, l in enumerate(lines) if ANSI.sub("", l).startswith(" TIME"))


def line_with(lines, text) -> str:
    return next(l for l in lines if text in ANSI.sub("", l))


# --- formatting -------------------------------------------------------------------------------

@pytest.mark.parametrize("seconds, text", [(0, "0s"), (45, "45s"), (296, "4m56s"), (6 * H + 59 * 60, "6h59m"),
                                           (2 * D + 16 * H, "2d16h"), (-5, "0s")])
def test_short_span(seconds, text):
    assert views.short_span(seconds) == text



# --- screen --------------------------------------------------------------------------------

def test_htop_meters_status_panel_and_bar():
    lines, _, _ = htop(width=60, height=12)
    assert len(lines) == 12
    meters = lines[:3]
    assert meters[0].startswith(" 5-hour [") and meters[0].endswith("24.0% 6h59m]")
    assert meters[1].startswith(" 7-day  [") and meters[1].endswith("91.0% 2d16h]")
    assert meters[2].startswith(" Fable  [") and meters[2].endswith("40.0% 4d10h]")
    assert all(len(m) == 60 for m in meters)  # meters fill the width like htop
    assert "Sign-in: 28d23h left" in line_with(lines, "Sign-in:")
    assert "next 4m56s" in line_with(lines, "Updates:")
    assert "5-HOUR" not in lines[top(lines)]  # no columns until history has data
    assert lines[-1].startswith("F1Help  F2Setup F5UpdateF9Clear F10Quit")


@pytest.mark.parametrize("used, filled", [(0, 0), (10, 5), (50, 25), (100, 50), (150, 50)])
def test_htop_bar_length_tracks_percent_and_is_clamped(used, filled):
    """Like htop: bars fill the inner width in proportion; the value text overlays the right end."""
    s = {"five_hour": {"used": used, "left": 0, "resets_at": None, "label": "5-hour"}}
    lines, _, _ = htop(width=60, summary=s)
    inner = lines[0][lines[0].index("[") + 1:lines[0].rindex("]")]
    text = f"{used:.1f}% idle"  # 5-hour window with no reset time
    assert len(inner) == 60 - 1 - 6 - 1 - 2 == 50
    assert inner.endswith(text)
    assert inner.count("|") == min(filled, 50 - len(text) - 1)  # always a space before the number
    assert not inner.replace(text, "").endswith("|")


def test_htop_bars_grow_with_width():
    narrow, _, _ = htop(width=50)
    wider, _, _ = htop(width=90)  # both below the two-column width
    assert wider[0].count("|") > narrow[0].count("|")
    assert len(wider[0]) == 90
    two_col, _, _ = htop(width=120)  # two columns: the bar meter takes the left half
    assert two_col[0].index("]") == 120 // 2 - 1


def test_htop_too_narrow_shows_numbers_only():
    lines, _, _ = htop(width=20)
    assert "[" not in lines[0] and "24.0% 6h59m" in lines[0]


def test_htop_history_rows_newest_first_with_columns():
    hist = views.History()
    hist.record(NOW - 600, SUMMARY, None)
    hist.record(NOW - 300, None, "connection refused")
    hist.record(NOW, PLAN_ONLY, None)
    lines, _, panel = htop(width=70, height=14, history=hist)
    t = top(lines)
    header = lines[t]
    assert "TIME" in header and "5-HOUR" in header and "7-DAY" in header and "FABLE" in header and "EVENT" in header
    rows = lines[t + 1:t + 4]
    assert rows[0].rstrip().endswith("ok") and "24.0" in rows[0] and rows[0].split()[-2] == "-"  # no Fable this time
    assert "connection refused" in rows[1] and rows[1].count("-") >= 3
    assert "40.0" in rows[2]
    assert panel.height == 14 - t - 1 - 1  # header rows, panel header, function bar


def test_htop_panel_takes_leftover_height_and_pads():
    hist = views.History()
    for i in range(3):
        hist.record(NOW - i, SUMMARY, None)
    lines, _, panel = htop(height=20, history=hist)
    t = top(lines)
    assert len(lines) == 20 and panel.height == 20 - t - 2 and lines[-2] == ""


def test_htop_small_height_keeps_function_bar():
    lines, _, _ = htop(height=3)
    assert len(lines) == 3 and lines[-1].startswith("F1Help")


def test_htop_wheel_scroll_moves_visible_rows():
    hist = views.History()
    for i in range(30):
        hist.record(NOW - i * 300, {"five_hour": {**SUMMARY["five_hour"], "used": float(i)}}, None)
    # Recorded oldest first, so the newest row (29.0) is on top and 0.0 is the oldest.
    lines, _, panel = htop(height=14, history=hist, summary=PLAN_ONLY)
    t = top(lines)
    assert lines[t + 1].split()[1] == "29.0"
    panel.scroll(3)
    lines2, _, _ = htop(height=14, history=hist, panel=panel, summary=PLAN_ONLY)
    assert lines2[t + 1].split()[1] == "26.0"
    panel.scroll(1000)
    lines3, _, _ = htop(height=14, history=hist, panel=panel, summary=PLAN_ONLY)
    assert lines3[-2].split()[1] == "0.0"  # clamped: the oldest row is the last one shown
    assert panel.scroll_v == panel.max_scroll == 30 - panel.height


def test_htop_status_states():
    def text(**kw):
        return "\n".join(strip(htop(width=120, **kw)[0]))
    assert "Updates: 0 ok · 0 failed · updating…" in text(fetching=True)
    assert "rate limited, next 4m56s" in text(held=True, failures=1)
    assert "retry 4m56s" in text(failures=2)
    assert "Sign-in:" not in text(tokens=None)
    assert "Sign-in: ? left" in text(tokens={"relogin_at": None})
    assert "Sign-in: expired · restart to sign in" in text(tokens={"relogin_at": NOW - 1})


def test_htop_colours():
    lines, _, _ = htop(st=views.Style(True), height=12, tokens={"relogin_at": NOW + 2 * D})
    assert "\x1b[31m" in lines[1]       # 7-day at 91% is red
    assert "\x1b[32m" in lines[0]       # 5-hour at 24% is green
    assert "\x1b[31m2d0h" in line_with(lines, "Sign-in:")   # sign-in under 3 days is red
    assert "\x1b[36mSign-in:" in line_with(lines, "Sign-in:")  # htop-style cyan label
    assert "\x1b[30;46m" in lines[top(lines)]    # panel header black on teal
    assert all(tui.visible_len(l) <= 60 for l in lines)


def test_htop_no_data_yet():
    lines, _, _ = htop(summary=None, last_ok=None)
    assert "waiting for first update" in lines[0] and "Updates: 0 ok" in "\n".join(lines)


def test_htop_help_overlay_replaces_panel():
    lines = views.render(state(), views.History(), tui.Panel(), 70, 14, PLAIN, show_help=True)
    text = "\n".join(lines)
    assert "claude_usage keys" in text and "scroll history" in text and "Shift-drag" in text
    assert "TIME" not in text and lines[-1].startswith("F1Help")


@pytest.mark.parametrize("width, height", [(40, 8), (60, 10), (80, 24), (160, 50)])
def test_screen_fits_the_terminal(width, height):
    hist = views.History()
    for i in range(100):
        hist.record(NOW - i, SUMMARY, None if i % 7 else "timeout")
    for st in (PLAIN, views.Style(True)):
        lines = views.render(state(), hist, tui.Panel(), width, height, st)
        assert len(lines) == height
        assert all(tui.visible_len(tui.fit(l, width)) == width for l in lines)


# --- history ------------------------------------------------------------------------------------

def test_history_is_capped_and_newest_first():
    h = views.History(maxlen=5)
    for i in range(8):
        h.record(NOW + i, {"five_hour": {**SUMMARY["five_hour"], "used": float(i)}}, None)
    assert len(h) == 5 and [e.values["five_hour"] for e in h.entries] == [7.0, 6.0, 5.0, 4.0, 3.0]


def test_history_default_cap_is_a_day_of_updates():
    assert views.HISTORY_MAX == 288


def test_history_events_and_clear():
    h = views.History()
    h.record(NOW, None, "rate limited (HTTP 429)", held=True)
    h.record(NOW, None, None)
    assert [e.level for e in h.entries] == ["error", "held"] and h.entries[0].event == "update failed"
    assert "\x1b[33m" in h.rows(views.Style(True))[1]
    h.clear()
    assert len(h) == 0


def test_history_holds_no_secrets():
    h = views.History()
    h.record(NOW, SUMMARY, None)
    assert set(vars(h.entries[0])) == {"at", "values", "event", "level"}


# --- input -> action -------------------------------------------------------------------------------

K, M = tui.Key, tui.Mouse


@pytest.mark.parametrize("name, action", [("q", "quit"), ("f10", "quit"), ("r", "update"), ("f5", "update"),
                                          ("l", None), ("f2", "setup"), ("s", "setup"), ("f1", "help"), ("?", "help"),
                                          ("f9", "clear"), ("up", "scroll_up"), ("down", "scroll_down"),
                                          ("pgup", "page_up"), ("pgdn", "page_down"), ("home", "home"),
                                          ("end", "end"), ("esc", "close"), ("x", None)])
def test_keys(name, action):
    assert views.action_for(K(name), 24) == action


# Bar: "F1Help  " 0-7, "F2Setup " 8-15, "F5Update" 16-23, "F9Clear " 24-31, "F10Quit  " 32-40.
@pytest.mark.parametrize("x, action", [(0, "help"), (7, "help"), (8, "setup"), (15, "setup"), (16, "update"),
                                       (23, "update"), (24, "clear"), (31, "clear"), (32, "quit"), (40, "quit"),
                                       (41, None), (59, None)])
def test_click_on_function_bar(x, action):
    assert views.action_for(M("click", x, 23), 24) == action


def test_wheel_scrolls():
    assert views.action_for(M("wheel_down", 5, 8), 24) == "wheel_down"
    assert views.action_for(M("wheel_up", 5, 8), 24) == "wheel_up"


def test_click_elsewhere_ignored():
    assert views.action_for(M("click", 2, 5), 24) is None
    assert views.action_for(M("right_click", 2, 23), 24) is None


# --- messages can never break the screen ---------------------------------------------------------

NASTY = "usage request failed: HTTP 502 <html>\n<body>\tbad\r gateway\x1b[2J\x07</body>\n</html>"
CONTROL = re.compile(r"[\x00-\x1a\x1c-\x1f\x7f]")  # any control char except ESC (colour codes are fine)


def test_clean_message_makes_one_safe_line():
    text = views.clean_message(NASTY)
    assert text == "usage request failed: HTTP 502 <html> <body> bad gateway </body> </html>"
    assert views.clean_message("x" * 500).endswith("…") and len(views.clean_message("x" * 500)) == 200
    assert views.clean_message(None) == "" and views.clean_message("  ") == ""


def test_nasty_error_never_breaks_the_screen():
    hist = views.History()
    hist.record(NOW, None, NASTY)
    st = state(failures=1, error=NASTY)
    for style in (PLAIN, views.Style(True)):
        for line in views.render(st, hist, tui.Panel(), 80, 12, style):
            fitted = ANSI.sub("", tui.fit(line, 80))
            assert not CONTROL.search(fitted) and "\x1b" not in fitted
            assert tui.visible_len(tui.fit(line, 80)) == 80


def test_failure_reason_shown():
    st = state(failures=2, error="connection refused by 127.0.0.1")
    lines = views.render(st, views.History(), tui.Panel(), 200, 12, PLAIN)
    assert "retry 4m56s: connection refused by 127.0.0.1" in line_with(lines, "Updates:")


def test_web_address_in_every_place_it_belongs():
    url = "http://127.0.0.1:8765"
    assert any(f"Web: {url}" in l for l in htop(width=110, height=20, web=url)[0])
    assert any("Web: off · can't use port 80" in l for l in htop(width=60, height=20, web="off · can't use port 80")[0])
    assert not any("Web:" in l for l in htop(width=110, height=20)[0])


@pytest.mark.parametrize("kind, auto, text", [("package", False, "1.1.0 · see F2"), ("package", True, "1.1.0 · installs at next start"),
                                              ("git", True, "1.1.0 · git pull"), ("other", True, "1.1.0 · see F2")])
def test_new_version_row_only_when_there_is_news(kind, auto, text):
    news = UpdateInfo("1.0.0", kind, "1.1.0", newer=True)
    assert f"New version: {text}" in line_with(htop(width=110, height=20, version=news, update_auto=auto)[0], "New version:")
    for quiet in (None, UpdateInfo("1.0.0"), UpdateInfo("1.0.0", kind, "1.0.0")):
        assert not any("New version" in l for l in htop(width=110, height=20, version=quiet)[0])
