"""The Setup screen (F2): options, keys, mouse and drawing.

Checks: Every page, what each key and click does, typing a port or text and refused values, the
rules between the two update boxes, installs that can't update themselves, "set by" and other
notes, the release notes view, hostile text from outside, frames that keep their shape at every
size, and random keys and clicks that never raise and always leave valid values.
"""
import random

import pytest

from claude_usage import settings, tui, views
from claude_usage.setup_screen import CATEGORIES, INTERVALS, Setup
from claude_usage.shapes import UpdateInfo

NOW = 1_800_000_000.0
PLAIN, COLOR = views.Style(False), views.Style(True)
DEFAULTS = {name: f.default for name, f in settings.FIELDS.items()}
INFO = UpdateInfo("1.0.0")
NEW = UpdateInfo("1.0.0", latest="1.1.0", newer=True, checked_at=NOW - 60, notes=("Setup screen", "  - saved settings"))
GIT = UpdateInfo("1.0.0", kind="git", latest="1.1.0", newer=True)
OTHER = UpdateInfo("1.0.0", kind="other")
EVIL = "\x1b[31mred\x1b]0;title\x07\x9b2J\r\n\t\u202e\ud800日本😀\x00" * 5
HOSTILE = UpdateInfo(EVIL, latest=EVIL, newer=True, notes=(EVIL, "", "x" * 500, "日本" * 90), checked_at=float("nan"), error=EVIL)
W, H = 92, 20


def state(**kw):
    summary = {"five_hour": {"used": 71.0, "left": 29.0, "resets_at": None, "label": "5-hour"},
               "seven_day": {"used": 74.0, "left": 26.0, "resets_at": None, "label": "7-day"}}
    return views.State(**{"summary": summary, "now": NOW, "next_at": NOW + 296, "profile": {"plan": "Max 20x"}, **kw})


def setup(start="Display", set_by=None, **values):
    return Setup({**DEFAULTS, **values}, set_by or {}, start)


def press(s, *names, info=INFO, size=(W, H)):
    """Press the keys; the answer to the last one."""
    done = None
    for name in names:
        done = s.handle(tui.Key(name), info, *size)
    return done


def frame(s, info=INFO, width=W, height=H, st=PLAIN, checking=False, **kw):
    lines = s.render(state(**kw), info, width, height, st, checking)
    assert len(lines) == height
    assert all(tui.visible_len(line) <= width for line in lines), (width, height)
    return lines


def text(s, *a, **kw):
    return "\n".join(frame(s, *a, **kw))


def click(s, what, info=INFO, size=(W, H), kind="click", nth=0):
    """Click on the first character of `what` as drawn; the row is found on screen."""
    rows = [(y, line.index(what)) for y, line in enumerate(frame(s, info, *size)) if what in line]
    y, x = rows[nth]
    return s.handle(tui.Mouse(kind, x, y), info, *size)


# --- pages ------------------------------------------------------------------------------------

@pytest.mark.parametrize("page, expected", [
    ("Display", ["Update every    < 300 s >", "[x] Mouse", "[ ] Show full email"]),
    ("Alerts", ["Method          < pace >", "pace      you keep", "routine   your usual", "odds      similar", "all       two of"]),
    ("Dashboard", ["[x] Run the web dashboard", "Port            8765", "Data folder     ~/.claude_usage", "Machine name    automatic"]),
    ("Updates", ["[ ] Tell me about new versions", "[ ] Install updates automatically", "Version       1.0.0",
                 "Last checked  never", "[ Check now ]"])])
def test_page_shows_its_options(page, expected):
    shown = text(setup(page))
    assert all(e in shown for e in expected), shown
    assert ">" + page in shown and all(c in shown for c in CATEGORIES)


def test_unknown_start_page_and_bad_values_fall_back():
    s = Setup({"port": 0, "method": [], "mouse": "yes"}, {}, "Nope")
    assert s.values == DEFAULTS and s.changed == {} and "Update every" in text(s)


def test_frame_order():
    lines = frame(setup())
    assert "5-hour" in lines[0] and "Plan: Max 20x" in lines[0] and "Updates:" in lines[1] and lines[2] == ""
    assert lines[3].startswith(" Setup") and "Display" in lines[3]
    assert "F10Save" in lines[-1] and "EscCancel" in lines[-1] and lines[-2].startswith(" Applies at once.")


def test_meters_leave_first():
    assert "Plan:" not in text(setup(), width=60)
    assert "Plan:" not in text(setup(), height=11)
    assert "Plan:" in text(setup(), height=14)


