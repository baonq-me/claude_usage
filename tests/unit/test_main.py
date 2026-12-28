"""CLI flags, code retries and exit codes.

Checks: Code retries, `main()` modes and exit codes.
"""
from unittest import mock

import pytest

from claude_usage import __main__ as cli
from claude_usage import oauth, store, net
from claude_usage.shapes import UpdateInfo

from ..support.mocks import fake_response, token_body


def _io(answers):
    it = iter(answers)
    outs = []
    return (lambda prompt="": next(it)), outs.append, outs


def test_login_retries_then_raises(default_config, monkeypatch):
    post = mock.Mock(return_value=fake_response(400, text="invalid_grant"))
    monkeypatch.setattr(net.requests, "post", post)
    read, out, outs = _io(["bad1", "bad2", "bad3", "never-read"])
    with pytest.raises(oauth.AuthError, match="invalid_grant"):
        cli.login(read=read, out=out)
    assert post.call_count == cli.MAX_CODE_ATTEMPTS == 3
    assert sum("Try again." in o for o in outs) == 2
    assert outs[1].startswith("https://claude.ai/oauth/authorize?E")


def test_login_succeeds_on_second_try(default_config, monkeypatch):
    post = mock.Mock(side_effect=[fake_response(400, text="invalid_grant"),
                                  fake_response(200, token_body())])
    monkeypatch.setattr(net.requests, "post", post)
    read, out, outs = _io(["bad", "good#x"])
    tokens = cli.login(read=read, out=out)
    assert tokens["access_token"] == "at-1"
    assert [c.kwargs["json"]["code"] for c in post.call_args_list] == ["bad", "good"]
    assert any("Signed in. Granted scope: user:profile" in o for o in outs)
    assert store.load(store.TOKENS)["access_token"] == "at-1"


def test_login_empty_code_counts_as_attempt(default_config, monkeypatch):
    post = mock.Mock(return_value=fake_response(200, token_body()))
    monkeypatch.setattr(net.requests, "post", post)
    read, out, _ = _io(["", "ok"])
    cli.login(read=read, out=out)
    assert post.call_count == 1


def test_main_once(default_config, monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw",
                        lambda: {"five_hour": {"utilization": 10, "resets_at": "R1"}, "seven_day": None})
    assert cli.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "five_hour  used  10.0%  left  90.0%  resets R1" in out
    assert "seven_day  used   0.0%  left 100.0%  resets unknown" in out


def test_main_once_raw(default_config, monkeypatch, capsys):
    import json
    raw = {"five_hour": {"utilization": 10}, "extra": [1, 2]}
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw", lambda: raw)
    assert cli.main(["--once", "--raw"]) == 0
    assert json.loads(capsys.readouterr().out) == raw


def test_main_auth_error_exit_1(monkeypatch, capsys):
    def fail():
        raise oauth.AuthError("nope")

    monkeypatch.setattr(cli, "login", fail)
    assert cli.main(["--once"]) == 1
    assert "error: nope" in capsys.readouterr().err


def test_main_eof_exit_1(monkeypatch):
    def eof():
        raise EOFError

    monkeypatch.setattr(cli, "login", eof)
    assert cli.main(["--once"]) == 1


def test_main_console_mode(monkeypatch):
    monkeypatch.setattr(cli, "login", lambda: None)
    run = mock.Mock(return_value=0)
    monkeypatch.setattr(cli.console, "run", run)
    assert cli.main(["--interval", "7"]) == 0
    assert run.call_args.args == (7,) and run.call_args.kwargs["mouse"] is True and run.call_args.kwargs["method"] == "pace"


def test_main_mouse_flag(monkeypatch):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.config, "MOUSE", True)
    monkeypatch.setattr(cli.config, "SHOW_EMAIL", False)
    run = mock.Mock(return_value=0)
    monkeypatch.setattr(cli.console, "run", run)
    assert cli.main(["--no-mouse"]) == 0
    assert run.call_args.args == (cli.config.POLL_INTERVAL_S,) and run.call_args.kwargs["mouse"] is False


