"""Usage update schedule: backoff, recovery, rate-limit hold.

Checks: Console schedule with a fake clock: backoff 15/30/60 s… up to the interval, last
numbers kept, recovery, an hour-long outage, rate-limit hold (even `r` waits), manual
updates at most once in 3 seconds, background
worker never raises.
"""
import pytest

from claude_usage import config, console

DATA = {"five_hour": {"used": 10.0, "left": 90.0, "resets_at": None},
        "seven_day": {"used": 20.0, "left": 80.0, "resets_at": None}}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def scripted(*results):
    """A fetch that returns the given (data, error) pairs in order."""
    it = iter(results)
    return lambda: next(it)


OK = (DATA, None)
FAIL = (None, "connection refused")


@pytest.mark.parametrize("failures, expected", [(0, 300), (1, 15), (2, 30), (3, 60), (4, 120), (5, 240), (6, 300), (20, 300)])
def test_retry_delay(monkeypatch, failures, expected):
    monkeypatch.setattr(config, "CONSOLE_RETRY_MIN_S", 15.0)
    assert console.retry_delay(failures, 300) == expected


def test_retry_delay_never_exceeds_short_interval():
    assert console.retry_delay(1, 10, base=15) == 10


def test_first_poll_is_due_immediately():
    p = console.Poller(300, fetch=scripted(OK), clock=Clock())
    assert p.due()


def test_success_schedules_full_interval():
    clock = Clock()
    p = console.Poller(300, fetch=scripted(OK), clock=clock)
    p.poll()
    assert p.summary == DATA and p.error is None and p.failures == 0
    assert p.last_ok == 1000.0 and p.next_at == 1300.0 and not p.due()


def test_failure_keeps_last_data_and_retries_sooner(monkeypatch):
    monkeypatch.setattr(config, "CONSOLE_RETRY_MIN_S", 15.0)
    clock = Clock()
    p = console.Poller(300, fetch=scripted(OK, FAIL, FAIL, FAIL), clock=clock)
    p.poll()
    waits = []
    for _ in range(3):
        clock.t = p.next_at
        p.poll()
        waits.append(p.next_at - clock.t)
    assert waits == [15, 30, 60]
    assert p.summary == DATA and p.last_ok == 1000.0  # old numbers stay on screen
    assert p.error == "connection refused" and p.failures == 3


def test_recovery_clears_error_and_resets_backoff(monkeypatch):
    monkeypatch.setattr(config, "CONSOLE_RETRY_MIN_S", 15.0)
    clock = Clock()
    p = console.Poller(300, fetch=scripted(FAIL, FAIL, OK, FAIL), clock=clock)
    for _ in range(3):
        clock.t = p.next_at
        p.poll()
    assert p.error is None and p.failures == 0 and p.next_at - clock.t == 300
    clock.t = p.next_at
    p.poll()
    assert p.next_at - clock.t == 15  # backoff starts over


def test_failure_before_any_data():
    p = console.Poller(300, fetch=scripted(FAIL), clock=Clock())
    p.poll()
    assert p.summary is None and p.last_ok is None and p.failures == 1


def test_error_without_message_still_shown():
    p = console.Poller(300, fetch=scripted((None, None)), clock=Clock())
    p.poll()
    assert p.error == "update failed"


def test_update_now():
    clock = Clock()
    p = console.Poller(300, fetch=scripted(OK), clock=clock)
    p.poll()
    assert not p.due()
    p.update_now()
    assert p.due()


def test_long_outage_then_reconnect(monkeypatch):
    """An hour offline: retries back off to the interval, then one success restores everything."""
    monkeypatch.setattr(config, "CONSOLE_RETRY_MIN_S", 15.0)
    clock = Clock()
    results = [OK] + [FAIL] * 15 + [OK]
    p = console.Poller(300, fetch=scripted(*results), clock=clock)
    p.poll()
    waits = []
    for _ in range(16):
        clock.t = p.next_at
        p.poll()
        waits.append(p.next_at - clock.t)
    assert waits[:6] == [15, 30, 60, 120, 240, 300] and set(waits[6:15]) == {300}
    assert waits[-1] == 300 and p.error is None and p.failures == 0 and p.last_ok == clock.t



def test_worker_turns_exceptions_into_errors():
    def boom():
        raise RuntimeError("socket exploded")

    w = console._Worker(boom)
    w._thread.join(2)
    assert w.done() and w.result == (None, "RuntimeError: socket exploded")


def test_worker_returns_fetch_result():
    w = console._Worker(lambda: OK)
    w._thread.join(2)
    assert w.result == OK


def test_rate_limit_waits_exactly_the_hold_no_fast_retry():
    clock = Clock()
    p = console.Poller(300, fetch=scripted(OK, (None, "rate limited", 900.0), OK), clock=clock)
    p.poll()
    clock.t = p.next_at
    p.poll()
    assert p.next_at - clock.t == 900 and p.held_until == p.next_at
    assert p.summary == DATA and p.error == "rate limited"
    clock.t += 899
    assert not p.due()
    clock.t += 1
    p.poll()
    assert p.held_until is None and p.error is None and p.next_at - clock.t == 300


def test_update_now_respects_rate_limit_hold():
    clock = Clock()
    p = console.Poller(300, fetch=scripted((None, "rate limited", 600.0)), clock=clock)
    p.poll()
    p.update_now()
    assert not p.due()  # r does nothing during the hold
    clock.t = p.held_until
    p.update_now()
    assert p.due()


def test_poller_cleans_error_text():
    p = console.Poller(300, fetch=scripted((None, "HTTP 502 <html>\n<body>bad\tgateway</body>")), clock=Clock())
    p.poll()
    assert p.error == "HTTP 502 <html> <body>bad gateway</body>"


def test_manual_updates_at_most_every_three_seconds():
    now = [1_800_000_000.0]
    p = console.Poller(300, fetch=lambda: ({}, None), clock=lambda: now[0])
    ran = 0
    for _ in range(100):  # a key held down for 10 seconds, each update finished at once
        p.update_now()
        if p.due():
            p.poll()
            ran += 1
        now[0] += 0.1
    assert ran == 4  # at 0, 3, 6 and 9 seconds


def test_manual_limit_does_not_delay_scheduled_updates_or_survive_a_clock_change():
    now = [1_800_000_000.0]
    p = console.Poller(2, fetch=lambda: ({}, None), clock=lambda: now[0])
    p.update_now()
    p.poll()
    now[0] += 2
    p.update_now()          # too soon, but the scheduled update is due anyway
    assert p.due()
    p.poll()
    now[0] -= 3600          # the computer's clock was set back
    p.update_now()
    assert p.due()


def test_new_interval_counts_from_the_last_update():
    now = [1_800_000_000.0]
    p = console.Poller(300, fetch=lambda: ({}, None), clock=lambda: now[0])
    p.poll()
    now[0] += 100
    p.set_interval(60)
    assert p.due()
    p.poll()
    p.set_interval(600)
    assert p.next_at == now[0] + 600
    p.apply(None, "limited", hold_s=900)
    p.set_interval(60)
    assert p.next_at == now[0] + 900 and p.interval == 60   # the hold stays
