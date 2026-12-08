"""Profile and extra usage over real HTTP to the fake server.

Checks: Sign-in, then `profile.fetch_raw` + `summarize` (Alex Tran, Max 20x, Example Co),
401 then refresh with rotation, 503 retried, 429 `RateLimited` without retry, errors without
the body, `extra_usage` from the usage body ($12.40 of $50.00).
"""
import pytest

from claude_usage import config, oauth, profile, store, usage

from ..support.fake_server import FakeServer


@pytest.fixture
def server(default_config, monkeypatch):
    srv = FakeServer().start()
    monkeypatch.setattr(config, "TOKEN_URL", srv.token_url)
    monkeypatch.setattr(config, "USAGE_URL", srv.usage_url)
    monkeypatch.setattr(config, "PROFILE_URL", srv.profile_url)
    oauth.start_login()
    oauth.finish_login("code#x")
    yield srv
    srv.stop()


def _profile_gets(server):
    return [r for r in server.requests if r["path"] == "/api/oauth/profile"]


def test_fetch_and_summarize(server):
    raw = profile.fetch_raw()
    assert raw == server.profile
    assert profile.summarize(raw) == {"name": "Alex Tran", "email": "alex@example.com", "plan": "Max 20x",
                                      "tier": "default_claude_max_20x", "org": "Example Co"}
    (req,) = _profile_gets(server)
    assert req["headers"]["Authorization"] == f"Bearer {server.access_token}"
    assert req["headers"]["anthropic-beta"] == "oauth-2025-04-20"


def test_401_refreshes_with_rotation(server):
    first = store.load(store.TOKENS)
    server.profile_faults = [(401, {})]
    assert profile.summarize(profile.fetch_raw())["name"] == "Alex Tran"
    rotated = store.load(store.TOKENS)
    assert rotated["refresh_token"] == server.refresh_token != first["refresh_token"]
    paths = [(r["method"], r["path"]) for r in server.requests]
    assert paths[1:] == [("GET", "/api/oauth/profile"), ("POST", "/v1/oauth/token"), ("GET", "/api/oauth/profile")]


def test_stale_token_is_rejected_then_refreshed(server):
    # The server rotates behind our back: the stored access token no longer works.
    server.access_token = "at-revoked"
    assert profile.fetch_raw() == server.profile
    assert store.load(store.TOKENS)["access_token"] == server.access_token


def test_503_is_retried(server):
    server.profile_faults = [(503, {}), (503, {})]
    assert profile.fetch_raw() == server.profile
    assert len(_profile_gets(server)) == 3


def test_429_raises_rate_limited(server):
    server.profile_faults = [(429, {"Retry-After": "120"})]
    with pytest.raises(usage.RateLimited) as e:
        profile.fetch_raw()
    assert e.value.hold_s == 120.0
    assert len(_profile_gets(server)) == 1


def test_server_error_message_has_no_body(server):
    server.profile_faults = [(403, {})]
    with pytest.raises(oauth.AuthError) as e:
        profile.fetch_raw()
    assert str(e.value) == "profile request failed: HTTP 403"


def test_extra_usage_from_server(server):
    raw = usage.fetch_raw()
    assert usage.extra_usage(raw) == {"enabled": True, "used": 12.4, "limit": 50.0, "pct": 24.8, "currency": "USD"}
    e = usage.extra_usage(raw)
    assert f"${e['used']:.2f} of ${e['limit']:.2f}" == "$12.40 of $50.00"
