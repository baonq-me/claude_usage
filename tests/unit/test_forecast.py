"""Forecast: will a limit likely reach 100% well before its reset?

Checks: Windows from a summary, token weights and range sums, rebuilt 5-hour windows, live
readings (new window, jitter, 24 h), each method's rules and limits (pace, routine, odds, all),
the minimum lead before the reset, alerts that need two results in a row, and speed.
"""
import datetime as dt
import math
import random
import time

import pytest

from claude_usage import forecast
from claude_usage.forecast import AlertTracker, Samples, Volume, estimate, windows
from claude_usage.shapes import DAY, FIVE_HOURS, HOUR, WEEK, Estimate, Reply, Sample, Window

NOW = 1_800_000_000.0
MIN = 60.0


def iso(at):
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()


def entry(used=50.0, resets_at=NOW + HOUR, label="5-hour", **more):
    return {"used": used, "left": 100 - used, "label": label,
            "resets_at": iso(resets_at) if resets_at is not None else None, **more}


def five(used=50.0, left=2 * HOUR):
    return Window("five_hour", "5-hour", used, NOW + left, FIVE_HOURS)


def week(used=50.0, left=3 * DAY):
    return Window("seven_day", "7-day", used, NOW + left, WEEK)


def tokens(at, weight=1.0, model="claude-opus-5-5"):
    """One Opus reply with the given weight (weights are 4 per input token)."""
    return Reply(at, model, "s", "p", input=weight / 4)


def ramp(per_min, minutes=30, last=50.0, age=0.0):
    """Readings every minute up to `age` seconds ago, rising to `last`."""
    return [Sample(NOW - age - i * MIN, last - i * per_min) for i in range(minutes, -1, -1)]


# --- windows -----------------------------------------------------------------------------

def test_windows_kinds_and_lengths():
    got = windows({"five_hour": entry(12), "seven_day": entry(40, NOW + DAY, "7-day"),
                   "fable_7d": entry(7, NOW + DAY, "Fable", weekly=True),
                   "other": entry(5)}, NOW)
    assert got == [Window("five_hour", "5-hour", 12.0, NOW + HOUR, FIVE_HOURS),
                   Window("seven_day", "7-day", 40.0, NOW + DAY, WEEK),
                   Window("fable_7d", "Fable", 7.0, NOW + DAY, WEEK, model="Fable")]


@pytest.mark.parametrize("bad", [
    entry(resets_at=None), entry(resets_at=NOW), entry(resets_at=NOW - 1), {"used": 5, "resets_at": "soon"},
    {"used": 5}, entry(math.nan), {**entry(), "used": None}, None])
def test_windows_skips_idle_past_and_broken(bad):
    assert windows({"five_hour": bad}, NOW) == []


def test_windows_empty_and_zulu_time():
    assert windows(None, NOW) == windows({}, NOW) == []
    text = iso(NOW + HOUR).replace("+00:00", "Z")
    assert windows({"five_hour": {**entry(), "resets_at": text}}, NOW)[0].resets_at == NOW + HOUR


def test_windows_keeps_a_reached_limit():
    assert windows({"five_hour": entry(100)}, NOW)[0].used == 100


# --- volume ------------------------------------------------------------------------------

@pytest.mark.parametrize("model, price", [
    ("claude-fable-5", 8), ("claude-mythos-1", 8), ("claude-OPUS-5-5", 4), ("claude-sonnet-5", 2),
    ("claude-haiku-4-5", 0.1), ("something-else", 4), ("", 4)])
def test_weight_by_family(model, price):
    r = Reply(1.0, model, "s", "p", input=100, output=10, cache_write=40, cache_read=200)
    assert Volume([r]).total(0, 2) == pytest.approx(price * (100 + 50 + 50 + 10))


def test_total_range_is_half_open_and_order_free():
    v = Volume([tokens(30, 4), tokens(10, 1), tokens(20, 2)])
    assert v.first == 10
    assert v.total(10, 30) == 3
    assert v.total(10, 30.1) == 7
    assert v.total(10.1, 20) == v.total(30, 10) == v.total(20, 20) == v.total(math.nan, 5) == 0


def test_volume_model_filter_ignores_case():
    v = Volume([tokens(1, 4, "claude-Fable-5"), tokens(2, 4, "claude-opus-5")], model="FABLE")
    assert v.first == 1 and v.total(0, 9) == 8