def test_narrow_screen_shows_one_pane():
    s = setup("Dashboard")
    assert "Setup · Dashboard" in text(s, width=40, height=10) and "Alerts" not in text(s, width=40, height=10)
    press(s, "left", size=(40, 10))
    assert ">Dashboard" in text(s, width=40, height=10) and "Port" not in text(s, width=40, height=10)


def test_value_is_visible_at_20_columns():
    s = setup("Dashboard")
    press(s, "down")
    assert ">Port 8765" in text(s, width=20, height=3)


def test_narrow_header_click_goes_to_the_categories():
    s = setup()
    s.handle(tui.Mouse("click", 3, 0), INFO, 40, 10)
    assert ">Display" in text(s, width=40, height=10)


@pytest.mark.parametrize("height", range(3, 12))
def test_selected_option_stays_visible(height):
    for page in CATEGORIES:
        s = setup(page)
        for _ in range(6):
            assert any(line[17:].startswith(">") or " >[" in line for line in frame(s, NEW, 60, height)), (page, height)
            press(s, "down", info=NEW, size=(60, height))


# --- keys ----------------------------------------------------------------------------------------

def test_move_and_switch_panes():
    s = setup()
    press(s, "left", "down", "down")
    assert ">Dashboard" in text(s) and " >[x] Run" not in text(s)
    press(s, "right", "down")
    assert ">Port" in text(s)
    press(s, "tab", "end")
    assert ">Updates" in text(s)
    press(s, "tab", "end")
    assert ">[ Check now ]" in text(s)
    press(s, "home")
    assert ">[ ] Tell me" in text(s)


def test_enter_on_a_category_goes_to_its_options():
    s = setup()
    assert press(s, "left", "enter") is None and s.changed == {}
    assert press(s, "down", " ") == "changed" and s.values["mouse"] is False


@pytest.mark.parametrize("key", [" ", "enter"])
def test_box_changes_and_back(key):
    s = setup()
    assert press(s, "down", key) == "changed" and s.changed == {"mouse": False}
    assert press(s, key) == "changed" and s.changed == {}


@pytest.mark.parametrize("start, key, end", [
    (300, " ", 600), (3600, " ", 60), (86400, " ", 60), (300, "+", 600), (300, "-", 120), (450, "+", 600), (450, "-", 300),
    (30, "+", 60), (30, "-", 30), (60, "-", 60), (3600, "+", 3600), (86400, "-", 3600), (86400, "+", 86400), (61, "-", 60)])
def test_interval_steps(start, key, end):
    s = setup(interval=start)
    assert press(s, key) == ("changed" if end != start else None) and s.values["interval"] == end


def test_interval_goes_through_all_steps():
    s, seen = setup(interval=60), [60]
    while press(s, "+"):
        seen.append(s.values["interval"])
    assert tuple(seen) == INTERVALS


def test_method_goes_round_both_ways():
    s = setup("Alerts")
    assert [press(s, " ") and s.values["method"] for _ in range(4)] == ["routine", "odds", "all", "pace"]
    press(s, "-")
    assert s.values["method"] == "all"


def test_port_steps_inside_its_range():
    s = setup("Dashboard", port=65535)
    assert press(s, "down", "+") is None and press(s, "-") == "changed" and s.changed == {"port": 65534}


def test_step_keys_do_nothing_elsewhere():
    s = setup()
    assert press(s, "down", "+") is None and press(s, "left", "-") is None and s.changed == {}


@pytest.mark.parametrize("key, action", [("f10", "save"), ("esc", "cancel"), ("q", "cancel"), ("f5", None), ("x", None), ("é", None)])
def test_leaving(key, action):
    assert press(setup(), key) == action


def test_check_now():
    s = setup("Updates")
    assert press(s, "end", "enter") == "check"
    assert "checking…" in text(s, checking=True)


# --- typing ---------------------------------------------------------------------------------------

def test_type_a_port():
    s = setup("Dashboard")
    press(s, "down", "enter", "backspace", "x", "q", " ", "6")
    assert "8766_" in text(s) and "EnterAccept" in text(s)
    assert s.values["port"] == 8765
    assert press(s, "enter") == "changed" and s.changed == {"port": 8766}


@pytest.mark.parametrize("width", [92, 40])
def test_bad_port_keeps_the_editor_open(width):
    s = setup("Dashboard")
    press(s, "down", "enter")
    assert press(s, "0", "enter", size=(width, 10)) is None
    assert "must be a whole number from 1 to 65535" in text(s, width=width, height=10) and "87650_" in text(s)
    press(s, "backspace")
    assert "must be" not in text(s)
    assert press(s, "enter") is None and s.changed == {}


