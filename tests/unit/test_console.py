"""No-terminal loop, re-login text and fetch errors.

Checks: `_fmt_span`, `relogin_text`, the no-terminal loop (including the Fable part), fetch
error wrapping.
"""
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


def test_plain_line_has_plan_but_no_name_or_email(monkeypatch, capsys):
    class _Stop(Exception):
        pass

    def _stop(_):
        raise _Stop

    monkeypatch.setattr(console, "_fetch", lambda: (SUMMARY, None))
    monkeypatch.setattr(console, "_fetch_profile", lambda: ({"name": "Alex Tran", "email": "alex@example.com",
                                                            "plan": "Max 20x", "tier": None, "org": "Example Co"}, None))
    monkeypatch.setattr(console.time, "sleep", _stop)
    with pytest.raises(_Stop):
        console._run_plain(5)
    out = capsys.readouterr().out
    assert "plan Max 20x" in out
    assert "Alex" not in out and "alex@" not in out and "Example Co" not in out
