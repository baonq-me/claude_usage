"""The htop header: text meters, two columns, stacking.

Checks: The htop header: text meter order and values (account, masked or full email, plan,
extra usage in USD/JPY/KWD/EUR, sign-in, updates, uptime), two columns at 96–200 columns,
stacking at 40–95, long values cut, every size fits, the compact account line has no email,
the line layout shows no account.
"""
import re

import pytest

from claude_usage import tui, views

NOW = 1_800_000_000.0
H, D = 3600, 86400
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PLAIN = views.Style(False)

SUMMARY = {
    "five_hour": {"used": 24.0, "left": 76.0, "resets_at": None, "label": "5-hour"},
    "seven_day": {"used": 91.0, "left": 9.0, "resets_at": None, "label": "7-day"},
    "fable_7d": {"used": 40.0, "left": 60.0, "resets_at": None, "label": "Fable", "weekly": True},
}
PROFILE = {"name": "Alex Tran", "email": "alex@example.com", "plan": "Max 20x", "tier": "default_claude_max_20x",
           "org": "Example Co"}
EXTRA = {"enabled": True, "used": 12.4, "limit": 50.0, "pct": 24.8, "currency": "USD"}
TOKENS = {"relogin_at": NOW + 28 * D + 23 * H, "expires_at": NOW + 56 * 60}


def state(**kw):
    base = dict(summary=SUMMARY, next_at=NOW + 296, tokens=TOKENS, now=NOW, profile=PROFILE, extra=EXTRA,
                ok_count=27, fail_count=1, started_at=NOW - 2 * H - 13 * 60)
    base.update(kw)
    return views.State(**base)


def text(lines):
    return "\n".join(ANSI.sub("", l) for l in lines)


# --- text meters ---------------------------------------------------------------------------------

def test_text_meters_in_htop_order():
    labels = [label for label, _ in views.text_meters(state(), PLAIN)]
    assert labels == ["Account", "Plan", "Extra usage", "Sign-in", "Updates", "Uptime"]


def test_meter_values():
    m = dict(views.text_meters(state(), PLAIN))
    assert m["Account"] == "Alex Tran a•••@example.com"
    assert m["Plan"] == "Max 20x · Example Co"
    assert m["Extra usage"] == "$12.40 of $50.00 (25%)"
    assert m["Sign-in"] == "28d23h left · token refresh 51m00s"
    assert m["Updates"] == "27 ok · 1 failed · next 4m56s"
    assert m["Uptime"] == "2h13m"


def test_show_email_in_full_only_when_asked():
    assert "alex@example.com" in dict(views.text_meters(state(show_email=True), PLAIN))["Account"]
    assert "alex@example.com" not in text(views.header(state(), 120, PLAIN))


@pytest.mark.parametrize("profile, error, value", [
    (None, None, "…"), (None, "HTTP 503", "unavailable"),
    ({"name": None, "email": None, "plan": None, "tier": None, "org": None}, None, "unknown"),
    ({"name": "Alex Tran", "email": None, "plan": None, "tier": None, "org": None}, None, "Alex Tran"),
])
def test_account_meter_states(profile, error, value):
    assert dict(views.text_meters(state(profile=profile, profile_error=error), PLAIN))["Account"] == value


def test_plan_meter_left_out_without_profile():
    assert "Plan" not in dict(views.text_meters(state(profile=None), PLAIN))


@pytest.mark.parametrize("extra, value", [
    (None, None),
    ({"enabled": False, "used": None, "limit": None, "pct": None, "currency": "USD"}, "off"),
    ({"enabled": True, "used": None, "limit": None, "pct": None, "currency": "USD"}, "on"),
    ({"enabled": True, "used": 3.5, "limit": None, "pct": None, "currency": "USD"}, "$3.50"),
    ({"enabled": True, "used": 1200, "limit": 5000, "pct": 24.0, "currency": "JPY"}, "¥1,200 of ¥5,000 (24%)"),
    ({"enabled": True, "used": 1.234, "limit": None, "pct": None, "currency": "KWD"}, "1.234 KWD"),
    ({"enabled": True, "used": 1999.5, "limit": 2000, "pct": 99.9, "currency": "EUR"}, "€1,999.50 of €2,000.00 (100%)"),
])
def test_extra_usage_meter(extra, value):
    assert dict(views.text_meters(state(extra=extra), PLAIN)).get("Extra usage") == value


def test_extra_usage_colour_follows_level():
    m = dict(views.text_meters(state(extra={**EXTRA, "pct": 95.0}), views.Style(True)))
    assert "\x1b[31m95%" in m["Extra usage"]


