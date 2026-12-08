"""Short sign-in link, code exchange, refresh and re-login rules.

Checks: Short link (scope bitmask, extra scopes, fallbacks), `start_login`, `finish_login`
(state rules, errors), `_to_tokens` re-login rules, refresh, `get_valid_tokens`, errors that
never echo secrets, `user:inference` refused.
"""
import base64
from pathlib import Path
import hashlib
import re
import time
import urllib.parse
from unittest import mock

import pytest

from claude_usage import config, oauth, store, net

from ..support.mocks import fake_response, token_body

B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
CHALLENGE = "a" * 20 + "-_" + "B" * 21  # 43 chars of [\w-]


def decode_head(query: str, challenge: str) -> int:
    head = query.split(challenge, 1)[0]
    n = 0
    for ch in head:
        n = n * 64 + B64.index(ch)
    return n


def s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


# ---------- compact_url ----------

def test_compact_url_profile_scope(default_config):
    url = oauth.compact_url(CHALLENGE)
    parts = urllib.parse.urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == "https://claude.ai"
    assert parts.path == "/oauth/authorize"
    assert parts.query == "E" + CHALLENGE  # user:profile is index 1 -> bit 2 -> 4 -> "E"


def test_compact_url_multiple_scopes_bitmask(default_config, monkeypatch):
    scopes = ["org:create_api_key", "user:profile", "user:mcp_servers", "org:desktop_config"]
    monkeypatch.setattr(config, "SCOPES", " ".join(scopes))
    query = urllib.parse.urlsplit(oauth.compact_url(CHALLENGE)).query
    assert query.endswith(CHALLENGE)
    n = decode_head(query, CHALLENGE)
    expected = 0
    for s in scopes:
        expected |= 1 << (config.COMPACT_SCOPES.index(s) + 1)
    assert n == expected
    decoded = {config.COMPACT_SCOPES[i - 1] for i in range(1, 64) if n >> i & 1}
    assert decoded == set(scopes)
    assert n & 1 == 0  # bit 0 = client index 0


def test_compact_url_unknown_scope_appended(default_config, monkeypatch):
    monkeypatch.setattr(config, "SCOPES", "user:profile custom:thing other:x")
    url = oauth.compact_url(CHALLENGE)
    query = urllib.parse.urlsplit(url).query
    assert query.startswith("E" + CHALLENGE + "&scope=")
    extra = urllib.parse.parse_qs(query.split("&", 1)[1])
    assert extra == {"scope": ["custom:thing other:x"]}


@pytest.mark.parametrize("attr,value", [
    ("FULL_SIGN_IN_LINK", True),
    ("AUTH_URL", "https://example.test/oauth/authorize"),
    ("REDIRECT_URI", "https://example.test/callback"),
])
def test_compact_url_none_when_overridden(default_config, monkeypatch, attr, value):
    monkeypatch.setattr(config, attr, value)
    assert oauth.compact_url(CHALLENGE) is None


@pytest.mark.parametrize("challenge", ["a" * 42, "a" * 44, "a" * 42 + "=", "a" * 42 + "+", ""])
def test_compact_url_none_for_bad_challenge(default_config, challenge):
    assert oauth.compact_url(challenge) is None


# ---------- start_login ----------

def test_start_login_short_link_by_default(default_config):
    url = oauth.start_login()
    pending = store.load(store.PENDING)
    assert url.startswith("https://claude.ai/oauth/authorize?E")
    assert pending["short_link"] is True
    assert set(pending) >= {"verifier", "state", "short_link", "created"}
    challenge = urllib.parse.urlsplit(url).query[1:]
    assert challenge == s256(pending["verifier"])
    assert "=" not in challenge and len(challenge) == 43
    assert pending["state"] not in url  # short link carries no state


def test_start_login_long_link_when_forced(default_config, monkeypatch):
    monkeypatch.setattr(config, "FULL_SIGN_IN_LINK", True)
    url = oauth.start_login()
    pending = store.load(store.PENDING)
    assert pending["short_link"] is False
    parts = urllib.parse.urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == config.AUTH_URL
    q = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
    assert q == {
        "code": "true",
        "response_type": "code",
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "scope": "user:profile",
        "code_challenge": s256(pending["verifier"]),
        "code_challenge_method": "S256",
        "state": pending["state"],
    }


def test_start_login_fresh_secrets_each_time(default_config):
    oauth.start_login()
    first = store.load(store.PENDING)
    oauth.start_login()
    second = store.load(store.PENDING)
    assert first["verifier"] != second["verifier"]
    assert first["state"] != second["state"]


# ---------- finish_login ----------

@pytest.fixture
def post(monkeypatch):
    m = mock.Mock(return_value=fake_response(200, token_body()))
    monkeypatch.setattr(net.requests, "post", m)
    return m


