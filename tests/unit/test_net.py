"""HTTP retries, backoff, Retry-After and timeouts.

Checks: Retry on each transient error, giving up, doubling backoff, 5xx retried, 4xx and 429
not, `Retry-After` honoured and capped, split connect/read timeouts.
"""
from unittest import mock

import pytest
import requests

from claude_usage import config, net

from ..support.mocks import fake_response


@pytest.fixture
def sleeps():
    return []


def _call(monkeypatch, sleeps, outcomes, method="get", **kw):
    """Run net.request with requests.<method> yielding `outcomes` (responses or exceptions)."""
    fn = mock.Mock(side_effect=outcomes)
    monkeypatch.setattr(net.requests, method, fn)
    result = net.request(method.upper(), "https://x.invalid/", sleep=sleeps.append, **kw)
    return result, fn


def with_headers(r, **headers):
    r.headers = headers
    return r


TRANSIENT = [
    requests.ConnectionError("connection refused"),
    requests.exceptions.ConnectTimeout("connect timeout"),
    requests.exceptions.ReadTimeout("read timeout"),
    requests.exceptions.ChunkedEncodingError("response ended early"),
    requests.exceptions.ContentDecodingError("bad gzip"),
]


@pytest.mark.parametrize("error", TRANSIENT, ids=lambda e: type(e).__name__)
def test_transient_error_then_success(monkeypatch, sleeps, error):
    r, fn = _call(monkeypatch, sleeps, [error, fake_response(200, {"ok": 1})])
    assert r.status_code == 200 and fn.call_count == 2
    assert len(sleeps) == 1


@pytest.mark.parametrize("error", TRANSIENT, ids=lambda e: type(e).__name__)
def test_gives_up_after_all_attempts(monkeypatch, sleeps, error):
    monkeypatch.setattr(config, "HTTP_RETRIES", 2)
    with pytest.raises(type(error)):
        _call(monkeypatch, sleeps, [error] * 5)
    assert len(sleeps) == 2  # 3 attempts, 2 waits


def test_backoff_doubles(monkeypatch, sleeps):
    monkeypatch.setattr(config, "HTTP_RETRIES", 3)
    monkeypatch.setattr(config, "RETRY_BACKOFF_S", 0.5)
    with pytest.raises(requests.ConnectionError):
        _call(monkeypatch, sleeps, [requests.ConnectionError()] * 4)
    assert sleeps == [0.5, 1.0, 2.0]


def test_no_retries_when_disabled(monkeypatch, sleeps):
    monkeypatch.setattr(config, "HTTP_RETRIES", 0)
    with pytest.raises(requests.ConnectionError):
        _call(monkeypatch, sleeps, [requests.ConnectionError(), fake_response(200)])
    assert sleeps == []


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_transient_status_retried(monkeypatch, sleeps, status):
    r, fn = _call(monkeypatch, sleeps, [with_headers(fake_response(status)), fake_response(200)])
    assert r.status_code == 200 and fn.call_count == 2


@pytest.mark.parametrize("status", [500, 503])
def test_transient_status_returned_after_last_attempt(monkeypatch, sleeps, status):
    monkeypatch.setattr(config, "HTTP_RETRIES", 1)
    r, fn = _call(monkeypatch, sleeps, [with_headers(fake_response(status)) for _ in range(3)])
    assert r.status_code == status and fn.call_count == 2  # caller turns it into an error


@pytest.mark.parametrize("status", [200, 400, 401, 403, 404, 429])
def test_non_transient_status_not_retried(monkeypatch, sleeps, status):
    r, fn = _call(monkeypatch, sleeps, [fake_response(status), fake_response(200)])
    assert r.status_code == status and fn.call_count == 1 and sleeps == []


def test_retry_after_honoured_and_capped(monkeypatch, sleeps):
    monkeypatch.setattr(config, "RETRY_AFTER_MAX_S", 30.0)
    _call(monkeypatch, sleeps, [with_headers(fake_response(503), **{"Retry-After": "7"}),
                                with_headers(fake_response(503), **{"Retry-After": "3600"}),
                                fake_response(200)])
    assert sleeps == [7.0, 30.0]


@pytest.mark.parametrize("value", ["soon", "Wed, 21 Oct 2099 07:28:00 GMT", "-5"])
def test_odd_retry_after_falls_back_to_backoff(monkeypatch, sleeps, value):
    monkeypatch.setattr(config, "RETRY_BACKOFF_S", 0.25)
    _call(monkeypatch, sleeps, [with_headers(fake_response(503), **{"Retry-After": value}),
                                fake_response(200)])
    assert sleeps == [0.25]


def test_default_timeouts_are_short_and_split(monkeypatch, sleeps):
    monkeypatch.setattr(config, "CONNECT_TIMEOUT_S", 5.0)
    monkeypatch.setattr(config, "READ_TIMEOUT_S", 15.0)
    _, fn = _call(monkeypatch, sleeps, [fake_response(200)])
    assert fn.call_args.kwargs["timeout"] == (5.0, 15.0)


def test_caller_timeout_kept(monkeypatch, sleeps):
    _, fn = _call(monkeypatch, sleeps, [fake_response(200)], timeout=1)
    assert fn.call_args.kwargs["timeout"] == 1


def test_post_retries_with_same_body(monkeypatch, sleeps):
    r, fn = _call(monkeypatch, sleeps, [requests.ConnectionError(), fake_response(200)],
                  method="post", json={"grant_type": "refresh_token"})
    assert [c.kwargs["json"] for c in fn.call_args_list] == [{"grant_type": "refresh_token"}] * 2


def test_non_transient_exception_not_retried(monkeypatch, sleeps):
    with pytest.raises(requests.exceptions.InvalidURL):
        _call(monkeypatch, sleeps, [requests.exceptions.InvalidURL("bad"), fake_response(200)])
    assert sleeps == []


def test_429_is_not_retried_even_with_retry_after(monkeypatch, sleeps):
    """Retrying a rate limit quickly makes it worse; the caller backs off instead."""
    r, fn = _call(monkeypatch, sleeps, [with_headers(fake_response(429), **{"Retry-After": "1"}),
                                        fake_response(200)])
    assert r.status_code == 429 and fn.call_count == 1 and sleeps == []


@pytest.mark.parametrize("header, expected", [(None, None), ("120", 120.0), ("0", None), ("-3", None),
                                              ("soon", None), ("99999", 99999.0)])
def test_retry_after_s_is_uncapped(header, expected):
    r = fake_response(429)
    r.headers = {} if header is None else {"Retry-After": header}
    assert net.retry_after_s(r) == expected
