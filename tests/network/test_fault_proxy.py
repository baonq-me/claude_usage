"""The fault-injection proxy itself, mode by mode.

Checks: Every fault mode against the real fake server (pass, reset, close, hang, slow,
truncate, reset_after_request, delay), `down()`/`up()` on the same port, `plan()` order, a
seeded drop rate, unknown modes rejected, and a quick `stop()` with a hanging client.
"""
import json
import threading
import time
import urllib.parse

import pytest
import requests

from ..support.fake_server import FakeServer
from ..support.fault_proxy import FaultProxy

T = (0.5, 0.5)
USAGE = "/api/oauth/usage"
TOKEN = "/v1/oauth/token"


@pytest.fixture
def server():
    srv = FakeServer().start()
    yield srv
    srv.stop()


@pytest.fixture
def make_proxy(server):
    made = []

    def make(**kw):
        port = urllib.parse.urlsplit(server.base).port
        p = FaultProxy("127.0.0.1", port, **kw).start()
        made.append(p)
        return p

    yield make
    for p in made:
        p.stop()


@pytest.fixture
def proxy(make_proxy):
    return make_proxy()


def _get(proxy, **kw):
    return requests.get(proxy.base + USAGE, timeout=T, **kw)


def test_pass_is_transparent(server, proxy):
    r = _get(proxy)
    assert r.status_code == 401 and r.json() == {"error": "unauthorized"}
    server.access_token = "at-x"
    r = _get(proxy, headers={"Authorization": "Bearer at-x"})
    assert r.status_code == 200 and r.json() == server.usage
    assert proxy.log == ["pass", "pass"] and proxy.connections == 2


def test_pass_post(server, proxy):
    r = requests.post(proxy.base + TOKEN, json={"grant_type": "nope"}, timeout=T)
    assert r.status_code == 400 and r.json() == {"error": "unsupported_grant_type"}


@pytest.mark.parametrize("mode", ["reset", "close"])
def test_reset_and_close_raise_connection_error(server, proxy, mode):
    proxy.default = mode
    with pytest.raises(requests.ConnectionError):
        _get(proxy)
    assert server.requests == []
    assert proxy.log == [mode]


def test_hang_hits_read_timeout(server, proxy):
    proxy.default = "hang"
    t0 = time.monotonic()
    with pytest.raises(requests.ReadTimeout):
        _get(proxy)
    assert 0.4 < time.monotonic() - t0 < 1.5
    assert server.requests == []


def test_slow_completes_with_full_body(server, proxy):
    server.access_token = "at-x"
    proxy.plan(("slow", {"chunk": 16, "delay": 0.01}))
    t0 = time.monotonic()
    r = requests.get(proxy.base + USAGE, headers={"Authorization": "Bearer at-x"}, timeout=(0.5, 2))
    elapsed = time.monotonic() - t0
    assert r.status_code == 200 and r.json() == server.usage
    assert elapsed > 0.1  # >10 chunks of 16 bytes at 10 ms each
    assert proxy.log == ["slow"]


@pytest.mark.parametrize("mode", ["truncate", ("truncate", {"nbytes": 120}),
                                  ("truncate", {"fraction": 0.9})])
def test_truncate_breaks_the_response(server, proxy, mode):
    server.access_token = "at-x"
    proxy.plan(mode)
    try:
        r = _get(proxy, headers={"Authorization": "Bearer at-x"})
    except requests.RequestException:
        return
    with pytest.raises(ValueError):
        json.loads(r.text)


def test_reset_after_request_loses_response_but_server_processed_it(server, proxy):
    server.refresh_token = "rt-old"
    proxy.plan("reset_after_request")
    with pytest.raises(requests.ConnectionError):
        requests.post(proxy.base + TOKEN, json={"grant_type": "refresh_token",
                                                "refresh_token": "rt-old"}, timeout=T)
    assert [(q["method"], q["path"]) for q in server.requests] == [("POST", TOKEN)]
    assert server.refresh_token != "rt-old"  # rotated server-side; client never saw it


def test_delay_then_pass(server, proxy):
    proxy.plan(("delay", {"delay": 0.2}))
    t0 = time.monotonic()
    r = requests.get(proxy.base + USAGE, timeout=(0.5, 1))
    assert time.monotonic() - t0 >= 0.2
    assert r.status_code == 401
    assert proxy.log == ["delay"]


def test_down_refuses_and_up_restores_same_port(proxy):
    port = proxy.port
    assert _get(proxy).status_code == 401
    proxy.down()
    with pytest.raises(requests.ConnectionError):
        _get(proxy)
    proxy.up()
    assert proxy.port == port
    assert _get(proxy).status_code == 401
    assert proxy.connections == 2  # the refused attempt never reached the proxy


def test_plan_order_then_default(proxy):
    proxy.plan("reset", "pass", "close")
    with pytest.raises(requests.ConnectionError):
        _get(proxy)
    assert _get(proxy).status_code == 401
    with pytest.raises(requests.ConnectionError):
        _get(proxy)
    assert _get(proxy).status_code == 401
    assert proxy.log == ["reset", "pass", "close", "pass"]


def test_drop_rate_is_deterministic_per_seed(make_proxy):
    def run(p):
        p.drop_rate = 0.5
        for _ in range(12):
            try:
                _get(p)
            except requests.ConnectionError:
                pass
        return list(p.log)

    a = run(make_proxy(seed=7))
    b = run(make_proxy(seed=7))
    assert a == b
    assert set(a) == {"pass", "reset"}


def test_drop_mode_is_configurable(make_proxy):
    p = make_proxy(seed=1)
    p.drop_rate, p.drop_mode = 1.0, "close"
    with pytest.raises(requests.ConnectionError):
        _get(p)
    assert p.log == ["close"]


def test_unknown_mode_rejected(proxy):
    with pytest.raises(ValueError):
        proxy.plan("explode")
    with pytest.raises(ValueError):
        proxy.plan(("slow", {"bogus": 1}))


def test_stop_is_quick_with_hanging_connection(make_proxy):
    p = make_proxy()
    p.default = "hang"
    errors = []

    def call():
        try:
            requests.get(p.base + USAGE, timeout=(0.5, 5))
        except requests.RequestException as e:
            errors.append(e)

    t = threading.Thread(target=call, daemon=True)
    t.start()
    while p.connections == 0:
        time.sleep(0.01)
    t0 = time.monotonic()
    p.stop()
    assert time.monotonic() - t0 < 1.0
    t.join(timeout=2)
    assert not t.is_alive() and errors  # client saw the connection drop, not a 5 s hang