@pytest.mark.parametrize("tokens, value", [
    (None, None),
    ({"relogin_at": None}, "? left"),
    ({"relogin_at": NOW + 2 * D}, "2d0h left"),
    ({"relogin_at": NOW - 1}, "expired · restart to sign in"),
])
def test_signin_meter(tokens, value):
    assert dict(views.text_meters(state(tokens=tokens), PLAIN)).get("Sign-in") == value


@pytest.mark.parametrize("kw, value", [
    (dict(fetching=True), "27 ok · 1 failed · updating…"),
    (dict(held=True, failures=1), "27 ok · 1 failed · rate limited, next 4m56s"),
    (dict(failures=2, error="connection refused"), "27 ok · 1 failed · retry 4m56s: connection refused"),
    (dict(ok_count=0, fail_count=0), "0 ok · 0 failed · next 4m56s"),
])
def test_updates_meter(kw, value):
    assert dict(views.text_meters(state(**kw), PLAIN))["Updates"] == value


def test_uptime_left_out_without_start_time():
    assert "Uptime" not in dict(views.text_meters(state(started_at=None), PLAIN))


# --- header layout --------------------------------------------------------------------------------

@pytest.mark.parametrize("width", [96, 120, 200])
def test_wide_header_has_two_columns(width):
    lines = views.header(state(), width, PLAIN)
    assert len(lines) == 6  # the taller column: six text meters
    half = width // 2
    assert lines[0].startswith(" 5-hour [") and lines[0][half - 1] == "]"
    assert lines[0][half + 1:].startswith("Account: Alex Tran")
    assert lines[3].strip().startswith("Sign-in:") and lines[3][:half].strip() == ""  # left column ran out
    assert all(tui.visible_len(l) <= width for l in lines)


@pytest.mark.parametrize("width", [40, 60, 95])
def test_narrow_header_stacks(width):
    lines = views.header(state(), width, PLAIN)
    assert lines[0].startswith(" 5-hour [") and lines[2].startswith(" Fable")
    assert "Account:" in text(lines[3:]) and "Uptime:" in text(lines[3:])
    assert all(not l.startswith(" 5-hour") for l in lines[3:])
    assert all(tui.visible_len(tui.fit(l, width)) == width for l in lines)


def test_narrow_header_pairs_short_meters():
    """Two meters share a row only when both fit; long ones get a row of their own."""
    lines = views.header(state(), 60, PLAIN)
    assert any("Updates:" in l and "Uptime:" in l for l in lines)        # short enough to pair
    assert not any("Plan:" in l and "Extra usage:" in l for l in lines)  # together they'd overflow 60
    assert all(len(l) <= 60 for l in lines)


def test_long_values_are_cut_not_wrapped():
    long = {**PROFILE, "name": "A" * 200, "org": "B" * 200}
    for width in (60, 120):
        lines = views.render_htop(state(profile=long), views.History(), tui.Panel(), width, 20, views.Style(True))
        assert len(lines) == 20
        assert all(tui.visible_len(tui.fit(l, width)) == width for l in lines)


@pytest.mark.parametrize("width, height", [(40, 8), (60, 12), (96, 14), (120, 30), (200, 50)])
def test_full_htop_screen_fits(width, height):
    lines = views.render_htop(state(), views.History(), tui.Panel(), width, height, views.Style(True))
    assert len(lines) == height and lines[-1].startswith("\x1b") or lines[-1].startswith("F1")
    assert all(tui.visible_len(tui.fit(l, width)) == width for l in lines)


def test_wide_header_frees_rows_for_history():
    hist = views.History()
    for i in range(50):
        hist.record(NOW - i, SUMMARY, None)
    wide, narrow = tui.Panel(), tui.Panel()
    views.render_htop(state(), hist, wide, 120, 30, PLAIN)
    views.render_htop(state(), hist, narrow, 60, 30, PLAIN)
    assert wide.height > narrow.height


# --- compact account line ---------------------------------------------------------------------------

def test_compact_has_account_line_without_email():
    lines = views.render_compact(state(), 80, 24, PLAIN)
    assert lines[0] == "Alex Tran · Max 20x · Example Co"
    assert "@" not in text(lines) and len(lines) == 5


def test_compact_without_profile_is_unchanged():
    assert len(views.render_compact(state(profile=None), 80, 24, PLAIN)) == 4


def test_line_layout_never_shows_account():
    [line] = views.render_line(state(), 200, 1, PLAIN)
    assert "Alex" not in line and "@" not in line and "Max 20x" not in line