@pytest.mark.parametrize("args", [["--layout", "htop"], ["--layout", "line"], ["--layout=compact"], ["--layout"]])
def test_removed_layout_option_says_so(capsys, args):
    with pytest.raises(SystemExit) as e:
        cli.main(args)
    assert e.value.code == 2 and "--layout was removed" in capsys.readouterr().err


def test_main_network_error_is_clean(monkeypatch, capsys):
    def boom():
        raise cli.requests.ConnectionError("unreachable")

    monkeypatch.setattr(cli, "login", boom)
    assert cli.main(["--once"]) == 1
    assert "error: unreachable" in capsys.readouterr().err


def test_login_retries_network_error(default_config, monkeypatch):
    post = mock.Mock(side_effect=[cli.requests.ConnectionError("down"),
                                  fake_response(200, token_body())])
    monkeypatch.setattr(net.requests, "post", post)
    read, out, outs = _io(["c1", "never-read"])
    # The dropped connection is retried inside net, so the same code is sent again
    # and the user is not asked twice.
    assert cli.login(read=read, out=out)["access_token"] == "at-1"
    assert [c.kwargs["json"]["code"] for c in post.call_args_list] == ["c1", "c1"]
    assert not any("error:" in o for o in outs)


def test_main_show_email_flag(monkeypatch):
    monkeypatch.setattr(cli, "login", lambda: None)
    run = mock.Mock(return_value=0)
    monkeypatch.setattr(cli.console, "run", run)
    cli.main(["--show-email"])
    assert run.call_args.kwargs["show_email"] is True


def test_once_prints_plan_but_nothing_personal(monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw", lambda: {"five_hour": {"utilization": 1}, "seven_day": {"utilization": 2}})
    monkeypatch.setattr(cli.profile, "fetch_raw", lambda: {
        "account": {"uuid": "a", "email": "alex@example.com", "display_name": "Alex Tran"},
        "organization": {"uuid": "o", "name": "Example Co", "plan_display_name": "Max 20x"}})
    assert cli.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "plan       Max 20x" in out
    assert "Alex" not in out and "alex@" not in out and "Example Co" not in out


def test_once_works_when_profile_fails(monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw", lambda: {"five_hour": {"utilization": 1}, "seven_day": {"utilization": 2}})

    def boom():
        raise cli.oauth.AuthError("profile request failed: HTTP 503")

    monkeypatch.setattr(cli.profile, "fetch_raw", boom)
    assert cli.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "five_hour" in out and "plan" not in out


@pytest.mark.parametrize("env, on", [("", True), ("0", False), ("off", False), ("1", True), (None, True)])
def test_web_setting(monkeypatch, env, on):
    import runpy
    monkeypatch.delenv("CLAUDE_USAGE_WEB", raising=False)
    if env is not None:
        monkeypatch.setenv("CLAUDE_USAGE_WEB", env)
    assert runpy.run_module("claude_usage.config")["WEB"] is on


def test_no_server_without_a_terminal(monkeypatch):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.web, "open_server", lambda *a: pytest.fail("no dashboard without a terminal"))
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: False))
    run = mock.Mock(return_value=0)
    monkeypatch.setattr(cli.console, "run", run)
    assert cli.main([]) == 0 and "board" not in run.call_args.kwargs


def test_bad_machine_name_matters_only_with_the_dashboard(monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.config, "MACHINE", "x" * 61)
    monkeypatch.setattr(cli.console, "run", lambda *a, **k: 0)
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: False))
    assert cli.main([]) == 0
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: True))
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    assert cli.main(["--no-web"]) == 0 and cli.main([]) == 1
    assert "machine name" in capsys.readouterr().err


def test_failed_sign_in_frees_the_port(monkeypatch, capsys):
    def fail():
        raise oauth.AuthError("nope")
    servers, real = [], cli.web.open_server
    monkeypatch.setattr(cli.web, "open_server", lambda *a: servers.append(real(*a)) or servers[0])
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: True))
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli, "login", fail)
    assert cli.main(["--port", "0"]) == 1 and servers[0].socket.fileno() == -1


