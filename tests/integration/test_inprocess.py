"""Sign-in, usage and refresh over real HTTP, in process.

Checks: Sign-in with PKCE enforced by the server, usage fetch, 401 then refresh with token
rotation, `relogin_at`, never asking for `user:inference`.
"""
import urllib.parse

import pytest

from claude_usage import __main__ as cli
from claude_usage import config, oauth, store, usage

from ..support.fake_server import FakeServer, s256


@pytest.fixture
def server(default_config, monkeypatch):
    srv = FakeServer().start()
    monkeypatch.setattr(config, "TOKEN_URL", srv.token_url)
    monkeypatch.setattr(config, "USAGE_URL", srv.usage_url)
    yield srv
    srv.stop()


def _challenge_from_link(link: str) -> str:
    query = urllib.parse.urlsplit(link).query
    assert query[0] == "E"
    return query[1:44]


def test_login_pkce_usage_and_refresh(server):
    outs = []

    def read(prompt=""):
        # The link has been printed; register its challenge so the server enforces PKCE.
        server.challenge = _challenge_from_link(outs[1].strip())
        return "good-code#page-state"

    server.fail_first_usage = True
    cli.login(read=read, out=outs.append)
    first = store.load(store.TOKENS)
    assert first["access_token"] == server.access_token

    raw = usage.fetch_raw()  # 401 first -> refresh (rotate) -> retry
    assert raw == server.usage
    rotated = store.load(store.TOKENS)
    assert rotated["refresh_token"] == server.refresh_token != first["refresh_token"]
    assert rotated["relogin_at"] < first["relogin_at"]  # 7d from refresh beats 30d from sign-in
    assert rotated["relogin_estimated"] is False

    paths = [(r["method"], r["path"]) for r in server.requests]
    assert paths == [("POST", "/v1/oauth/token"), ("GET", "/api/oauth/usage"),
                     ("POST", "/v1/oauth/token"), ("GET", "/api/oauth/usage")]
    exchange, _, refresh, retry = server.requests
    assert exchange["json"]["grant_type"] == "authorization_code"
    assert exchange["json"]["code"] == "good-code"
    assert s256(exchange["json"]["code_verifier"]) == server.challenge
    assert exchange["headers"]["anthropic-version"] == "2023-06-01"
    assert refresh["json"] == {"grant_type": "refresh_token", "refresh_token": first["refresh_token"],
                               "client_id": config.CLIENT_ID, "scope": "user:profile"}
    assert retry["headers"]["Authorization"] == f"Bearer {rotated['access_token']}"
    assert retry["headers"]["anthropic-beta"] == "oauth-2025-04-20"


def test_pkce_mismatch_rejected(server):
    oauth.start_login()
    server.challenge = "x" * 43
    with pytest.raises(oauth.AuthError, match="HTTP 400"):
        oauth.finish_login("code")


def test_scope_never_includes_inference(server):
    cli.login(read=lambda _="": "c", out=lambda *_: None)
    oauth.get_valid_tokens(force_refresh=True)
    for r in server.requests:
        assert "user:inference" not in r.get("json", {}).get("scope", "")
