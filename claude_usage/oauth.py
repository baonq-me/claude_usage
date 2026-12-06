"""PKCE OAuth flow: build login URL -> user pastes CODE#STATE -> exchange -> refresh."""
import base64
import hashlib
import re
import secrets
import time
import urllib.parse

from . import config, net, store


class AuthError(RuntimeError):
    pass


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


_B64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_DEFAULT_REDIRECT = "https://platform.claude.com/oauth/code/callback"
_DEFAULT_AUTH_URL = "https://claude.com/cai/oauth/authorize"


def _full_url(challenge: str, state: str) -> str:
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


def compact_url(challenge: str) -> str | None:
    """Short link as Claude Code builds it, or None when the params can't be compacted.

    The server assumes code=true, response_type=code, the manual redirect and S256,
    so only the client index + scope bitmask and the challenge are sent. State is
    not part of the short link.
    """
    if (config.FULL_SIGN_IN_LINK or config.AUTH_URL != _DEFAULT_AUTH_URL
            or config.REDIRECT_URI != _DEFAULT_REDIRECT
            or not re.fullmatch(r"[\w-]{43}", challenge)):
        return None
    n, extra = 0, []  # client index 0 = the Claude Code client
    for scope in config.SCOPES.split():
        if scope in config.COMPACT_SCOPES:
            n |= 2 << config.COMPACT_SCOPES.index(scope)
        else:
            extra.append(scope)
    head = ""
    while True:
        head = _B64URL[n % 64] + head
        n >>= 6
        if n == 0:
            break
    tail = "&" + urllib.parse.urlencode({"scope": " ".join(extra)}) if extra else ""
    return f"{config.CLAUDE_AI_ORIGIN}/oauth/authorize?{head}{challenge}{tail}"


def start_login() -> str:
    """Create PKCE verifier + state, persist them, return the URL the user must open."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = _b64url(secrets.token_bytes(32))
    short = compact_url(challenge)
    store.save(store.PENDING, {"verifier": verifier, "state": state,
                                     "short_link": short is not None, "created": time.time()})
    return short or _full_url(challenge, state)


def _to_tokens(t: dict, old: dict | None = None) -> dict:
    """Build the stored token record from a token response.

    relogin_at is when the refresh token expires, i.e. when the login flow must run
    again. Same rule as Claude Code: at sign-in use refresh_token_expires_in, else
    assume 30 days; on refresh keep the earlier of the old and new values, so it
    never moves later.
    """
    if "access_token" not in t:
        # Never echo the response: it may hold a refresh token.
        raise AuthError(f"no access_token in token response (fields: {', '.join(sorted(t)) or 'none'})")
    now = time.time()
    rt_in = t.get("refresh_token_expires_in")
    rt_at = now + rt_in if isinstance(rt_in, (int, float)) else None
    if old is None:  # sign-in
        relogin_at, estimated, logged_in_at = rt_at or now + config.DEFAULT_REFRESH_TTL_S, rt_at is None, now
    else:
        prev, logged_in_at = old.get("relogin_at"), old.get("logged_in_at")
        if prev is None:  # unknown (token saved before this field existed)
            relogin_at, estimated = None, False
        elif rt_at is not None and rt_at < prev:
            relogin_at, estimated = rt_at, False
        else:
            relogin_at, estimated = prev, old.get("relogin_estimated", False)
    return {
        "access_token": t["access_token"],
        "refresh_token": t.get("refresh_token") or (old or {}).get("refresh_token"),
        "expires_at": now + (t["expires_in"] if isinstance(t.get("expires_in"), (int, float)) else 3600),
        "scope": t.get("scope") or (old or {}).get("scope"),
        "logged_in_at": logged_in_at,
        "relogin_at": relogin_at,
        "relogin_estimated": estimated,
    }


def finish_login(pasted: str) -> dict:
    """Exchange the pasted CODE#STATE for tokens and save them."""
    pending = store.load(store.PENDING)
    if not pending:
        raise AuthError("no pending login; start a new login")
    code, _, state = pasted.strip().partition("#")
    if not code:
        raise AuthError("empty code")
    # The short link carries no state, so the page's state can't be checked against
    # ours; PKCE still binds the code to this login. Like Claude Code, always send our state.
    if state and not pending.get("short_link") and state != pending["state"]:
        raise AuthError("state mismatch: code is from a different login attempt")
    r = net.post(config.TOKEN_URL, json={
        "grant_type": "authorization_code",
        "code": code,
        "state": pending["state"],
        "client_id": config.CLIENT_ID,
        "redirect_uri": config.REDIRECT_URI,
        "code_verifier": pending["verifier"],
    }, headers={"anthropic-version": "2023-06-01"}, timeout=_token_timeout())
    if not r.ok:
        raise AuthError(f"token exchange failed: HTTP {r.status_code} {r.text}")
    tokens = _to_tokens(r.json())
    store.save(store.TOKENS, tokens)
    store.delete(store.PENDING)
    return tokens


def _token_timeout() -> tuple[float, float]:
    return config.CONNECT_TIMEOUT_S, max(config.READ_TIMEOUT_S, config.TOKEN_READ_TIMEOUT_S)


def refresh(tokens: dict) -> dict:
    if not tokens.get("refresh_token"):
        raise AuthError("no refresh_token; restart to log in again")
    # Same shape as Claude Code: JSON body that restates the granted scope.
    r = net.post(config.TOKEN_URL, json={
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": config.CLIENT_ID,
        "scope": tokens.get("scope") or config.SCOPES,
    }, timeout=_token_timeout())
    if not r.ok:
        raise AuthError(f"refresh failed: HTTP {r.status_code} {r.text}")
    new = _to_tokens(r.json(), old=tokens)
    store.save(store.TOKENS, new)  # refresh token may rotate: replace it right away
    return new


def get_valid_tokens(force_refresh: bool = False) -> dict:
    tokens = store.load(store.TOKENS)
    if not tokens:
        raise AuthError("not logged in")
    if force_refresh or time.time() > tokens["expires_at"] - config.REFRESH_MARGIN_S:
        tokens = refresh(tokens)
    return tokens
