"""Account profile parsing and fetch, email masking.

Checks: Profile `summarize` (full, minimal, empty, wrong types, not a dict), display name
before full name, `plan_display_name` rule and `organization_type` fallback, cleaning and
length caps, email check, `mask_email`, `fetch_raw` headers, 401 then refresh then retry,
429 `RateLimited`, errors that never include the body, invalid JSON.
"""
import time
from unittest import mock

import pytest

from claude_usage import config, net, oauth, profile, store, usage

from ..support.mocks import fake_response, token_body

FULL = {
    "account": {"uuid": "acc-1", "email": "alex@example.com", "display_name": "Alex",
                "full_name": "Alex Tran", "created_at": "2024-01-01T00:00:00Z"},
    "organization": {"uuid": "org-1", "name": "Example Co", "organization_type": "claude_max",
                     "plan_display_name": "Max 20x", "rate_limit_tier": "default_claude_max_20x",
                     "seat_tier": None, "billing_type": "stripe_subscription",
                     "has_extra_usage_enabled": True},
}
NONE = {"name": None, "email": None, "plan": None, "tier": None, "org": None}


def _org(**fields):
    return {"account": {"uuid": "a", "email": "a@b.c"}, "organization": {"uuid": "o", **fields}}


# --- summarize --------------------------------------------------------------------------------

def test_summarize_full():
    assert profile.summarize(FULL) == {"name": "Alex", "email": "alex@example.com", "plan": "Max 20x",
                                       "tier": "default_claude_max_20x", "org": "Example Co"}


def test_summarize_minimal_required_only():
    raw = {"account": {"uuid": "a", "email": "sam@example.org"}, "organization": {"uuid": "o"}}
    assert profile.summarize(raw) == {**NONE, "email": "sam@example.org"}


@pytest.mark.parametrize("raw", [{}, None, [], "text", 42, True, {"account": None, "organization": None},
                                 {"account": [], "organization": "x"}])
def test_summarize_empty_or_not_dict(raw):
    assert profile.summarize(raw) == NONE


def test_summarize_garbage_types():
    raw = {"account": {"email": 42, "display_name": {"x": 1}, "full_name": ["Alex"]},
           "organization": {"name": 7, "organization_type": ["claude_max"], "plan_display_name": 20,
                            "rate_limit_tier": True}}
    assert profile.summarize(raw) == NONE


def test_display_name_preferred_then_full_name():
    raw = {"account": {"display_name": "Al", "full_name": "Alex Tran"}}
    assert profile.summarize(raw)["name"] == "Al"
    raw = {"account": {"display_name": "  \t ", "full_name": "Alex Tran"}}
    assert profile.summarize(raw)["name"] == "Alex Tran"
    raw = {"account": {"display_name": None, "full_name": "Alex Tran"}}
    assert profile.summarize(raw)["name"] == "Alex Tran"
    assert profile.summarize({"account": {"display_name": "", "full_name": ""}})["name"] is None


@pytest.mark.parametrize("name", ["Max 20x", "Pro", "M", "Max+", "Team Plus.v2", "Max 5x-Pro",
                                  "Gói Tối đa", "最大", "A" * 40])
def test_plan_display_name_accepted(name):
    assert profile.summarize(_org(plan_display_name=name, organization_type="claude_pro"))["plan"] == name


@pytest.mark.parametrize("name", ["A" * 41, " Max", "Max ", "-Max", "+", "Max!", "Max\n", "Max\x1b[31m",
                                  "<b>Max</b>", "Max_20x", "", "Max/20x"])
def test_plan_display_name_rejected_falls_back(name):
    assert profile.summarize(_org(plan_display_name=name, organization_type="claude_pro"))["plan"] == "Pro"


@pytest.mark.parametrize("org_type, plan", [("claude_max", "Max"), ("claude_pro", "Pro"), ("claude_team", "Team"),
                                            ("claude_enterprise", "Enterprise"), ("claude_free", None),
                                            ("CLAUDE_MAX", None), ("", None), (None, None)])
def test_organization_type_mapping(org_type, plan):
    assert profile.summarize(_org(organization_type=org_type))["plan"] == plan


def test_control_chars_and_long_text_cleaned_and_capped():
    raw = {"account": {"display_name": "Al\x1b[31mex\r\n\x07 Tran" + "x" * 500, "email": "a@b.c"},
           "organization": {"name": "Ex\tample\x00Co " + "y" * 500, "rate_limit_tier": "t\n" * 100}}
    s = profile.summarize(raw)
    for key, limit in (("name", 60), ("org", 60), ("tier", 40)):
        assert len(s[key]) <= limit
        assert s[key].endswith("…")
        assert not any(ord(c) < 32 or 0x7f <= ord(c) <= 0x9f for c in s[key])
    assert s["name"].startswith("Al ex Tran")
    assert s["org"].startswith("Ex ample Co")


@pytest.mark.parametrize("email, out", [("alex@example.com", "alex@example.com"), ("a@x.io", "a@x.io"),
                                        (" alex@example.com\n", "alex@example.com"),
                                        ("alex", None), ("@example.com", None), ("alex@", None),
                                        ("a@b@c", None), ("", None), (None, None), (5, None)])
