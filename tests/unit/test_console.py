"""Unit tests for claude_usage.console (no terminal, no network)."""
import time

import pytest

from claude_usage import console, store


@pytest.mark.parametrize("seconds,expected", [
    (0, "0m 00s"), (-5, "0m 00s"), (59, "0m 59s"), (61, "1m 01s"), (59.9, "0m 59s"),
    (3600, "1h 00m"), (3 * 3600 + 5 * 60 + 9, "3h 05m"),
    (86400, "1d 0h"), (2 * 86400 + 5 * 3600 + 59, "2d 5h"),
])
def test_fmt_span(seconds, expected):
    assert console._fmt_span(seconds) == expected


NOW = 1_800_000_000.0


def test_relogin_text_none():
    assert console.relogin_text(None, NOW) is None
    assert console.relogin_text({}, NOW) is None


def test_relogin_text_unknown():
    assert console.relogin_text({"access_token": "x", "relogin_at": None}, NOW) == "login again by: unknown"


def test_relogin_text_future():
    text = console.relogin_text({"relogin_at": NOW + 2 * 86400 + 3600}, NOW)
    assert text.startswith("login again by ")
    assert "(in 2d 1h)" in text
    assert "estimated" not in text


def test_relogin_text_estimated():
    text = console.relogin_text({"relogin_at": NOW + 3600, "relogin_estimated": True}, NOW)
    assert text.endswith(" (estimated)")


@pytest.mark.parametrize("delta", [0, -1, -86400])
def test_relogin_text_expired(delta):
    text = console.relogin_text({"relogin_at": NOW + delta}, NOW)
    assert text.startswith("login expired ")
    assert "restart to log in again" in text


SUMMARY = {"five_hour": {"used": 12.5, "left": 87.5, "resets_at": "2099-01-01T00:00:00Z"},
           "seven_day": {"used": 95.0, "left": 5.0, "resets_at": None}}


def test_render_plain():
    tokens = {"relogin_at": time.time() + 10 * 86400}
    lines = console.render(SUMMARY, "boom", time.time(), time.time() + 60, False,
                           console._Style(False), tokens)
    text = "\n".join(lines)
    assert "\033[" not in text
    assert "5-hour" in text and "7-day" in text
    assert "12.5% used" in text and "87.5% left" in text
    assert "95.0% used" in text and "5.0% left" in text
    assert "reset time unknown" in text
    assert "error: boom" in text
    assert "login again by" in text
    assert "next update in" in text


def test_render_no_data_and_fetching():
    lines = console.render(None, None, None, 0, True, console._Style(False), None)
    text = "\n".join(lines)
    assert "(no data yet)" in text
    assert "updated never" in text
    assert "updating" in text
    assert "login again" not in text


def test_render_color_on_has_escapes():
    lines = console.render(SUMMARY, None, None, 0, False, console._Style(True), None)
    assert any("\033[" in l for l in lines)


def test_render_bar_clamped():
    s = {"five_hour": {"used": 150.0, "left": 0.0, "resets_at": None}}
    lines = console.render(s, None, None, 0, False, console._Style(False), None)
    bar_line = next(l for l in lines if "5-hour" in l)
    assert bar_line.count("█") == console.BAR_WIDTH


class _Stop(Exception):
    pass


def _stop(*_):
    raise _Stop


def test_run_plain_prints_one_line(monkeypatch, capsys):
    monkeypatch.setattr(console, "_fetch", lambda: (SUMMARY, None))
    monkeypatch.setattr(console.time, "sleep", _stop)
    store.save(store.TOKENS, {"relogin_at": time.time() + 5 * 86400})
    with pytest.raises(_Stop):
        console._run_plain(5)
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    assert "5-hour 12.5% used (resets 2099-01-01T00:00:00Z)" in out[0]
    assert "7-day 95.0% used" in out[0]
    assert "login again by" in out[0]


def test_run_plain_error_line(monkeypatch, capsys):
    monkeypatch.setattr(console, "_fetch", lambda: (None, "nope"))
    monkeypatch.setattr(console.time, "sleep", _stop)
    with pytest.raises(_Stop):
        console._run_plain(5)
    assert "error: nope (retrying in" in capsys.readouterr().out


def test_run_without_tty_stops_on_ctrl_c(monkeypatch, capsys):
    monkeypatch.setattr(console, "_fetch", lambda: (SUMMARY, None))

    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(console.time, "sleep", interrupt)
    # pytest's captured stdin/stdout are not TTYs, so run() takes the plain path.
    assert console.run(1) == 0
    assert "5-hour" in capsys.readouterr().out


def test_fetch_wraps_errors(monkeypatch):
    from claude_usage import oauth, usage

    def fail():
        raise oauth.AuthError("not logged in")

    monkeypatch.setattr(usage, "fetch_raw", fail)
    assert console._fetch() == (None, "not logged in")


FABLE = {"used": 40.0, "left": 60.0, "resets_at": "2099-01-03T09:00:00Z", "label": "Fable", "weekly": True}


def test_render_shows_fable_weekly_row():
    summary = {**SUMMARY, "fable_7d": FABLE}
    lines = console.render(summary, None, NOW, NOW + 300, False, console._Style(False))
    i = next(i for i, l in enumerate(lines) if l.lstrip().startswith("Fable"))
    assert "40.0% used" in lines[i] and "60.0% left" in lines[i]
    assert lines[i + 1].lstrip().startswith("weekly") and "resets" in lines[i + 1] and "(in " in lines[i + 1]


def test_render_without_fable_has_no_weekly_line():
    lines = console.render(SUMMARY, None, NOW, NOW + 300, False, console._Style(False))
    assert not any("Fable" in l or l.lstrip().startswith("weekly") for l in lines)


def test_plan_rows_have_no_weekly_tag():
    summary = {k: {**v, "label": console.LABELS[k]} for k, v in SUMMARY.items()}
    lines = console.render(summary, None, NOW, NOW + 300, False, console._Style(False))
    assert not any(l.lstrip().startswith("weekly") for l in lines)


def test_plain_line_includes_fable(monkeypatch, capsys):
    class _Stop(Exception):
        pass

    def _stop(_):
        raise _Stop

    monkeypatch.setattr(console, "_fetch", lambda: ({**SUMMARY, "fable_7d": FABLE}, None))
    monkeypatch.setattr(console.time, "sleep", _stop)
    with pytest.raises(_Stop):
        console._run_plain(5)
    out = capsys.readouterr().out
    assert "Fable 7-day 40.0% used (resets 2099-01-03T09:00:00Z)" in out