def test_empty_volume():
    v = Volume([])
    assert v.first is None and v.starts() == [] and v.total(0, 9) == 0 and v.crossing(0, 9, 1) is None


def test_volume_skips_broken_times():
    assert Volume([tokens(math.nan), tokens(5)]).first == 5


def test_starts_rebuilds_windows():
    at = [0, HOUR, FIVE_HOURS - 1, FIVE_HOURS, 9 * HOUR, 30 * HOUR]
    assert Volume(map(tokens, at)).starts() == [0, FIVE_HOURS, 30 * HOUR]


def test_starts_cannot_be_changed_from_outside():
    v = Volume([tokens(0)])
    v.starts().clear()
    assert v.starts() == [0]


def test_crossing():
    v = Volume([tokens(10, 1), tokens(20, 2), tokens(30, 4)])
    assert v.crossing(0, 99, 3) == 20
    assert v.crossing(0, 99, 3.5) == 30
    assert v.crossing(0, 30, 3.5) is None
    assert v.crossing(15, 99, 2) == 20
    assert v.crossing(15, 99, 0) == 15


# --- samples -----------------------------------------------------------------------------

def record(samples, used, at, resets_at=NOW + 4 * HOUR):
    samples.record({"five_hour": entry(used, resets_at)}, at)


def used_of(samples):
    return [s.used for s in samples.get("five_hour")]


def test_samples_oldest_first():
    s = Samples()
    record(s, 1, NOW), record(s, 2, NOW + 60)
    assert s.get("five_hour") == [Sample(NOW, 1.0), Sample(NOW + 60, 2.0)]
    assert s.get("seven_day") == []


@pytest.mark.parametrize("fall, kept", [(0.5, 2), (0.6, 1)])
def test_samples_fall_starts_a_new_window(fall, kept):
    s = Samples()
    record(s, 50, NOW), record(s, 50 - fall, NOW + 60)
    assert len(used_of(s)) == kept


@pytest.mark.parametrize("move, kept", [(3, 2), (-3, 2), (600, 2), (601, 1), (-601, 1)])
def test_samples_reset_move(move, kept):
    s = Samples()
    record(s, 5, NOW), record(s, 5, NOW + 60, NOW + 4 * HOUR + move)
    assert len(used_of(s)) == kept


def test_samples_slow_reset_drift_is_a_move():
    s = Samples()
    for i in range(4):
        record(s, 5, NOW + i * 60, NOW + 4 * HOUR + i * 250)
    assert len(used_of(s)) == 1


def test_samples_cleared_when_idle_or_absent_but_not_without_an_update():
    s = Samples()
    record(s, 5, NOW)
    s.record(None, NOW + 1)
    assert used_of(s) == [5]
    record(s, 0, NOW + 60, None)
    assert used_of(s) == []
    record(s, 5, NOW + 120)
    s.record({}, NOW + 180)
    assert used_of(s) == []


def test_samples_keep_24_hours():
    s, reset = Samples(), NOW + 3 * DAY
    for h in range(31):
        s.record({"seven_day": entry(h, reset)}, NOW + h * HOUR)
    got = s.get("seven_day")
    assert (got[0].at, got[-1].at) == (NOW + 6 * HOUR, NOW + 30 * HOUR)


def test_samples_clock_going_back_stays_sorted():
    s = Samples()
    record(s, 1, NOW), record(s, 2, NOW + 60), record(s, 3, NOW + 30), record(s, 4, NOW + 30)
    assert s.get("five_hour") == [Sample(NOW, 1.0), Sample(NOW + 30, 4.0)]


# --- shared rules ------------------------------------------------------------------------

@pytest.mark.parametrize("method", ["pace", "routine", "odds", "all"])
@pytest.mark.parametrize("window, reason", [
    (five(100), "limit reached"), (week(120), "limit reached"), (five(left=0), forecast.WINDOW_OVER),
    (five(math.nan), forecast.NO_READING)])
def test_no_estimate_at_all(method, window, reason):
    assert estimate(method, window, [], None, NOW) == Estimate(method, reason=reason)


def test_unknown_method():
    with pytest.raises(ValueError):
        estimate("magic", five(), [], None, NOW)


@pytest.mark.parametrize("method", ["routine", "odds", "all"])
def test_needs_logs(method):
    for window in (five(), week()):
        assert estimate(method, window, ramp(1), None, NOW).reason == "needs Claude Code's local logs"