def test_email_validation(email, out):
    assert profile.summarize({"account": {"email": email}})["email"] == out


def test_email_length_cap():
    ok = "a" * 108 + "@example.com"  # 120 chars: kept
    assert profile.summarize({"account": {"email": ok}})["email"] == ok
    # Longer: cleaning cuts it to 120 with an ellipsis, which loses the "@", so it is dropped.
    assert profile.summarize({"account": {"email": "a" * 200 + "@example.com"}})["email"] is None


# --- mask_email -------------------------------------------------------------------------------

@pytest.mark.parametrize("email, out", [("alex@example.com", "a•••@example.com"), ("a@x.io", "a•••@x.io"),
                                        ("Zoë.N@sub.example.vn", "Z•••@sub.example.vn"),
                                        (None, None), ("", None), ("alex", None), ("@x.io", None),
                                        ("a@", None), ("a@b@c", None), (42, None)])
def test_mask_email(email, out):
    assert profile.mask_email(email) == out


# --- fetch_raw --------------------------------------------------------------------------------

@pytest.fixture
def logged_in(default_config, monkeypatch):
    monkeypatch.setattr(config, "PROFILE_URL", "https://profile.invalid/api/oauth/profile")
    store.save(store.TOKENS, {"access_token": "at-1", "refresh_token": "rt-1",
                              "expires_at": time.time() + 86400, "scope": "user:profile",
                              "relogin_at": time.time() + 86400})


def test_fetch_raw_headers(logged_in, monkeypatch):
    get = mock.Mock(return_value=fake_response(200, FULL))
    monkeypatch.setattr(net.requests, "get", get)
    assert profile.fetch_raw() == FULL
    (url,), kw = get.call_args
    assert url == config.PROFILE_URL
    assert kw["headers"] == {"Authorization": "Bearer at-1", "anthropic-beta": "oauth-2025-04-20"}
    assert "timeout" in kw


def test_fetch_raw_401_refreshes_once_and_retries(logged_in, monkeypatch):
    get = mock.Mock(side_effect=[fake_response(401, text="expired"), fake_response(200, FULL)])
    post = mock.Mock(return_value=fake_response(200, token_body(access="at-2", refresh="rt-2")))
    monkeypatch.setattr(net.requests, "get", get)
    monkeypatch.setattr(net.requests, "post", post)
    assert profile.fetch_raw() == FULL
    assert post.call_count == 1
    assert [c.kwargs["headers"]["Authorization"] for c in get.call_args_list] == ["Bearer at-1", "Bearer at-2"]
    assert store.load(store.TOKENS)["refresh_token"] == "rt-2"


def test_fetch_raw_second_401_raises(logged_in, monkeypatch):
    get = mock.Mock(return_value=fake_response(401, text="expired"))
    monkeypatch.setattr(net.requests, "get", get)
    monkeypatch.setattr(net.requests, "post", mock.Mock(return_value=fake_response(200, token_body(access="at-2"))))
    with pytest.raises(oauth.AuthError, match="HTTP 401"):
        profile.fetch_raw()
    assert get.call_count == 2


@pytest.mark.parametrize("headers, hold", [({}, 300.0), ({"Retry-After": "120"}, 120.0),
                                           ({"Retry-After": "99999"}, 3600.0)])
def test_fetch_raw_429_rate_limited(logged_in, monkeypatch, headers, hold):
    r = fake_response(429, {"error": {"type": "rate_limit_error"}})
    r.headers = headers
    get = mock.Mock(return_value=r)
    monkeypatch.setattr(net.requests, "get", get)
    with pytest.raises(usage.RateLimited) as e:
        profile.fetch_raw()
    assert e.value.hold_s == hold
    assert get.call_count == 1  # never retried


@pytest.mark.parametrize("status", [403, 404, 500])
def test_fetch_raw_error_never_includes_body(logged_in, monkeypatch, status):
    body = "alex@example.com secret-token-abc123 Alex Tran"
    get = mock.Mock(return_value=fake_response(status, text=body))
    monkeypatch.setattr(net.requests, "get", get)
    with pytest.raises(oauth.AuthError) as e:
        profile.fetch_raw()
    assert str(e.value) == f"profile request failed: HTTP {status}"
    for part in ("secret-token-abc123", "alex@example.com", "Alex Tran"):
        assert part not in str(e.value)
    assert get.call_count == (1 + config.HTTP_RETRIES if status == 500 else 1)


def test_fetch_raw_invalid_json(logged_in, monkeypatch):
    r = fake_response(200, text="<html>alex@example.com</html>")
    r.json.side_effect = ValueError("Expecting value: alex@example.com")
    monkeypatch.setattr(net.requests, "get", mock.Mock(return_value=r))
    with pytest.raises(oauth.AuthError) as e:
        profile.fetch_raw()
    assert str(e.value) == "profile response is not valid JSON"
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_fetch_raw_not_logged_in(default_config, monkeypatch):
    get = mock.Mock()
    monkeypatch.setattr(net.requests, "get", get)
    with pytest.raises(oauth.AuthError, match="not logged in"):
        profile.fetch_raw()
    get.assert_not_called()
