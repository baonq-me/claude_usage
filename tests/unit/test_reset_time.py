"""Reset times: missing, Unix seconds or milliseconds, numbers as text, and unreadable values.

Checks: The 5-hour window with no reset time shows "idle" (it starts with the next message)
instead of "?", other windows show "–", and only an unreadable value shows "?". This holds in
every layout, in `--once` and in the no-terminal line ("not started" instead of "None").
`usage._iso` accepts ISO text, Unix seconds or milliseconds as numbers or digit strings,
ignores blanks, and never raises on out-of-range values.
"""
import time

import pytest

from claude_usage import __main__ as cli
from claude_usage import console, tui, usage, views

NOW = 1_800_000_000.0
PLAIN = views.Style(False)


# --- parsing ------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("2026-12-08T15:00:00Z", "2026-12-08T15:00:00Z"),
    (1797300000, "2026-12-15T02:00:00Z"),
    (1797300000.9, "2026-12-15T02:00:00Z"),
    ("1797300000", "2026-12-15T02:00:00Z"),
    (" 1797300000 ", "2026-12-15T02:00:00Z"),
    (1797300000000, "2026-12-15T02:00:00Z"),       # milliseconds
    ("1797300000000", "2026-12-15T02:00:00Z"),
    (None, None), ("", None), ("   ", None), (True, None), ([], None), ({}, None),
    (10 ** 30, None), (-10 ** 30, None),             # out of range: no crash
])
def test_iso(value, expected):
    assert usage._iso(value) == expected


def test_summarize_never_crashes_on_odd_reset_values():
    for v in (10 ** 30, "1e400", float("inf"), "-1", "garbage"):
        s = usage.summarize({"five_hour": {"utilization": 1, "resets_at": v}})
        assert "five_hour" in s


# --- what the screen shows -------------------------------------------------------------------------

@pytest.mark.parametrize("key, ts, text", [
    ("five_hour", None, "idle"), ("five_hour", "", "idle"),
    ("seven_day", None, "–"), ("fable_7d", None, "–"),
    ("five_hour", "garbage", "?"), ("seven_day", "garbage", "?"),
])
def test_until_explains_a_missing_reset(key, ts, text):
    assert views.until(ts, NOW, key) == text


def test_until_still_counts_down():
    assert views.until("2027-01-15T08:00:00Z", NOW, "five_hour") not in ("idle", "–", "?")


def test_until_without_key_keeps_working():
    assert views.until(None, NOW) == "–" and views.until("x", NOW) == "?"


IDLE_SUMMARY = usage.summarize({"five_hour": {"utilization": 0, "resets_at": None},
                                "seven_day": {"utilization": 5, "resets_at": "2099-01-01T00:00:00Z"}})


def idle_state():
    return views.State(summary=IDLE_SUMMARY, next_at=NOW + 300, now=NOW)


def test_htop_meter_shows_idle_not_question_mark():
    line = views.header(idle_state(), 60, PLAIN)[0]
    assert line.endswith("0.0% idle]") and "?" not in line


def test_no_five_hour_row_in_any_layout_when_the_plan_has_none():
    s = views.State(summary=usage.summarize({"five_hour": None, "seven_day": {"utilization": 5}}), next_at=NOW + 300, now=NOW)
    for layout in views.LAYOUTS:
        text = "\n".join(views.render(layout, s, views.History(), tui.Panel(), 100, 20, PLAIN))
        assert "5-hour" not in text and "5h " not in text and "idle" not in text


def test_compact_and_line_show_idle():
    compact = views.render_compact(idle_state(), 80, 24, PLAIN)[0]
    assert "│   idle" in compact and "?" not in compact
    assert views.render_line(idle_state(), 80, 1, PLAIN)[0].startswith("5h 0% idle │")


def test_every_layout_free_of_question_marks_when_idle():
    for layout in views.LAYOUTS:
        text = "\n".join(views.render(layout, idle_state(), views.History(), tui.Panel(), 100, 20, PLAIN))
        assert "?" not in text.replace("F1Help", "")


# --- logs and --once -------------------------------------------------------------------------------

@pytest.mark.parametrize("key, ts, text", [
    ("five_hour", None, "not started"),
    ("seven_day", None, "unknown"),
    ("five_hour", "2026-12-08T15:00:00Z", "2026-12-08T15:00:00Z"),
])
def test_reset_label(key, ts, text):
    assert views.reset_label(key, ts) == text


def test_once_prints_not_started_instead_of_none(monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw",
                        lambda: {"five_hour": {"utilization": 0, "resets_at": None}, "seven_day": {"utilization": 2}})
    monkeypatch.setattr(cli, "_plan", lambda: None)
    assert cli.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "resets not started" in out and "None" not in out


def test_plain_line_prints_not_started_instead_of_none(monkeypatch, capsys):
    class _Stop(Exception):
        pass

    def _stop(_):
        raise _Stop

    monkeypatch.setattr(console, "_fetch", lambda: (IDLE_SUMMARY, None))
    monkeypatch.setattr(console, "_fetch_profile", lambda: (None, "skip"))
    monkeypatch.setattr(console.time, "sleep", _stop)
    with pytest.raises(_Stop):
        console._run_plain(5)
    out = capsys.readouterr().out
    assert "5-hour 0.0% used (resets not started)" in out and "None" not in out


@pytest.mark.parametrize("ts", ["0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"])
def test_impossible_dates_never_break_a_layout(ts):
    s = views.State(summary=usage.summarize({"five_hour": {"utilization": 1, "resets_at": ts}}), next_at=NOW + 300, now=NOW)
    for layout in views.LAYOUTS:
        assert "?" in "\n".join(views.render(layout, s, views.History(), tui.Panel(), 100, 20, PLAIN)).replace("F1Help", "")


@pytest.mark.parametrize("used", [float("nan"), float("inf")])
def test_unusable_percentages_are_a_failed_update(used):
    with pytest.raises(ValueError, match="utilization"):
        usage.summarize({"seven_day": {"utilization": used}})
    row = {"kind": "weekly_scoped", "percent": used, "scope": {"model": {"display_name": "Fable"}}}
    assert usage.model_limits({"limits": [row]}) == {}