# --- updates ---------------------------------------------------------------------------------------

def info(**kw):
    return UpdateInfo(**{**dict(current="1.0.0", kind="package", latest="1.1.0", notes=("Setup screen",), newer=True), **kw})


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: True))
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)


@pytest.mark.parametrize("found, code, text", [
    (dict(newer=False, latest="1.0.0"), 0, "1.0.0 is the newest version."), (dict(error="no network"), 1, ""),
    (dict(kind="git"), 0, "git pull"), (dict(kind="other"), 0, "See the README")])
def test_update_command_when_there_is_nothing_to_install(monkeypatch, capsys, found, code, text):
    monkeypatch.setattr(cli.updates, "check", lambda now: info(**found))
    monkeypatch.setattr(cli.updates, "install", lambda *a: pytest.fail("must not install"))
    assert cli.main(["update", "--yes"]) == code
    assert text in capsys.readouterr().out


@pytest.mark.parametrize("answer, installs", [("y", 1), ("", 0), ("n", 0)])
def test_update_command_asks_first(monkeypatch, capsys, terminal, answer, installs):
    done = []
    monkeypatch.setattr(cli.updates, "check", lambda now: info())
    monkeypatch.setattr(cli.updates, "install", lambda *a, **k: done.append(1) or "1.1.0")
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert cli.main(["update"]) == 0 and len(done) == installs
    assert "Setup screen" in capsys.readouterr().out


def test_update_command_without_a_terminal_needs_yes(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: False))
    monkeypatch.setattr(cli.updates, "check", lambda now: info())
    monkeypatch.setattr(cli.updates, "install", lambda *a, **k: pytest.fail("must ask"))
    assert cli.main(["update"]) == 0 and "--yes" in capsys.readouterr().out


def test_failed_update_is_one_clean_line(monkeypatch, capsys):
    def fail(*a, **k):
        raise cli.updates.UpdateError("1.1.0 didn't start, 1.0.0 was put back")
    monkeypatch.setattr(cli.updates, "check", lambda now: info())
    monkeypatch.setattr(cli.updates, "install", fail)
    assert cli.main(["update", "--yes"]) == 1
    assert capsys.readouterr().err == "error: 1.1.0 didn't start, 1.0.0 was put back\n"


@pytest.mark.parametrize("auto, marker, args, tries", [
    (True, None, [], 1), (True, None, ["serve"], 1), (False, None, [], 0), (True, "1.1.0", [], 0),
    (True, None, ["--once"], 0), (True, None, ["export"], 0)])
def test_updates_itself_only_at_a_start_in_a_terminal_before_the_sign_in(monkeypatch, terminal, auto, marker, args, tries):
    log = []
    monkeypatch.setattr(cli.config, "UPDATE_AUTO", auto)
    monkeypatch.setattr(cli.updates, "restarted", lambda: marker)
    monkeypatch.setattr(cli.updates, "at_start", lambda now, on, **k: log.append("update") or "1.1.0")

    def restart(argv):
        log.append(("restart", argv))
        raise SystemExit(0)
    monkeypatch.setattr(cli.updates, "restart", restart)
    for name in ("_console", "_serve", "_export"):
        monkeypatch.setattr(cli, name, lambda a: log.append("run") or 0)
    monkeypatch.setattr(cli, "login", lambda: log.append("run") or (_ for _ in ()).throw(oauth.AuthError("stop")))
    try:
        cli.main(args)
    except SystemExit:
        pass
    assert log == (["update", ("restart", args)] if tries else ["run"])


def test_no_automatic_update_without_a_terminal(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", mock.Mock(isatty=lambda: False))
    monkeypatch.setattr(cli.config, "UPDATE_AUTO", True)
    monkeypatch.setattr(cli.updates, "at_start", lambda *a, **k: pytest.fail("no terminal"))
    monkeypatch.setattr(cli, "_console", lambda a: 0)
    assert cli.main([]) == 0
