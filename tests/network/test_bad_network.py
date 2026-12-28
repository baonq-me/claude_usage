"""Bad networks: drops, hangs, outages, loss, 429/5xx, DNS.

Checks: Single faults hidden by a retry; poor wifi (slow, high latency); persistent faults
end in clean, time-bounded errors; outages and reconnect, a flapping link and a running
process that recovers; seeded random packet loss; 5xx retried, `Retry-After` waited out, 429
held without hammering; DNS failure; refresh during an outage and a lost refresh reply;
sign-in over a lossy link; the CLI with the server down; a console that quits at once while
a request hangs.

Covers dropped/reset connections, poor wifi (slow, delayed), hung servers, cut-off responses,
outages and reconnect, random packet loss, overloaded servers (429/5xx), DNS failure, token
refresh during an outage, a lost refresh response, the CLI with the server down, and a console
that stays responsive while a request hangs.
"""
import os
import pty
import select
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import pytest
import requests

from claude_usage import config, console, oauth, store, usage

from ..support.fake_server import FakeServer
from ..support.fault_proxy import FaultProxy

REPO = Path(__file__).resolve().parents[2]
TIMEOUT = 0.4  # connect and read timeout used in these tests


@pytest.fixture
def server():
    srv = FakeServer().start()
    yield srv
    srv.stop()


@pytest.fixture
def proxy(server):
    p = FaultProxy("127.0.0.1", urllib.parse.urlsplit(server.base).port, seed=1).start()
    yield p
    p.stop()


@pytest.fixture
def net_config(monkeypatch, proxy):
    """Point the package at the proxy with short timeouts and 2 retries (3 attempts)."""
    monkeypatch.setattr(config, "TOKEN_URL", proxy.base + "/v1/oauth/token")
    monkeypatch.setattr(config, "USAGE_URL", proxy.base + "/api/oauth/usage")
    monkeypatch.setattr(config, "CONNECT_TIMEOUT_S", TIMEOUT)
    monkeypatch.setattr(config, "READ_TIMEOUT_S", TIMEOUT)
    monkeypatch.setattr(config, "TOKEN_READ_TIMEOUT_S", TIMEOUT)
    monkeypatch.setattr(config, "HTTP_RETRIES", 2)
    monkeypatch.setattr(config, "FULL_SIGN_IN_LINK", False)
    monkeypatch.setattr(config, "SCOPES", "user:profile")
    return config


@pytest.fixture
def signed_in(net_config, proxy, server):
    """A completed sign-in over a clean link; the proxy log starts empty afterwards."""
    oauth.start_login()
    oauth.finish_login("code-ok#whatever")
    proxy.log.clear()
    server.requests.clear()
    return store.load(store.TOKENS)


def usage_calls(server):
    return [r for r in server.requests if r["path"] == "/api/oauth/usage"]


# --- single faults that a retry should hide -------------------------------------------

@pytest.mark.parametrize("fault", ["reset", "close", "hang", "truncate", "reset_after_request"])
def test_one_bad_connection_is_retried(signed_in, proxy, server, fault):
    proxy.plan(fault)
    data = usage.fetch_raw()
    assert data["five_hour"]["utilization"] == 23.0
    assert proxy.log == [fault, "pass"]


def test_two_drops_in_a_row_still_succeed(signed_in, proxy):
    proxy.plan("reset", "close")
    assert usage.fetch_raw()["seven_day"]["utilization"] == 61.5
    assert proxy.log == ["reset", "close", "pass"]


def test_poor_wifi_slow_drip_completes(signed_in, proxy):
    proxy.default = ("slow", {"chunk": 8, "delay": 0.005})
    t = time.monotonic()
    assert usage.fetch_raw()["five_hour"]["utilization"] == 23.0
    assert time.monotonic() - t > 0.05  # it really was slow
    assert proxy.log == ["slow"]


def test_high_latency_within_timeout(signed_in, proxy):
    proxy.default = ("delay", {"delay": TIMEOUT / 2})
    assert usage.fetch_raw()["five_hour"]["utilization"] == 23.0
    assert proxy.log == ["delay"]


def test_latency_beyond_timeout_then_ok(signed_in, proxy):
    proxy.plan(("delay", {"delay": TIMEOUT * 3}))
    assert usage.fetch_raw()["five_hour"]["utilization"] == 23.0
    assert proxy.log == ["delay", "pass"]


# --- faults that last: errors must be clean and bounded --------------------------------

