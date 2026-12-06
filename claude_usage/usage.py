"""Fetch and summarize usage from /api/oauth/usage."""
from . import config, net, oauth


def fetch_raw() -> dict:
    tokens = oauth.get_valid_tokens()
    for attempt in range(2):
        r = net.get(config.USAGE_URL, headers={
            "Authorization": f"Bearer {tokens['access_token']}",
            "anthropic-beta": "oauth-2025-04-20",
        })
        if r.status_code == 401 and attempt == 0:
            tokens = oauth.get_valid_tokens(force_refresh=True)
            continue
        if not r.ok:
            raise oauth.AuthError(f"usage request failed: HTTP {r.status_code} {r.text}")
        try:
            return r.json()
        except ValueError as e:  # e.g. a body cut short that still parsed as complete HTTP
            raise oauth.AuthError(f"usage response is not valid JSON ({e})") from None
    raise oauth.AuthError("unauthorized after refresh; log in again")


def summarize(raw: dict) -> dict:
    """Return {window: {used, left, resets_at}}; utilization is a 0-100 percentage."""
    out = {}
    for key in ("five_hour", "seven_day"):
        w = raw.get(key) or {}
        used = float(w.get("utilization") or 0)
        out[key] = {"used": used, "left": max(0.0, 100.0 - used), "resets_at": w.get("resets_at")}
    return out
