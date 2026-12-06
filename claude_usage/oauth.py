"""PKCE OAuth flow: build login URL -> user pastes CODE#STATE -> exchange -> refresh."""
import base64
import hashlib
import secrets
import time
import urllib.parse

import requests

from . import config, store


class AuthError(RuntimeError):
    pass


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def start_login() -> str:
    """Create PKCE verifier + state, persist them, return the URL the user must open."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = secrets.token_hex(16)
    store.save(config.PENDING_FILE, {"verifier": verifier, "state": state, "created": time.time()})
    return config.AUTH_URL + "?" + urllib.parse.urlencode({
        "code": "true",  # callback page displays CODE#STATE for copy/paste
        "response_type": "code",
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "scope": config.SCOPES,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    })


def _to_tokens(t: dict, old_refresh: str | None = None) -> dict:
    if "access_token" not in t:
        raise AuthError(f"no access_token in response: {t}")
    return {
        "access_token": t["access_token"],
        "refresh_token": t.get("refresh_token") or old_refresh,
        "expires_at": time.time() + int(t.get("expires_in", 3600)),
        "scope": t.get("scope"),
    }


def finish_login(pasted: str) -> dict:
    """Exchange the pasted CODE#STATE for tokens and save them."""
    pending = store.load(config.PENDING_FILE)
    if not pending:
        raise AuthError("no pending login; run `login-url` first")
    code, _, state = pasted.strip().partition("#")
    if not code:
        raise AuthError("empty code")
    if state and state != pending["state"]:
        raise AuthError("state mismatch: code is from a different login attempt")
    r = requests.post(config.TOKEN_URL, json={
        "grant_type": "authorization_code",
        "code": code,
        "state": state or pending["state"],
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "code_verifier": pending["verifier"],
    }, headers={"anthropic-version": "2023-06-01"}, timeout=30)
    if not r.ok:
        raise AuthError(f"token exchange failed: HTTP {r.status_code} {r.text}")
    tokens = _to_tokens(r.json())
    store.save(config.TOKENS_FILE, tokens)
    store.delete(config.PENDING_FILE)
    return tokens


def refresh(tokens: dict) -> dict:
    if not tokens.get("refresh_token"):
        raise AuthError("no refresh_token; log in again")
    # Same shape as Claude Code: JSON body that restates the granted scope.
    r = requests.post(config.TOKEN_URL, json={
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": config.CLIENT_ID,
        "scope": tokens.get("scope") or config.SCOPES,
    }, timeout=30)
    if not r.ok:
        raise AuthError(f"refresh failed: HTTP {r.status_code} {r.text}")
    new = _to_tokens(r.json(), old_refresh=tokens["refresh_token"])
    store.save(config.TOKENS_FILE, new)  # refresh token may rotate: persist immediately
    return new


def get_valid_tokens(force_refresh: bool = False) -> dict:
    tokens = store.load(config.TOKENS_FILE)
    if not tokens:
        raise AuthError("not logged in; run `login`")
    if force_refresh or time.time() > tokens["expires_at"] - config.REFRESH_MARGIN_S:
        tokens = refresh(tokens)
    return tokens
