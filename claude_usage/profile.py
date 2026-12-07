"""Fetch and summarize the account profile from /api/oauth/profile.

Same user:profile scope and headers as usage. The response is passed through by the
server and mostly optional, so summarize() is lenient: anything missing or of the wrong
type becomes None instead of an error. Profile text is personal data, so error messages
never include the response body.
"""
from . import config, net, oauth, usage, views  # views is used at call time (it imports us too)

# Claude Code's organization_type -> subscription type mapping (others are "unknown").
ORG_TYPES = {"claude_max": "Max", "claude_pro": "Pro", "claude_team": "Team", "claude_enterprise": "Enterprise"}
PLAN_MAX = 40
NAME_MAX, EMAIL_MAX, TIER_MAX, ORG_MAX = 60, 120, 40, 60
MASK = "•" * 3  # "•••"


def fetch_raw() -> dict:
    tokens = oauth.get_valid_tokens()
    for attempt in range(2):
        r = net.get(config.PROFILE_URL, headers={
            "Authorization": f"Bearer {tokens['access_token']}",
            "anthropic-beta": "oauth-2025-04-20",
        })
        if r.status_code == 401 and attempt == 0:
            tokens = oauth.get_valid_tokens(force_refresh=True)
            continue
        if r.status_code == 429:
            raise usage.RateLimited(usage._hold_s(r))
        if not r.ok:  # no body: it may carry personal data
            raise oauth.AuthError(f"profile request failed: HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise oauth.AuthError("profile response is not valid JSON") from None
    raise oauth.AuthError("unauthorized after refresh; log in again")


def _text(value, limit: int) -> str | None:
    """A cleaned one-line string, or None for non-strings and blanks."""
    if not isinstance(value, str):
        return None
    return views.clean_message(value, limit) or None


def _plan_name_ok(name) -> bool:
    """Claude Code's rule: /^[\\p{L}\\p{N}](?:[\\p{L}\\p{N} .+-]{0,38}[\\p{L}\\p{N}+])?$/u.

    Python's re has no \\p{...}, so letters/digits are tested with str.isalnum().
    """
    if not isinstance(name, str) or not 1 <= len(name) <= PLAN_MAX:
        return False
    if not name[0].isalnum():
        return False
    if len(name) == 1:
        return True
    if not (name[-1].isalnum() or name[-1] == "+"):
        return False
    return all(c.isalnum() or c in " .+-" for c in name[1:-1])


def _is_email(value) -> bool:
    if not isinstance(value, str) or value.count("@") != 1:
        return False
    local, _, domain = value.partition("@")
    return bool(local) and bool(domain)


def summarize(raw) -> dict:
    """{"name", "email", "plan", "tier", "org"}, each a string or None. Never raises."""
    raw = raw if isinstance(raw, dict) else {}
    account = raw.get("account") if isinstance(raw.get("account"), dict) else {}
    org = raw.get("organization") if isinstance(raw.get("organization"), dict) else {}

    name = _text(account.get("display_name"), NAME_MAX) or _text(account.get("full_name"), NAME_MAX)
    email = _text(account.get("email"), EMAIL_MAX)
    plan = org.get("plan_display_name")
    if not _plan_name_ok(plan):
        org_type = org.get("organization_type")
        plan = ORG_TYPES.get(org_type) if isinstance(org_type, str) else None
    return {
        "name": name,
        "email": email if _is_email(email) else None,
        "plan": plan,
        "tier": _text(org.get("rate_limit_tier"), TIER_MAX),
        "org": _text(org.get("name"), ORG_MAX),
    }


def mask_email(email: str | None) -> str | None:
    """"alex@example.com" -> "a•••@example.com"; None or not an email -> None."""
    if not _is_email(email):
        return None
    local, _, domain = email.partition("@")
    return f"{local[0]}{MASK}@{domain}"