def test_escape_leaves_the_text_first():
    s = setup("Dashboard")
    press(s, "down", "enter", "1")
    assert press(s, "esc") is None and s.values["port"] == 8765 and "_" not in frame(s)[5]
    assert press(s, "esc") == "cancel"


def test_type_a_name_with_q_spaces_and_other_alphabets():
    s = setup("Dashboard")
    assert press(s, "end", "enter", *"q đ日", "f1", "up", "tab", "enter") == "changed"
    assert s.values["machine"] == "q đ日"


def type_bytes(s, data):
    """Real terminal bytes through the decoder; every answer that is not None."""
    decoder = tui.Decoder()
    return [a for e in decoder.feed(data) + decoder.flush() if (a := s.handle(e, INFO, W, H))]


def test_real_terminal_input():
    s = setup()
    assert type_bytes(s, b"\x1b[B ") == ["changed"] and s.changed == {"mouse": False}
    assert type_bytes(s, b"\t\x1b[B\x1b[B\x1b[C\x1b[B\r\x7f6\r+-") == ["changed"] * 3 and s.changed["port"] == 8766
    assert type_bytes(s, b"\x1b[21~") == ["save"] and type_bytes(s, b"\x1b") == ["cancel"]


def test_pasted_text_is_typed_and_its_newline_accepts():
    s = setup("Dashboard")
    press(s, "end", "enter")
    assert type_bytes(s, "\x1b[200~Mac é\n\x1b[201~".encode()) == ["changed"]
    assert s.values["machine"] == "mac é"       # the decoder gives small letters only


def test_capitals_already_there_stay():
    s = setup("Dashboard", data_dir="/Users/A")
    press(s, "down", "down", "enter", "b", "enter")
    assert s.values["data_dir"] == "/Users/Ab"


@pytest.mark.parametrize("item, typed, why", [("data_dir", "", "can't be empty"), ("machine", "x" * 61, "up to 60"),
                                             ("machine", settings.LOCAL, "ordinary characters")])
def test_refused_text(item, typed, why):
    s = setup("Dashboard", data_dir="a")
    press(s, *["down"] * (2 if item == "data_dir" else 3), "enter", "backspace", *typed)
    assert press(s, "enter") is None and why in text(s) and s.changed == {}


def test_f10_while_typing_accepts_then_saves():
    s = setup("Dashboard")
    press(s, "down", "enter", "backspace")
    assert press(s, "f10") == "save" and s.changed == {"port": 876}
    press(s, "enter", *"9999")
    assert press(s, "f10") is None and "must be" in text(s)


def test_long_text_shows_its_end():
    s = setup("Dashboard", data_dir="/" + "a" * 900 + "end")
    press(s, "down", "down", "enter")
    for width in (92, 60, 40, 20):
        assert "end_" in text(s, width=width)


# --- mouse ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [(92, 20), (60, 16), (40, 10)])
def test_click_selects_and_a_box_click_changes(size):
    s = setup()
    assert click(s, "Show full", size=size) is None and s.changed == {}
    assert ">[ ] Show full" in text(s, INFO, *size)
    assert click(s, "[x] Mouse", size=size) == "changed" and s.changed == {"mouse": False}


def test_click_on_a_category():
    s = setup()
    click(s, "Alerts")
    assert ">Alerts" in text(s) and "Method" in text(s)


def test_click_on_a_choice():
    s = setup()
    assert click(s, "< 300") == "changed" and s.values["interval"] == 120
    assert click(s, "120 s") == "changed" and s.values["interval"] == 300
    assert click(s, "300 s") == "changed"
    x = frame(s)[4].rindex(">")
    s.handle(tui.Mouse("click", x, 4), INFO, W, H)
    assert s.values["interval"] == 900


def test_click_on_a_value_opens_the_editor_and_a_click_elsewhere_accepts():
    s = setup("Dashboard")
    click(s, "8765")
    press(s, "backspace")
    assert click(s, "[x] Run") == "changed" and s.changed == {"port": 876}   # the box itself is only selected
    assert ">[x] Run" in text(s)


def test_click_elsewhere_with_bad_text_stays():
    s = setup("Dashboard")
    click(s, "8765")
    press(s, "0")
    assert click(s, "Alerts") is None and "87650_" in text(s) and "must be" in text(s)


def test_click_on_buttons_and_function_bar():
    s = setup("Updates")
    assert click(s, "[ Check now") == "check"
    assert click(s, "Save") == "save" and click(s, "Cancel") == "cancel"
    click(s, "Pane")
    click(s, "Move")
    assert ">Updates" in text(s) and ">[ Check" not in text(s)
    click(s, "Pane")
    assert click(s, "Change") == "check"
    assert s.handle(tui.Mouse("click", W - 1, H - 1), INFO, W, H) is None