@pytest.mark.parametrize("method", ["routine", "odds"])
def test_needs_use(method):
    spent = Volume([tokens(NOW - HOUR)])
    assert estimate(method, week(2.9), None, spent, NOW).reason == "needs more use in this window"
    assert estimate(method, week(3), None, spent, NOW).reason != "needs more use in this window"
    for nothing in (Volume([]), Volume([tokens(NOW - 30 * DAY)])):
        assert estimate(method, week(50), None, nothing, NOW).reason == "needs more use in this window"


# --- pace --------------------------------------------------------------------------------

def test_pace_five_hour_likely():
    e = estimate("pace", five(50, 2 * HOUR), ramp(1.0), None, NOW)
    assert e.likely and e.reason is None and e.odds is None
    assert e.at == pytest.approx(NOW + 50 * MIN)


def test_pace_takes_a_samples_object():
    s = Samples()
    for x in ramp(1.0):
        s.record({"five_hour": entry(x.used, NOW + 2 * HOUR)}, x.at)
    assert estimate("pace", five(), s, None, NOW).likely


@pytest.mark.parametrize("per_min, likely", [(0.63, True), (0.62, False), (0.0, False), (-0.01, False)])
def test_pace_five_hour_needs_a_margin(per_min, likely):
    """50% left and 120 min to go: 1.5 x 50 / 120 = 0.625% a minute."""
    e = estimate("pace", five(50, 2 * HOUR), ramp(per_min), None, NOW)
    assert e == Estimate("pace", likely, e.at) and (e.at is not None) == likely


@pytest.mark.parametrize("left_min, likely", [(29, False), (30, True), (31, True)])
def test_pace_five_hour_lead(left_min, likely):
    """15% left at 1% a minute: 100% in 15 min."""
    assert estimate("pace", five(85, left_min * MIN), ramp(1.0, last=85), None, NOW).likely is likely


@pytest.mark.parametrize("samples, ok", [
    ([], False), ([Sample(NOW, 50)], False),
    (ramp(1, 14), True), (ramp(1, 13), False),
    (ramp(1, 16, age=15 * MIN), True), (ramp(1, 16, age=15 * MIN + 1), False),
    ([Sample(NOW - 31.5 * MIN, 20), Sample(NOW, 50)], True),
    ([Sample(NOW - 31.5 * MIN - 1, 20), Sample(NOW, 50)], True),     # rare updates: the reading before
    ([Sample(NOW - 65 * MIN, 20), Sample(NOW, 50)], True),
    ([Sample(NOW - 65 * MIN - 1, 20), Sample(NOW, 50)], False),
    ([Sample(NOW - 20 * MIN, 20), Sample(NOW + 1, 50)], False)])     # clock went back
def test_pace_five_hour_readings_needed(samples, ok):
    e = estimate("pace", five(), samples, None, NOW)
    assert e.reason == (None if ok else "needs 15 min of readings")


def test_pace_ignores_readings_before_the_window():
    window = five(50, FIVE_HOURS - 10 * MIN)
    assert estimate("pace", window, ramp(1), None, NOW).reason == "needs 15 min of readings"


def test_pace_uses_the_last_half_hour_only():
    busy_before = [Sample(NOW - 60 * MIN, 0)] + [Sample(NOW - i * MIN, 50) for i in range(30, -1, -1)]
    assert estimate("pace", five(), busy_before, None, NOW) == Estimate("pace")


def test_pace_after_sleep_waits_for_readings():
    asleep = [Sample(NOW - 3 * HOUR - i * MIN, 40 - i) for i in range(30, -1, -1)] + [Sample(NOW, 50)]
    assert estimate("pace", five(), asleep, None, NOW).reason == "needs 15 min of readings"


@pytest.mark.parametrize("used, left, likely", [
    (60, 3 * DAY, True),        # 15% a day, 40 left: 2.67 days
    (57, 3 * DAY, False),       # 14.25% a day: does not get there
    (91, 18 * HOUR, True),      # 91% in 150 h, 9 left: 14.8 h needed, 18 h left
    (86, 24 * HOUR, False)])    # 86% in 144 h, 14 left: 23.4 h needed, less than 3 h early
def test_pace_weekly(used, left, likely):
    e = estimate("pace", week(used, left), None, None, NOW)
    assert e.reason is None and e.likely is likely
    if likely:
        assert e.at == pytest.approx(NOW + (100 - used) * (WEEK - left) / used)