def test_finish_login_sends_saved_state(default_config, post):
    oauth.start_login()
    pending = store.load(store.PENDING)
    tokens = oauth.finish_login("  the-code#some-other-state \n")
    (url,), kw = post.call_args
    assert url == config.TOKEN_URL
    assert kw["json"] == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "state": pending["state"],
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "code_verifier": pending["verifier"],
    }
    assert tokens["access_token"] == "at-1"
    assert store.load(store.TOKENS) == tokens
    assert store.load(store.PENDING) is None


def test_finish_login_long_link_rejects_state_mismatch(default_config, monkeypatch, post):
    monkeypatch.setattr(config, "FULL_SIGN_IN_LINK", True)
    oauth.start_login()
    with pytest.raises(oauth.AuthError, match="state mismatch"):
        oauth.finish_login("code#wrong-state")
    post.assert_not_called()
    assert store.load(store.PENDING) is not None


def test_finish_login_long_link_accepts_matching_state(default_config, monkeypatch, post):
    monkeypatch.setattr(config, "FULL_SIGN_IN_LINK", True)
    oauth.start_login()
    state = store.load(store.PENDING)["state"]
    oauth.finish_login(f"code#{state}")
    assert post.call_args.kwargs["json"]["state"] == state


@pytest.mark.parametrize("pasted", ["", "   ", "#state", "\n"])
def test_finish_login_rejects_empty_code(default_config, post, pasted):
    oauth.start_login()
    with pytest.raises(oauth.AuthError, match="empty code"):
        oauth.finish_login(pasted)
    post.assert_not_called()


def test_finish_login_without_pending(default_config, post):
    with pytest.raises(oauth.AuthError, match="no pending login"):
        oauth.finish_login("code#state")
    post.assert_not_called()


def test_finish_login_http_error(default_config, monkeypatch):
    monkeypatch.setattr(net.requests, "post",
                        mock.Mock(return_value=fake_response(400, text="invalid_grant")))
    oauth.start_login()
    with pytest.raises(oauth.AuthError, match="HTTP 400 invalid_grant"):
        oauth.finish_login("code#x")
    assert store.load(store.TOKENS) is None
    assert store.load(store.PENDING) is not None  # can retry with another code


def test_finish_login_no_access_token(default_config, monkeypatch):
    monkeypatch.setattr(net.requests, "post", mock.Mock(return_value=fake_response(200, {"error": "x"})))
    oauth.start_login()
    with pytest.raises(oauth.AuthError, match="no access_token"):
        oauth.finish_login("code")


# ---------- _to_tokens ----------

@pytest.fixture
def frozen(monkeypatch):
    now = 1_800_000_000.0
    monkeypatch.setattr(oauth.time, "time", lambda: now)
    return now


def test_to_tokens_signin_with_rt_expiry(frozen):
    t = oauth._to_tokens(token_body(refresh_token_expires_in=86400, expires_in=100))
    assert t["relogin_at"] == frozen + 86400
    assert t["relogin_estimated"] is False
    assert t["logged_in_at"] == frozen
    assert t["expires_at"] == frozen + 100


def test_to_tokens_signin_without_rt_expiry(frozen):
    t = oauth._to_tokens(token_body())
    assert t["relogin_at"] == frozen + 30 * 86400
    assert t["relogin_estimated"] is True


def test_to_tokens_expires_in_default(frozen):
    body = token_body()
    del body["expires_in"]
    assert oauth._to_tokens(body)["expires_at"] == frozen + 3600


def test_to_tokens_refresh_never_moves_later(frozen):
    old = {"refresh_token": "rt-old", "scope": "user:profile", "logged_in_at": 1.0,
           "relogin_at": frozen + 1000, "relogin_estimated": True}
    t = oauth._to_tokens(token_body(refresh_token_expires_in=10_000), old=old)
    assert t["relogin_at"] == frozen + 1000
    assert t["relogin_estimated"] is True
    assert t["logged_in_at"] == 1.0


def test_to_tokens_refresh_earlier_value_replaces(frozen):
    old = {"refresh_token": "rt-old", "relogin_at": frozen + 1000, "relogin_estimated": True,
           "logged_in_at": 1.0}
    t = oauth._to_tokens(token_body(refresh_token_expires_in=500), old=old)
    assert t["relogin_at"] == frozen + 500
    assert t["relogin_estimated"] is False


def test_to_tokens_refresh_without_rt_expiry_keeps_old(frozen):
    old = {"refresh_token": "rt-old", "relogin_at": frozen + 1000, "relogin_estimated": False}
    t = oauth._to_tokens(token_body(), old=old)
    assert t["relogin_at"] == frozen + 1000
    assert t["relogin_estimated"] is False