@pytest.mark.parametrize("fault, error", [
    ("reset", requests.ConnectionError),
    ("close", requests.ConnectionError),
    ("hang", requests.Timeout),
])
def test_persistent_fault_raises_after_three_attempts(signed_in, proxy, fault, error):
    proxy.default = fault
    t = time.monotonic()
    with pytest.raises(error):
        usage.fetch_raw()
    assert proxy.log == [fault] * 3
    assert time.monotonic() - t < 3 * TIMEOUT + 1.5  # never stuck for long


def test_persistent_truncation_is_an_error_not_a_crash(signed_in, proxy):
    proxy.default = "truncate"
    data, error = console._fetch()[:2]
    assert data is None and error
    assert proxy.log == ["truncate"] * 3


@pytest.mark.parametrize("fault", ["reset", "close", "hang", "truncate"])
def test_console_fetch_never_raises(signed_in, proxy, fault):
    proxy.default = fault
    data, error = console._fetch()[:2]
    assert data is None and isinstance(error, str) and error


# --- outage and reconnect --------------------------------------------------------------

def test_server_unreachable_is_refused_cleanly(signed_in, proxy):
    before = proxy.connections
    proxy.down()
    data, error = console._fetch()[:2]
    assert data is None and error
    assert proxy.connections == before  # refused: no connection was ever accepted


def test_outage_then_reconnect(signed_in, proxy, monkeypatch):
    """Data on screen, link goes down for a while, comes back: the console recovers by itself."""
    monkeypatch.setattr(config, "CONSOLE_RETRY_MIN_S", 15.0)
    now = [1000.0]
    poller = console.Poller(300, clock=lambda: now[0])
    poller.poll()
    good = poller.summary
    assert good and poller.error is None

    proxy.down()
    waits = []
    for _ in range(3):
        now[0] = poller.next_at
        poller.poll()
        waits.append(poller.next_at - now[0])
    assert waits == [15, 30, 60]
    assert poller.summary == good and poller.failures == 3  # last numbers kept

    proxy.up()
    now[0] = poller.next_at
    poller.poll()
    assert poller.error is None and poller.failures == 0 and poller.last_ok == now[0]
    assert poller.next_at - now[0] == 300


def test_flapping_link(signed_in, proxy):
    """Up, down, up, down, up: every poll either has data or a clean error."""
    results = []
    for up in (True, False, True, False, True):
        proxy.up() if up else proxy.down()
        results.append(console._fetch()[0] is not None)
    assert results == [True, False, True, False, True]


def test_random_packet_loss(signed_in, proxy):
    """30% of connections dropped at random (seeded): retries hide almost all of it."""
    proxy.drop_rate = 0.3
    proxy.drop_mode = "reset"
    outcomes = [console._fetch()[:2] for _ in range(25)]
    ok = sum(1 for data, _ in outcomes if data is not None)
    assert ok >= 23  # a poll fails only if all 3 attempts drop (~2.7%)
    assert "reset" in proxy.log and "pass" in proxy.log
    assert all(err for data, err in outcomes if data is None)


def test_mixed_bad_network(signed_in, proxy):
    """Resets, hangs and cut-off replies mixed together, all on the same poll loop."""
    proxy.drop_rate = 0.4
    for mode in ("reset", "hang", "truncate", "close"):
        proxy.drop_mode = mode
        for _ in range(3):
            data, error = console._fetch()[:2]
            assert (data is None) != (error is None)


# --- overloaded server ------------------------------------------------------------------

@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_overloaded_server_is_retried(signed_in, server, status):
    server.usage_faults = [(status, {})]
    assert usage.fetch_raw()["five_hour"]["utilization"] == 23.0
    assert len(usage_calls(server)) == 2


def test_retry_after_is_honoured(signed_in, server, monkeypatch):
    monkeypatch.setattr(config, "RETRY_AFTER_MAX_S", 1.0)
    server.usage_faults = [(503, {"Retry-After": "0.3"})]
    t = time.monotonic()
    usage.fetch_raw()
    assert time.monotonic() - t >= 0.3


def test_overload_that_does_not_clear_is_an_error(signed_in, server):
    server.usage_faults = [(503, {})] * 3
    with pytest.raises(oauth.AuthError, match="HTTP 503"):
        usage.fetch_raw()
    assert len(usage_calls(server)) == 3