@pytest.mark.parametrize("elapsed, ok", [(12 * HOUR, True), (12 * HOUR - 1, False), (-HOUR, False)])
def test_pace_weekly_needs_12_hours(elapsed, ok):
    e = estimate("pace", week(30, WEEK - elapsed), None, None, NOW)
    assert e.likely is ok and (e.reason is None) is ok


def test_pace_weekly_unused():
    assert estimate("pace", week(0), None, None, NOW) == Estimate("pace")


# --- routine -----------------------------------------------------------------------------

def history(per_week, spent=50.0, after=DAY, weeks=9):
    """`spent` in this window, and `per_week[w]` (or one number for all) at `after` into the
    remaining time of each past week. A tiny reply far back makes the history long enough."""
    get = per_week.get if isinstance(per_week, dict) else lambda w, _: per_week
    past = [tokens(NOW - w * WEEK + after, get(w, 0)) for w in range(1, 9)]
    return Volume([tokens(NOW - weeks * WEEK, 0), tokens(NOW - HOUR, spent), *past])


def test_routine_likely_at_the_crossing():
    e = estimate("routine", week(), None, history(50), NOW)     # 50% = 50, so 50 more are needed
    assert e.likely and e.at == pytest.approx(NOW + DAY, abs=2)


def test_routine_is_an_average_of_four_weeks():
    assert estimate("routine", week(), None, history({1: 200}), NOW).likely
    assert estimate("routine", week(), None, history({1: 196}), NOW) == Estimate("routine")
    assert not estimate("routine", week(), None, history({5: 9000}), NOW).likely


@pytest.mark.parametrize("early, likely", [(3 * HOUR + 60, True), (3 * HOUR - 60, False)])
def test_routine_lead(early, likely):
    assert estimate("routine", week(), None, history(50, after=3 * DAY - early), NOW).likely is likely


@pytest.mark.parametrize("first, ok", [(NOW - 4 * WEEK, True), (NOW - 4 * WEEK + 1, False)])
def test_routine_needs_four_weeks(first, ok):
    v = Volume([tokens(first), tokens(NOW - HOUR, 50)])
    assert estimate("routine", week(), None, v, NOW).reason == (None if ok else "needs 4 weeks of history")


def test_routine_five_hour_uses_the_same_clock_span():
    assert estimate("routine", five(), None, history(50, after=HOUR), NOW).likely
    assert not estimate("routine", five(), None, history(50, after=3 * HOUR), NOW).likely   # after the reset


# --- odds, weekly ------------------------------------------------------------------------

def odds_week(volume, **kw):
    return estimate("odds", week(), None, volume, NOW, **kw)


def test_odds_weekly_share_and_median():
    e = odds_week(history(50))
    assert e.likely and e.odds == 1 and e.at == pytest.approx(NOW + DAY)
    e = odds_week(history({w: 50 for w in range(1, 4)}))
    assert not e.likely and e.at is None and e.odds == 3 / 8


@pytest.mark.parametrize("odds_min, likely", [(None, True), (0.5, True), (0.51, False)])
def test_odds_weekly_minimum(odds_min, likely):
    e = odds_week(history({w: 50 for w in range(1, 5)}), odds_min=odds_min)
    assert e.odds == 0.5 and e.likely is likely


def test_odds_minimum_of_zero_still_needs_a_time():
    assert odds_week(history(0), odds_min=0) == Estimate("odds", odds=0.0)


@pytest.mark.parametrize("before, reaches", [
    (50, 50), (25, 25), (100, 100), (5000, 150), (1, 50 / 3), (0, 50)])
def test_odds_weekly_scales_by_recent_use(before, reaches):
    """Recent use is 50. A past week half as busy before now counts double, within 1/3 to 3."""
    def volume(amount):
        rows = [tokens(NOW - 9 * WEEK, 0), tokens(NOW - HOUR, 50)]
        for w in range(1, 9):
            rows += [tokens(NOW - w * WEEK - HOUR, before), tokens(NOW - w * WEEK + DAY, amount)]
        return Volume(rows)
    assert odds_week(volume(reaches * 1.01)).odds == 1
    assert odds_week(volume(reaches * 0.99)).odds == 0


