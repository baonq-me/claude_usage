"""Usage fetch: 401 refresh, 429 hold, summarize.

Checks: Usage headers, 401 then refresh then retry, errors, `summarize`, 429 raises
`RateLimited` with the right hold (Retry-After, default 5 min, cap 1 h) and no retry.
"""
import time
from unittest import mock

import pytest

from claude_usage import config, oauth, store, usage, net

from ..support.mocks import fake_response, token_body

USAGE = {"five_hour": {"utilization": 12.5, "resets_at": "2026-12-06T10:00:00Z"},
         "seven_day": {"utilization": 40, "resets_at": "2026-12-10T00:00:00Z"}}


@pytest.fixture
def logged_in(default_config):
    store.save(store.TOKENS, {"access_token": "at-1", "refresh_token": "rt-1",
                              "expires_at": time.time() + 86400, "scope": "user:profile",
                              "relogin_at": time.time() + 86400})


def test_fetch_raw_headers(logged_in, monkeypatch):
    get = mock.Mock(return_value=fake_response(200, USAGE))
    monkeypatch.setattr(net.requests, "get", get)
    assert usage.fetch_raw() == USAGE
    (url,), kw = get.call_args
    assert url == config.USAGE_URL
    assert kw["headers"]["Authorization"] == "Bearer at-1"
    assert kw["headers"]["anthropic-beta"] == "oauth-2025-04-20"


def test_fetch_raw_401_refreshes_once_and_retries(logged_in, monkeypatch):
    get = mock.Mock(side_effect=[fake_response(401, text="expired"), fake_response(200, USAGE)])
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2", refresh="rt-2")))
    monkeypatch.setattr(net.requests, "get", get)
    monkeypatch.setattr(net.requests, "post", post)
    assert usage.fetch_raw() == USAGE
    assert post.call_count == 1
    assert [c.kwargs["headers"]["Authorization"] for c in get.call_args_list] == ["Bearer at-1", "Bearer at-2"]
    assert store.load(store.TOKENS)["refresh_token"] == "rt-2"


def test_fetch_raw_second_401_raises(logged_in, monkeypatch):
    get = mock.Mock(return_value=fake_response(401, text="expired"))
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2")))
    monkeypatch.setattr(net.requests, "get", get)
    monkeypatch.setattr(net.requests, "post", post)
    with pytest.raises(oauth.AuthError):
        usage.fetch_raw()
    assert get.call_count == 2
    assert post.call_count == 1


@pytest.mark.parametrize("status", [403, 429, 500])
def test_fetch_raw_non_ok(logged_in, monkeypatch, status):
    monkeypatch.setattr(net.requests, "get", mock.Mock(return_value=fake_response(status, text="bad")))
    with pytest.raises(oauth.AuthError, match=f"HTTP {status}"):
        usage.fetch_raw()


def test_fetch_raw_not_logged_in(default_config, monkeypatch):
    get = mock.Mock()
    monkeypatch.setattr(net.requests, "get", get)
    with pytest.raises(oauth.AuthError, match="not logged in"):
        usage.fetch_raw()
    get.assert_not_called()


def test_summarize():
    s = usage.summarize(USAGE)
    assert s == {"five_hour": {"used": 12.5, "left": 87.5, "resets_at": "2026-12-06T10:00:00Z", "label": "5-hour"},
                 "seven_day": {"used": 40.0, "left": 60.0, "resets_at": "2026-12-10T00:00:00Z", "label": "7-day"}}


def test_summarize_null_windows():
    s = usage.summarize({"five_hour": None, "seven_day": {"utilization": None}})
    assert s == {"seven_day": {"used": 0.0, "left": 100.0, "resets_at": None, "label": "7-day"}}


@pytest.mark.parametrize("window", [None, {}, {"utilization": None, "resets_at": None}])
def test_summarize_leaves_out_a_missing_five_hour_window(window):
    assert list(usage.summarize({"five_hour": window, "seven_day": {"utilization": 3}})) == ["seven_day"]
    assert list(usage.summarize({"seven_day": {"utilization": 3}})) == ["seven_day"]


def test_summarize_keeps_a_five_hour_window_that_has_not_started():
    assert usage.summarize({"five_hour": {"utilization": 0, "resets_at": None}})["five_hour"]["used"] == 0.0


def test_summarize_left_never_negative():
    s = usage.summarize({"five_hour": {"utilization": 130}, "seven_day": {"utilization": 100}})
    assert s["five_hour"]["left"] == 0.0
    assert s["seven_day"]["left"] == 0.0


def _rate_limited(monkeypatch, headers):
    r = fake_response(429, {"error": {"type": "rate_limit_error"}})
    r.headers = headers
    get = mock.Mock(return_value=r)
    monkeypatch.setattr(net.requests, "get", get)
    return get


@pytest.mark.parametrize("headers, hold", [({}, 300.0), ({"Retry-After": "90"}, 90.0),
                                           ({"Retry-After": "86400"}, 3600.0), ({"Retry-After": "x"}, 300.0)])
def test_429_raises_rate_limited_with_hold(default_config, monkeypatch, headers, hold):
    store.save(store.TOKENS, {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600,
                              "scope": "user:profile"})
    get = _rate_limited(monkeypatch, headers)
    with pytest.raises(usage.RateLimited) as e:
        usage.fetch_raw()
    assert e.value.hold_s == hold and get.call_count == 1  # asked once, no retry
    assert isinstance(e.value, oauth.AuthError) and "429" in str(e.value)