def test_to_tokens_old_record_without_relogin_at(frozen):
    old = {"refresh_token": "rt-old", "scope": "user:profile"}
    t = oauth._to_tokens(token_body(refresh_token_expires_in=500), old=old)
    assert t["relogin_at"] is None
    assert t["relogin_estimated"] is False


def test_to_tokens_keeps_refresh_token_and_scope_when_omitted(frozen):
    old = {"refresh_token": "rt-old", "scope": "user:profile", "relogin_at": frozen + 10}
    t = oauth._to_tokens({"access_token": "at-2", "expires_in": 60}, old=old)
    assert t["refresh_token"] == "rt-old"
    assert t["scope"] == "user:profile"
    assert t["access_token"] == "at-2"


# ---------- refresh / get_valid_tokens ----------

def _stored(expires_at, refresh_token="rt-1"):
    rec = {"access_token": "at-1", "refresh_token": refresh_token, "expires_at": expires_at,
           "scope": "user:profile", "logged_in_at": time.time(),
           "relogin_at": time.time() + 86400, "relogin_estimated": False}
    store.save(store.TOKENS, rec)
    return rec


def test_refresh_posts_json_and_saves_rotated(default_config, monkeypatch):
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2", refresh="rt-2")))
    monkeypatch.setattr(net.requests, "post", post)
    old = _stored(time.time() + 10)
    new = oauth.refresh(old)
    (url,), kw = post.call_args
    assert url == config.TOKEN_URL
    assert kw["json"] == {"grant_type": "refresh_token", "refresh_token": "rt-1",
                          "client_id": config.CLIENT_ID, "scope": "user:profile"}
    assert new["refresh_token"] == "rt-2"
    assert store.load(store.TOKENS)["refresh_token"] == "rt-2"
    assert store.load(store.TOKENS)["access_token"] == "at-2"


def test_refresh_scope_falls_back_to_config(default_config, monkeypatch):
    post = mock.Mock(return_value=fake_response(200, token_body()))
    monkeypatch.setattr(net.requests, "post", post)
    oauth.refresh({"refresh_token": "rt", "scope": None})
    assert post.call_args.kwargs["json"]["scope"] == config.SCOPES


def test_refresh_without_refresh_token(default_config):
    with pytest.raises(oauth.AuthError, match="no refresh_token"):
        oauth.refresh({"access_token": "x"})


def test_refresh_http_error(default_config, monkeypatch):
    monkeypatch.setattr(net.requests, "post", mock.Mock(return_value=fake_response(401, text="nope")))
    old = _stored(time.time() - 10)
    with pytest.raises(oauth.AuthError, match="refresh failed: HTTP 401"):
        oauth.refresh(old)
    assert store.load(store.TOKENS) == old  # failed refresh leaves the record alone


def test_get_valid_tokens_not_logged_in():
    with pytest.raises(oauth.AuthError, match="not logged in"):
        oauth.get_valid_tokens()


def test_get_valid_tokens_no_refresh_when_fresh(default_config, monkeypatch):
    post = mock.Mock()
    monkeypatch.setattr(net.requests, "post", post)
    rec = _stored(time.time() + config.REFRESH_MARGIN_S + 60)
    assert oauth.get_valid_tokens() == rec
    post.assert_not_called()


@pytest.mark.parametrize("expires_in_s", [config.REFRESH_MARGIN_S - 60, 0, -100])
def test_get_valid_tokens_refreshes_near_expiry(default_config, monkeypatch, expires_in_s):
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2", refresh="rt-2")))
    monkeypatch.setattr(net.requests, "post", post)
    _stored(time.time() + expires_in_s)
    assert oauth.get_valid_tokens()["access_token"] == "at-2"
    post.assert_called_once()


def test_get_valid_tokens_forced(default_config, monkeypatch):
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2")))
    monkeypatch.setattr(net.requests, "post", post)
    _stored(time.time() + 86400)
    assert oauth.get_valid_tokens(force_refresh=True)["access_token"] == "at-2"
    post.assert_called_once()


def test_missing_access_token_error_hides_secrets():
    with pytest.raises(oauth.AuthError) as e:
        oauth._to_tokens({"refresh_token": "SECRET-RT", "expires_in": 3600})
    assert "SECRET-RT" not in str(e.value)
    assert "refresh_token" in str(e.value)  # field names only


@pytest.mark.parametrize("value", [None, "3600", []])
def test_to_tokens_bad_expires_in_defaults_to_an_hour(value):
    t = oauth._to_tokens({"access_token": "a", "expires_in": value})
    assert 3590 < t["expires_at"] - time.time() <= 3600


def test_inference_scope_is_refused(tmp_path):
    import os, subprocess, sys
    env = {**os.environ, "CLAUDE_SCOPES": "user:profile user:inference"}
    p = subprocess.run([sys.executable, "-c", "import claude_usage.config"], env=env,
                       cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True)
    assert p.returncode != 0 and "user:inference" in p.stderr