def test_wheel_moves_and_right_click_does_nothing():
    s = setup()
    s.handle(tui.Mouse("wheel_down", 30, 5), INFO, W, H)
    assert ">[x] Mouse" in text(s)
    s.handle(tui.Mouse("wheel_up", 30, 5), INFO, W, H)
    assert ">Update every" in text(s)
    assert click(s, "[x] Mouse", kind="right_click") is None and s.changed == {}


def test_click_before_the_first_frame():
    s = setup()
    assert s.handle(tui.Mouse("click", 18, 2), INFO, W, H) == "changed" and s.changed == {"mouse": False}


# --- updates --------------------------------------------------------------------------------------

def test_the_two_boxes_go_together():
    s = setup("Updates")
    assert press(s, "down", " ") == "changed" and s.changed == {"update_check": True, "update_auto": True}
    assert press(s, "up", " ") == "changed" and s.changed == {}
    press(s, " ", "down", " ", " ")
    assert s.changed == {"update_check": True}


@pytest.mark.parametrize("info, why", [(GIT, "not available in a git clone"), (OTHER, "not available for this kind of install"),
                                      (UpdateInfo("1", kind="odd"), "not available for this kind")])
def test_auto_update_not_available(info, why):
    s = setup("Updates")
    assert press(s, "down", " ", info=info) is None and click(s, "[-]", info) is None and s.changed == {}
    assert "[-] Install updates automatically   " + why in text(s, info)
    assert why.capitalize() in frame(s, info, 60, 16)[-2]
    assert ("Update with   git pull" in text(s, info)) == (info.kind == "git")


def test_version_and_last_check():
    s = setup("Updates")
    assert "1.0.0   1.1.0 available" in text(s, NEW) and "Last checked  today " in text(s, NEW)
    assert "available" not in text(s) and "What's new" not in text(s)
    assert "up to date" in text(s, UpdateInfo("1.0.0", latest="1.0.0", checked_at=NOW - 5 * 86400))
    failed = UpdateInfo("1.0.0", error="no network")
    assert "never   failed: no network" in text(s, failed)
    press(s, "end", info=failed)
    assert "The last check failed: no network" in frame(s, failed)[-2]


@pytest.mark.parametrize("at", [float("nan"), float("inf"), 1e30, -1e30])
def test_impossible_check_time(at):
    assert "Last checked  unknown" in text(setup("Updates"), UpdateInfo("1.0.0", checked_at=at))


def test_notes_view_scrolls_and_goes_back():
    info = UpdateInfo("1.0.0", latest="1.1.0", newer=True, notes=tuple(f"line {i}." for i in range(40)))
    s = setup("Updates")
    press(s, "end", "enter", info=info)
    assert "What's new in 1.1.0" in text(s, info) and "line 0." in text(s, info)
    press(s, "down", info=info)
    assert "line 0." not in text(s, info) and "line 1." in text(s, info)
    press(s, "end", info=info)
    assert "line 39." in text(s, info)
    press(s, "pgup", "pgup", "pgup", "pgup", info=info)
    assert "line 0." in text(s, info)
    s.handle(tui.Mouse("wheel_down", 30, 8), info, W, H)
    assert "line 0." not in text(s, info)
    assert press(s, "esc", info=info) is None and ">[ What's new ]" in text(s, info)
    assert press(s, "esc", info=info) == "cancel"


def test_notes_view_closes_when_the_news_goes_away():
    s = setup("Updates")
    press(s, "end", "enter", info=NEW)
    assert "saved settings" in text(s, NEW) and "saved settings" not in text(s) and "Check now" in text(s)
    assert "What's new" not in text(s, UpdateInfo("1.0.0", latest="1.1.0", newer=True))


# --- notes under the options --------------------------------------------------------------------

@pytest.mark.parametrize("page, keys, note", [
    ("Display", [], "Applies at once."), ("Display", ["end"], "The email is shown only on this screen"),
    ("Alerts", [], "Applies at the next start."), ("Dashboard", [], "Applies at the next start."),
    ("Dashboard", ["down"], "Enter edits it"), ("Updates", [], "GitHub is contacted only while one of the two boxes is on, or by Check now."),
    ("Updates", ["left"], "GitHub is contacted only while"), ("Updates", ["end"], "GitHub is contacted only while"),
    ("Updates", ["down"], "Installs at the next start, before the sign-in.")])
def test_note(page, keys, note):
    s = setup(page)
    press(s, *keys)
    assert note in frame(s)[-2]