def test_rate_limit_is_not_hammered(signed_in, server, monkeypatch):
    """429 with Retry-After 600: one request, then the console holds off for 10 minutes."""
    server.usage_faults = [(429, {"Retry-After": "600"})] * 5
    now = [1000.0]
    poller = console.Poller(300, clock=lambda: now[0])
    poller.poll()
    assert len(usage_calls(server)) == 1  # no in-request retry
    assert poller.held_until == 1600.0 and "429" in poller.error
    for t in (1015, 1100, 1599):  # nothing is due during the hold, even after a keypress
        now[0] = t
        poller.update_now()
        assert not poller.due()
    server.usage_faults.clear()
    now[0] = 1600.0
    poller.poll()
    assert poller.error is None and len(usage_calls(server)) == 2


def test_rate_limit_without_retry_after_holds_five_minutes(signed_in, server):
    server.usage_faults = [(429, {})]
    data, error, hold = console._fetch()
    assert data is None and hold == 300.0 and len(usage_calls(server)) == 1


# --- DNS ----------------------------------------------------------------------------------

def test_dns_failure_is_a_clean_error(signed_in, monkeypatch):
    monkeypatch.setattr(config, "USAGE_URL", "http://usage.unresolvable.invalid/api/oauth/usage")
    calls = []

    def no_dns(host, *a, **kw):
        calls.append(host)
        raise socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    data, error = console._fetch()[:2]
    assert data is None and error
    assert calls.count("usage.unresolvable.invalid") == 3


# --- token refresh on a bad network ---------------------------------------------------------

def _expire_access_token():
    t = store.load(store.TOKENS)
    t["expires_at"] = time.time() - 1
    store.save(store.TOKENS, t)
    return t


def test_refresh_during_outage_keeps_tokens_then_recovers(signed_in, proxy, server):
    before = _expire_access_token()
    proxy.down()
    data, error = console._fetch()[:2]
    assert data is None and error
    assert store.load(store.TOKENS)["refresh_token"] == before["refresh_token"]  # nothing lost

    proxy.up()
    data, error = console._fetch()[:2]
    assert data is not None and error is None
    after = store.load(store.TOKENS)
    assert after["refresh_token"] != before["refresh_token"]  # rotated and replaced
    assert after["refresh_token"] == server.refresh_token


def test_refresh_dropped_before_server_sees_it_is_retried(signed_in, proxy, server):
    _expire_access_token()
    proxy.plan("reset")
    assert usage.fetch_raw()["five_hour"]["utilization"] == 23.0
    assert store.load(store.TOKENS)["refresh_token"] == server.refresh_token


def test_lost_refresh_response_needs_a_new_sign_in(signed_in, proxy, server):
    """The server rotated the refresh token but the reply never arrived.

    The old refresh token is now dead, so the retry is refused. This cannot be fixed on the
    client side; the app must report it clearly (it is shown as an error) instead of crashing.
    """
    before = _expire_access_token()
    proxy.plan("reset_after_request")
    data, error = console._fetch()[:2]
    assert data is None and "refresh failed" in error and "invalid_grant" in error
    assert proxy.log[:2] == ["reset_after_request", "pass"]
    assert store.load(store.TOKENS)["refresh_token"] == before["refresh_token"]


# --- sign-in on a bad network -----------------------------------------------------------------

@pytest.mark.parametrize("fault", ["reset", "close", "hang"])
def test_sign_in_survives_one_dropped_connection(net_config, proxy, fault):
    oauth.start_login()
    proxy.plan(fault)
    tokens = oauth.finish_login("code-ok#x")
    assert tokens["access_token"].startswith("at-")
    assert proxy.log == [fault, "pass"]


def test_sign_in_with_server_down_is_a_clean_error(net_config, proxy):
    from claude_usage import __main__ as cli
    proxy.down()
    outs = []
    answers = iter(["c1", "c2", "c3"])
    with pytest.raises(requests.ConnectionError):
        cli.login(read=lambda _="": next(answers), out=outs.append)
    assert sum("Try again." in o for o in outs) == 2


# --- the CLI and the console as real processes -------------------------------------------------

def _env(**extra):
    env = {k: v for k, v in os.environ.items() if (not k.startswith("CLAUDE_") or k == "CLAUDE_USAGE_SETTINGS")}
    env.update({"NO_PROXY": "127.0.0.1,localhost", "CLAUDE_CONNECT_TIMEOUT": str(TIMEOUT),
                "CLAUDE_READ_TIMEOUT": str(TIMEOUT), "CLAUDE_TOKEN_READ_TIMEOUT": str(TIMEOUT),
                "CLAUDE_RETRY_BACKOFF": "0.01", **extra})
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(k, None)
    return env


