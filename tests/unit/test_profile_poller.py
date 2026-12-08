"""When the profile is read: after the first update, then every 24 h.

Checks: When the profile is read: after the first usage update, then every 24 h; gentle
retry (15 min, doubling, at most 24 h); 429 hold; error cleaning; Poller ok/failed counts
and extra usage; State fields.
"""
import pytest

from claude_usage import config, console

PROFILE = {"name": "Alex Tran", "email": "alex@example.com", "plan": "Max 20x", "tier": None, "org": "Example Co"}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def scripted(*results):
    it = iter(results)
    return lambda: next(it)


def test_not_due_until_armed():
    p = console.ProfilePoller(fetch=scripted((PROFILE, None)), clock=Clock())
    assert not p.due()
    p.arm()
    assert p.due()


def test_arm_is_idempotent():
    clock = Clock()
    p = console.ProfilePoller(fetch=scripted((PROFILE, None)), clock=clock)
    p.arm()
    p.poll()
    clock.t += 10
    p.arm()  # later usage updates don't bring the next read forward
    assert p.next_at == 1000.0 + config.PROFILE_REFRESH_S


def test_refreshes_every_24h_like_claude_code():
    assert config.PROFILE_REFRESH_S == 86400
    clock = Clock()
    p = console.ProfilePoller(fetch=scripted((PROFILE, None), (dict(PROFILE, plan="Pro"), None)), clock=clock)
    p.arm()
    p.poll()
    assert p.summary["plan"] == "Max 20x" and p.error is None
    clock.t += 86399
    assert not p.due()
    clock.t += 1
    p.poll()
    assert p.summary["plan"] == "Pro"


def test_failure_keeps_last_profile_and_retries_gently():
    clock = Clock()
    p = console.ProfilePoller(fetch=scripted((PROFILE, None), (None, "HTTP 503"), (None, "HTTP 503"), (None, "x")),
                              clock=clock)
    p.arm()
    p.poll()
    waits = []
    for _ in range(3):
        clock.t = p.next_at
        p.poll()
        waits.append(p.next_at - clock.t)
    assert waits == [900, 1800, 3600]
    assert p.summary == PROFILE and p.error == "x" and p.failures == 3


def test_retry_never_longer_than_a_day():
    clock = Clock()
    p = console.ProfilePoller(fetch=lambda: (None, "down"), clock=clock)
    p.arm()
    for _ in range(12):
        clock.t = p.next_at
        p.poll()
    assert p.next_at - clock.t == 86400


def test_rate_limit_hold_respected():
    clock = Clock()
    p = console.ProfilePoller(fetch=scripted((None, "rate limited", 7200.0)), clock=clock)
    p.arm()
    p.poll()
    assert p.next_at - clock.t == 7200


def test_error_text_cleaned():
    p = console.ProfilePoller(fetch=scripted((None, "HTTP 502\n<html>\tbad")), clock=Clock())
    p.arm()
    p.poll()
    assert p.error == "HTTP 502 <html> bad"


def test_poller_counts_and_extra():
    p = console.Poller(300, fetch=scripted(({"a": 1}, None, None, {"enabled": True}), (None, "x"), ({"a": 2}, None)),
                       clock=Clock())
    for _ in range(3):
        p.poll()
        p.next_at = 0
    assert (p.ok_count, p.fail_count) == (2, 1)
    assert p.extra is None  # the last success carried no extra_usage


def test_state_carries_account_and_session_fields():
    p = console.Poller(300, fetch=scripted(({"a": 1}, None, None, {"enabled": False}),), clock=Clock())
    p.poll()
    prof = console.ProfilePoller(fetch=scripted((PROFILE, None)), clock=Clock())
    prof.arm()
    prof.poll()
    s = console._state(p, False, None, prof, started_at=5.0, show_email=True)
    assert s.profile == PROFILE and s.extra == {"enabled": False} and s.ok_count == 1
    assert s.started_at == 5.0 and s.show_email is True