@pytest.mark.parametrize("first, ok", [(4 * WEEK + 3 * DAY, True), (4 * WEEK + 3 * DAY - 1, False)])
def test_odds_weekly_needs_four_full_weeks(first, ok):
    v = Volume([tokens(NOW - first), tokens(NOW - HOUR, 50)])
    assert odds_week(v).reason == (None if ok else "needs 4 weeks and 3 days of history")


def test_odds_weekly_uses_only_weeks_in_history():
    v = Volume([tokens(NOW - 6 * WEEK, 0), tokens(NOW - HOUR, 50)]
               + [tokens(NOW - w * WEEK + DAY, 50) for w in (1, 2)])
    assert odds_week(v).odds == 2 / 5


def test_odds_weekly_lead():
    e = odds_week(history(50, after=3 * DAY - 2 * HOUR))
    assert e == Estimate("odds", odds=1.0)


# --- odds, 5-hour ------------------------------------------------------------------------

def past_windows(amounts, recent=1.0, after=30 * MIN):
    """This window: 3 h in, 50 spent. Past windows, newest first: `recent` just before the
    3 h mark (or one per window), then `amounts[i]` some time after it."""
    recents = recent if isinstance(recent, list) else [recent] * len(amounts)
    rows = [tokens(NOW - 3 * HOUR, 49), tokens(NOW - 10 * MIN, 1)]
    for i, (amount, r) in enumerate(zip(amounts, recents)):
        start = NOW - 3 * HOUR - (i + 1) * 6 * HOUR
        rows += [tokens(start, 1), tokens(start + 3 * HOUR - 10 * MIN, r),
                 tokens(start + 3 * HOUR + after, amount)]
    return Volume(rows)


def odds_five(volume, **kw):
    return estimate("odds", five(), None, volume, NOW, **kw)


@pytest.mark.parametrize("hits, likely", [(20, True), (14, True), (13, False), (0, False)])
def test_odds_five_hour_share(hits, likely):
    e = odds_five(past_windows([50] * hits + [49] * (20 - hits)))
    assert e.odds == hits / 20 and e.likely is likely
    if likely:
        assert e.at == pytest.approx(NOW + 30 * MIN)


def test_odds_five_hour_minimum():
    volume = past_windows([50] * 10 + [0] * 10)
    assert odds_five(volume, odds_min=0.5).likely and not odds_five(volume).likely


@pytest.mark.parametrize("count, ok", [(20, True), (19, False)])
def test_odds_five_hour_needs_20_windows(count, ok):
    assert odds_five(past_windows([50] * count)).reason == (None if ok else "needs 20 past 5-hour windows")


def test_odds_five_hour_takes_the_most_similar_windows():
    volume = past_windows([0] * 20 + [50] * 20, recent=[30.0] * 20 + [1.0] * 20)
    assert odds_five(volume).odds == 1


@pytest.mark.parametrize("after, likely", [(105 * MIN, True), (105 * MIN + 1, False)])
def test_odds_five_hour_lead(after, likely):
    e = odds_five(past_windows([50] * 20, after=after))
    assert e.odds == 1 and e.likely is likely


# --- all ---------------------------------------------------------------------------------

def test_all_needs_two_likely():
    """Weekly, 60% used after 4 days: pace says yes in 2.67 days."""
    yes = estimate("all", week(60), None, history(50), NOW)
    assert yes == Estimate("all", True, pytest.approx(NOW + DAY, abs=2))    # median of 1, 1 and 2.67 days
    assert estimate("all", week(60), None, history(0), NOW) == Estimate("all")


def test_all_with_two_answers():
    young = Volume([tokens(NOW - 4 * WEEK, 0), tokens(NOW - HOUR, 60)]      # too short for the odds
                   + [tokens(NOW - w * WEEK + DAY, 50) for w in range(1, 5)])
    assert estimate("odds", week(60), None, young, NOW).reason
    e = estimate("all", week(60), None, young, NOW)
    assert e.likely and e.at == pytest.approx(NOW + (DAY + 40 * 4 * DAY / 60) / 2, abs=2)


def test_all_with_one_answer_gives_a_reason():
    v = Volume([tokens(NOW - HOUR, 50)])
    assert estimate("all", week(60), None, v, NOW) == Estimate("all", reason="needs 4 weeks of history")


# --- alerts ------------------------------------------------------------------------------

YES, NO = Estimate("pace", True, NOW + HOUR), Estimate("pace")


