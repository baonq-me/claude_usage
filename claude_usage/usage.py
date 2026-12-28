"""Fetch and summarize usage from /api/oauth/usage."""
import datetime as dt
import math
import re

from . import config, net, oauth

PLAN_WINDOWS = {"five_hour": "5-hour", "seven_day": "7-day"}


class RateLimited(oauth.AuthError):
    """HTTP 429: the caller must not ask again for hold_s seconds."""

    def __init__(self, hold_s: float):
        self.hold_s = hold_s
        super().__init__(f"rate limited (HTTP 429); not asking again for {int(hold_s)} s")


def _hold_s(r) -> float:
    return min(net.retry_after_s(r) or config.RATE_LIMIT_HOLD_S, config.RATE_LIMIT_HOLD_MAX_S)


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
        if r.status_code == 429:
            raise RateLimited(_hold_s(r))
        if not r.ok:
            raise oauth.AuthError(f"usage request failed: HTTP {r.status_code} {r.text}")
        try:
            return r.json()
        except ValueError as e:  # e.g. a body cut short that still parsed as complete HTTP
            raise oauth.AuthError(f"usage response is not valid JSON ({e})") from None
    raise oauth.AuthError("unauthorized after refresh; log in again")


def _iso(value) -> str | None:
    """resets_at as ISO text, or None when missing or unusable. Never raises.

    The server sends an ISO string or Unix time. Unix time may come as a number or as
    digits in a string, in seconds or milliseconds (anything above 10^11 is taken as ms).
    """
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        if not value.lstrip("-").replace(".", "", 1).isdigit():
            return value if _plausible(value) else "invalid"  # the views show "?" for text that won't parse
        value = float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value > 1e11:
            value /= 1000.0
        try:
            return dt.datetime.fromtimestamp(value, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _plausible(text: str) -> bool:
    """False for a date no screen could show (year 1 or 9999). Text that isn't a date passes."""
    try:
        return 2000 <= dt.datetime.fromisoformat(text.replace("Z", "+00:00")).year < 2200
    except ValueError:
        return True


def _number(value) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not abs(value) < 1e15:  # NaN fails too
        return None
    return float(value)


def _wanted(name: str, allow: list[str]) -> bool:
    if "*" in allow:
        return True
    return any(re.match(rf"{re.escape(a)}\b", name, re.IGNORECASE) for a in allow)


def _entry(used: float, resets_at, label: str, weekly_model: bool = False) -> dict:
    e = {"used": used, "left": max(0.0, 100.0 - used), "resets_at": resets_at, "label": label}
    if weekly_model:
        e["weekly"] = True
    return e


def model_limits(raw: dict, allow: list[str] | None = None) -> dict:
    """Per-model weekly windows from limits[] (kind "weekly_scoped"), filtered by name.

    Lenient on purpose: the field is undocumented, so rows that don't look right are
    skipped instead of failing the whole update. Keys look like "fable_7d".
    """
    allow = config.MODEL_LIMITS if allow is None else allow
    out = {}
    rows = raw.get("limits") if isinstance(raw, dict) else None
    if not allow or not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != "weekly_scoped":
            continue
        model = (row.get("scope") or {}).get("model") if isinstance(row.get("scope"), dict) else None
        name = model.get("display_name") if isinstance(model, dict) else None
        if not isinstance(name, str) or not name.strip() or not _wanted(name.strip(), allow):
            continue
        used = _number(row.get("percent_precise"))
        used = _number(row.get("percent")) if used is None else used
        if used is None:
            continue
        key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") + "_7d"
        out.setdefault(key, _entry(used, _iso(row.get("resets_at")), name.strip(), weekly_model=True))
    return out


def summarize(raw: dict) -> dict:
    """Return {key: {used, left, resets_at, label[, weekly]}}; percentages are 0-100.

    Always has seven_day. five_hour is left out when the server sends no such window (some
    plans, e.g. verified Ultra accounts, have no 5-hour limit). Per-model weekly windows
    (e.g. fable_7d) follow when the server reports them and they pass CLAUDE_MODEL_LIMITS.
    """
    out = {}
    for key, label in PLAN_WINDOWS.items():
        w = raw.get(key) or {}
        if key == "five_hour" and w.get("utilization") is None and w.get("resets_at") is None:
            continue  # no 5-hour limit; a window that just hasn't started has a utilization of 0
        used = float(w.get("utilization") or 0)
        if not math.isfinite(used):
            raise ValueError(f"unusable {key} utilization in the usage response")
        out[key] = _entry(used, _iso(w.get("resets_at")), label)
    out.update(model_limits(raw))
    return out


# ISO 4217 minor-unit exponents that differ from the usual 2 (HUF is listed as 2 on purpose:
# ISO says 2, even though cash has no fillér). Amounts arrive in minor units (cents for USD).
CURRENCY_DECIMALS: dict[str, int] = {
    "JPY": 0, "KRW": 0, "VND": 0, "CLP": 0, "ISK": 0, "UGX": 0, "PYG": 0, "XAF": 0, "XOF": 0,
    "HUF": 2,
    "BHD": 3, "KWD": 3, "JOD": 3, "OMR": 3, "TND": 3, "IQD": 3, "LYD": 3,
}


def _amount(value) -> float | None:
    """A non-negative number (bools are not numbers), else None."""
    n = _number(value)
    return n if n is not None and n >= 0 else None


def _currency(value) -> str:
    code = value.strip().upper() if isinstance(value, str) else ""
    return code if len(code) == 3 and code.isascii() and code.isalpha() else "USD"


def extra_usage(raw) -> dict | None:
    """Pay-as-you-go credits beyond the plan: {enabled, used, limit, pct, currency}, or None.

    used and limit are in major units (dollars, not cents); pct is 0-100. Lenient like
    model_limits(): unknown or bad values become None.
    """
    e = raw.get("extra_usage") if isinstance(raw, dict) else None
    if not isinstance(e, dict):
        return None
    currency = _currency(e.get("currency"))
    scale = 10 ** CURRENCY_DECIMALS.get(currency, 2)
    used, limit = _amount(e.get("used_credits")), _amount(e.get("monthly_limit"))
    used = used / scale if used is not None else None
    limit = limit / scale if limit is not None else None
    pct = _amount(e.get("utilization"))
    if pct is None and used is not None and limit:
        pct = used / limit * 100
    return {"enabled": e.get("is_enabled") is True, "used": used, "limit": limit, "pct": pct,
            "currency": currency}