def test_cli_with_usage_server_down_exits_cleanly(server, proxy, tmp_path):
    proxy.down()
    env = _env(CLAUDE_TOKEN_URL=server.token_url, CLAUDE_USAGE_URL=proxy.base + "/api/oauth/usage")
    p = subprocess.run([sys.executable, "-m", "claude_usage", "--once"], input="code-ok#x\n", cwd=tmp_path,
                       env={**env, "PYTHONPATH": str(REPO)}, capture_output=True, text=True, timeout=20)
    assert p.returncode == 1
    assert "error:" in p.stderr and "Traceback" not in p.stderr
    assert list(tmp_path.iterdir()) == []


def test_cli_over_lossy_link_succeeds(server, proxy, tmp_path):
    proxy.plan("reset", "pass", "close")  # token exchange dropped once, usage dropped once
    env = _env(CLAUDE_TOKEN_URL=proxy.base + "/v1/oauth/token", CLAUDE_USAGE_URL=proxy.base + "/api/oauth/usage")
    p = subprocess.run([sys.executable, "-m", "claude_usage", "--once"], input="code-ok#x\n", cwd=tmp_path,
                       env={**env, "PYTHONPATH": str(REPO)}, capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    assert "five_hour" in p.stdout and "seven_day" in p.stdout
    assert proxy.log == ["reset", "pass", "close", "pass", "pass"]  # the last one reads the plan (profile)


CONSOLE_SCRIPT = r"""
import sys, time
sys.path.insert(0, {repo!r})
from claude_usage import console
console._fetch = lambda: time.sleep(60)   # a request that never comes back
sys.exit(console.run(300))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")
def test_console_stays_responsive_while_request_hangs(tmp_path):
    """Keys work while an update is stuck: q quits at once instead of waiting for the network."""
    master, slave = pty.openpty()
    proc = subprocess.Popen([sys.executable, "-c", CONSOLE_SCRIPT.format(repo=str(REPO))],
                            stdin=slave, stdout=slave, stderr=slave, cwd=tmp_path, env=_env(NO_COLOR="1"))
    os.close(slave)
    out = b""
    try:
        deadline = time.monotonic() + 5
        while b"pdating" not in out and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                out += os.read(master, 65536)
        assert b"pdating" in out  # "Updating…" status while the request hangs
        t = time.monotonic()
        os.write(master, b"q")
        # Keep draining the pty while waiting: a child blocked on a full pty buffer can't quit.
        while proc.poll() is None and time.monotonic() - t < 3:
            if select.select([master], [], [], 0.05)[0]:
                try:
                    os.read(master, 65536)
                except OSError:
                    break
        proc.wait(timeout=1)
        assert time.monotonic() - t < 1.5
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)


def _read_until(proc, buf: list[bytes], needle: bytes, timeout: float = 8.0) -> bytes:
    """Read the child's stdout until a line containing needle appears; return that line."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lines = b"".join(buf).split(b"\n")
        for i, line in enumerate(lines[:-1]):
            if needle in line:
                buf[:] = [b"\n".join(lines[i + 1:])]
                return line
        if select.select([proc.stdout], [], [], 0.1)[0]:
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            buf.append(chunk)
    raise AssertionError(f"no line with {needle!r} in time; got {b''.join(buf)[-500:]!r}")


def test_running_loop_survives_outage_and_reconnects(server, proxy, tmp_path):
    """The shipped update loop (no-terminal mode) as a real process: ok, link down, link back."""
    env = _env(CLAUDE_TOKEN_URL=server.token_url, CLAUDE_USAGE_URL=proxy.base + "/api/oauth/usage",
               CLAUDE_CONSOLE_RETRY="0.2", PYTHONPATH=str(REPO))
    proc = subprocess.Popen([sys.executable, "-m", "claude_usage", "--interval", "1"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=tmp_path, env=env)
    try:
        proc.stdin.write(b"code-ok#x\n")
        proc.stdin.close()
        buf: list[bytes] = []
        assert b"23.0% used" in _read_until(proc, buf, b"5-hour")
        proxy.down()
        line = _read_until(proc, buf, b"error:")
        assert b"retrying in" in line and b"Traceback" not in line
        proxy.up()
        assert b"23.0% used" in _read_until(proc, buf, b"5-hour")
        assert proc.poll() is None  # still running
    finally:
        proc.kill()
        proc.wait(5)
    assert list(tmp_path.iterdir()) == []