def run(tracker, *rounds, key="five_hour", start=NOW):
    """One check every 2 minutes, the closest that count separately."""
    return [bool(tracker.update({key: e}, start + i * 2 * MIN)) for i, e in enumerate(rounds)]


def test_alert_starts_after_two_and_clears_after_two():
    assert run(AlertTracker(), YES, YES, NO, YES, NO, NO, YES, NO, YES, YES) == [
        False, True, True, True, True, False, False, False, False, True]


def test_alert_keeps_the_latest_time():
    t = AlertTracker()
    run(t, YES)
    later = Estimate("pace", True, NOW + 2 * HOUR)
    assert t.update({"five_hour": later}, NOW + 5 * MIN) == [("five_hour", NOW + 2 * HOUR)]
    assert t.update({"five_hour": NO}, NOW + 10 * MIN) == [("five_hour", NOW + 2 * HOUR)]


@pytest.mark.parametrize("gap, alert", [(0, False), (2, False), (119, False), (120, True), (-60, True)])
def test_two_checks_seconds_apart_count_as_one(gap, alert):
    t = AlertTracker()
    t.update({"five_hour": YES}, NOW)
    assert bool(t.update({"five_hour": YES}, NOW + gap)) is alert


def test_a_quick_second_check_does_not_clear_an_alert():
    t = AlertTracker()
    run(t, YES, YES)
    later = NOW + 10 * MIN
    assert t.update({"five_hour": NO}, later) and t.update({"five_hour": NO}, later + 5)
    assert t.update({"five_hour": NO}, later + 5 * MIN) == []


def test_reaching_the_limit_ends_the_alert_at_once():
    t = AlertTracker()
    run(t, YES, YES)
    assert t.update({"five_hour": Estimate("pace", reason="limit reached")}, NOW + 10 * MIN) == []


def test_alert_dropped_when_its_time_has_passed():
    t = AlertTracker()
    run(t, YES, YES)
    assert t.update({"five_hour": NO}, NOW + HOUR) == []


def test_alerts_sorted_by_time():
    t, both = AlertTracker(), {"seven_day": Estimate("pace", True, NOW + DAY), "five_hour": YES}
    t.update(both, NOW)
    assert t.update(both, NOW + 5 * MIN) == [("five_hour", NOW + HOUR), ("seven_day", NOW + DAY)]


def test_alert_forgets_a_missing_window():
    t = AlertTracker()
    run(t, YES, YES)
    assert t.update({}, NOW) == []
    assert run(t, YES, YES) == [False, True]
    t = AlertTracker()
    run(t, YES), t.update({}, NOW)
    assert run(t, YES) == [False]


@pytest.mark.parametrize("at", [None, math.nan, NOW - 1])
def test_alert_ignores_a_likely_without_a_usable_time(at):
    assert run(AlertTracker(), Estimate("pace", True, at), Estimate("pace", True, at)) == [False, False]


# --- whole session and speed -------------------------------------------------------------

def test_session_with_a_reset_in_the_middle():
    """1% a minute up to 80%, then the window resets and use is light."""
    samples, tracker, alerts = Samples(), AlertTracker(), {}
    for i in range(121):
        now, fresh = NOW + i * MIN, i > 60
        used = (i - 60) * 0.1 if fresh else 20 + i
        jitter = i % 3 - 1
        reset = NOW + (6 * HOUR if fresh else 3 * HOUR) + jitter
        summary = {"five_hour": entry(used, reset)}
        samples.record(summary, now)
        found = {w.key: estimate("pace", w, samples, None, now) for w in windows(summary, now)}
        alerts[i] = tracker.update(found, now)
    assert not alerts[15] and alerts[16] and alerts[60]     # first estimate at minute 14, confirmed 2 min later
    assert alerts[16][0][1] == pytest.approx(NOW + 80 * MIN)
    assert not any(alerts[i] for i in range(63, 121))
    assert len(samples.get("five_hour")) == 60


def test_speed_with_60000_replies():
    rng = random.Random(1)
    v = Volume([tokens(NOW - rng.random() * 10 * WEEK, 4) for _ in range(60_000)])
    for window in (week(), five()):
        began = time.perf_counter()
        e = estimate("odds", window, None, v, NOW)
        assert time.perf_counter() - began < 0.5    # normally a few ms; generous for busy machines
        assert e.reason is None