@pytest.mark.parametrize("method", ["routine", "odds", "all"])
def test_note_of_methods_that_read_logs(method):
    s = setup("Alerts", method=method)
    assert "Applies at the next start. Also reads token counts from Claude Code's local logs." in frame(s)[-2]
    assert "Applies at the next start. Also reads local token logs." in frame(s, width=60)[-2]


def test_note_of_a_waiting_update():
    s = setup("Updates", update_check=True, update_auto=True)
    press(s, "down", info=NEW)
    assert "1.1.0 installs at the next start." in frame(s, NEW)[-2]


def test_set_by_is_on_the_row_and_in_the_note_and_can_be_edited():
    s = setup("Dashboard", {"port": "--port"})
    press(s, "down")
    rows = frame(s)
    assert "8765   set by --port for this run" in rows[5] and "set by --port for this run" in rows[-2]
    press(s, "up")
    assert "\x1b[2m   set by --port for this run\x1b[0m" in text(s, st=COLOR)
    assert press(s, "down", "+") == "changed" and s.changed == {"port": 8766}


def test_message_stays_until_the_next_key():
    s = setup()
    s.message = "can't save: \x1b[2Jdisk full"
    for size in ((92, 20), (60, 3)):
        assert "can't save: disk full" in text(s, INFO, *size)
    press(s, "down")
    assert "can't save" not in text(s) and s.message == ""


# --- shape, colour and hostile text ----------------------------------------------------------------

def test_selection_without_colour_and_with():
    assert "\x1b" not in text(setup())
    shown = text(setup(), st=COLOR)
    assert "\x1b[7m Display" in shown and "\x1b[7m Update every" in shown and ">Display" not in shown


@pytest.mark.parametrize("page", CATEGORIES)
def test_every_size(page):
    s = setup(page, {"port": "--port", "update_check": "CLAUDE_USAGE_UPDATE_CHECK"})
    for width in [*range(20, 100, 3), 51, 52, 71, 72, 200]:
        for height in [*range(3, 16), 60]:
            frame(s, GIT, width, height)
    for size in ((0, 0), (1, 1), (5, 2), (0, 4)):
        s.render(state(), GIT, *size, PLAIN)


def test_hostile_text_never_reaches_the_screen():
    s = Setup({**DEFAULTS, "data_dir": "/日本" * 200, "machine": "😀" * 60}, {n: EVIL for n in settings.FIELDS})
    for page in range(4):
        press(s, "left", "home", *["down"] * page, "right", "end", "enter", info=HOSTILE)
        for size in ((92, 20), (60, 16), (40, 10), (20, 3)):
            s.message = EVIL if page == 1 else ""       # its colour codes are dropped too
            shown = "".join(frame(s, HOSTILE, *size, profile={"plan": EVIL}))
            assert all(c.isprintable() for c in shown)
            colored = "".join(frame(s, HOSTILE, *size, st=COLOR))
            assert all(c.isprintable() for c in tui._CSI_RE.sub("", colored))
        press(s, "esc", info=HOSTILE)


@pytest.mark.parametrize("seed", range(12))
def test_random_keys_and_clicks(seed):
    rnd = random.Random(seed)
    keys = ["up", "down", "left", "right", "tab", "enter", " ", "esc", "q", "backspace", "home", "end", "pgup", "pgdn",
            "+", "-", "f10", "f2", "1", "9", "a", "é", "日", "\u202e", "\ud800", "\x1b", "odd-key", ""]
    s = setup(rnd.choice(CATEGORIES), {"port": "--port"})
    size, info, st = (92, 20), NEW, PLAIN
    for _ in range(500):
        if rnd.random() < 0.05:
            size = rnd.randint(20, 200), rnd.randint(3, 60)
        if rnd.random() < 0.05:
            info = rnd.choice([INFO, NEW, GIT, OTHER, HOSTILE])
        if rnd.random() < 0.5:
            event = tui.Key(rnd.choice(keys))
        else:
            event = tui.Mouse(rnd.choice(["click"] * 4 + ["wheel_up", "wheel_down", "right_click"]),
                              rnd.randint(-2, size[0] + 2), rnd.randint(-2, size[1] + 2))
        before = dict(s.values)
        done = s.handle(event, info, *size)
        assert done in (None, "changed", "save", "cancel", "check")
        assert done in ("changed", "save") or s.values == before
        assert all(settings.clean(n, v) == v for n, v in s.values.items()) and list(s.values) == list(settings.FIELDS)
        assert s.values["update_check"] or not s.values["update_auto"]
        if rnd.random() < 0.7:
            frame(s, info, *size, st=rnd.choice([PLAIN, COLOR]), checking=rnd.random() < 0.2)
