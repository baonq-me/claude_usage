"""Early-limit alerts on screen and in the CLI.

Checks: One limit or several share a single alert (htop row, compact, line, no-terminal line,
`--once`), wording that shrinks to the column, nothing shown when quiet or when the time has
passed, F1 help naming the method and missing estimates. `Forecaster` and `LogFeed`: samples,
two-check rule, `pace` never reads logs, log errors never raised, `--once` covers weekly
windows only. `--method` and `CLAUDE_USAGE_METHOD` choices.
"""
import datetime as dt
import threading
import time

import pytest

import claude_usage.__main__ as cli
from claude_usage import alerts, config, console, shapes, tui, views

PLAIN = views.Style(False)
NOW = dt.datetime(2026, 12, 28, 22, 16).timestamp()  # Mon 22:16 local
RESET_5H = dt.datetime(2026, 12, 29, 0, 26).timestamp()
RESET_7D = dt.datetime(2026, 12, 31, 15, 0).timestamp()
HIT_5H = dt.datetime(2026, 12, 28, 23, 20).timestamp()
HIT_7D = dt.datetime(2026, 12, 30, 10, 30).timestamp()


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def window(used, reset, label, **kw):
    return {"used": used, "left": 100 - used, "resets_at": iso(reset) if reset else None, "label": label, **kw}


SUMMARY = {"five_hour": window(71.0, RESET_5H, "5-hour"), "seven_day": window(74.0, RESET_7D, "7-day"),
           "fable_7d": window(21.0, RESET_7D, "Fable", weekly=True)}
BOTH = [("five_hour", HIT_5H), ("seven_day", HIT_7D)]
PROFILE = {"name": "Alex Tran", "email": "alex@example.com", "plan": "Max", "tier": None, "org": None}


def state(found=(), **kw):
    return views.State(**{**dict(summary=SUMMARY, now=NOW, next_at=NOW + 240, alerts=list(found), profile=PROFILE), **kw})


def screen(layout, s, width=100, height=30, **kw):
    return views.render(layout, s, views.History(), tui.Panel(), width, height, PLAIN, **kw)


# --- wording ---------------------------------------------------------------------------------------

def test_one_limit_says_when_and_how_early():
    assert views.alert_text(state(BOTH[1:])) == "7-day limit likely ~Wed 10:30, 1d4h early"
    assert views.alert_text(state(BOTH[:1])) == "5-hour limit likely ~23:20, 1h06m early"


def test_both_limits_share_one_alert():
    assert views.alert_text(state(BOTH)) == "5-hour ~23:20 + 7-day ~Wed 10:30"
    three = BOTH + [("fable_7d", HIT_7D + 3600)]
    assert views.alert_text(state(three)) == "5-hour ~23:20 + 7-day ~Wed 10:30 + Fable ~Wed 11:30"


@pytest.mark.parametrize("found", [BOTH[1:], BOTH, BOTH + [("fable_7d", HIT_7D)]])
def test_wording_shrinks_to_the_room(found):
    shortest = 0
    for room in range(17, 80):
        text = views.alert_text(state(found), room)
        assert len(text) <= room and "~" in text and len(text) >= shortest
        shortest = len(text)


@pytest.mark.parametrize("s", [
    state(), state([("five_hour", NOW - 1)]), state([("gone", HIT_7D)]), state(BOTH, summary=None),
])
def test_quiet_when_there_is_nothing_to_say(s):
    assert views.alert_text(s) is None
    for layout in views.LAYOUTS:
        text = "\n".join(screen(layout, s))
        assert "Alert" not in text and "limit ~" not in text and "!" not in text


def test_five_hour_alert_after_midnight_has_no_day():
    assert views.alert_when("five_hour", dt.datetime(2026, 12, 29, 0, 5).timestamp(), NOW) == "00:05"


# --- layouts ---------------------------------------------------------------------------------------

def test_htop_has_one_alert_row_under_the_plan():
    lines = screen("htop", state(BOTH))
    assert [l.split("] ")[-1] for l in lines[1:3]] == ["Plan: Max", "Alert: 5-hour ~23:20 + 7-day ~Wed 10:30"]
    assert sum("Alert:" in l for l in lines) == 1


@pytest.mark.parametrize("width", [40, 60, 95, 96, 120, 200])
@pytest.mark.parametrize("found", [BOTH[1:], BOTH])
def test_htop_alert_is_never_cut(width, found):
    lines = screen("htop", state(found), width=width)
    row = next(l for l in lines if "Alert:" in l)
    assert "…" not in row and "10:30" in row
    assert all(tui.visible_len(l) <= width for l in lines)


def test_htop_alert_is_red_and_only_the_alert():
    text = "\n".join(views.header(state(BOTH), 100, views.Style(True)))
    assert "\x1b[31mAlert:\x1b[0m \x1b[31m5-hour" in text


def test_compact_and_line_mark_each_window_at_risk():
    compact = screen("compact", state(BOTH))
    assert compact[1].endswith("│ limit ~23:20") and compact[2].endswith("│ limit ~Wed 10:30")
    assert "limit" not in compact[3]
    assert screen("line", state(BOTH))[0].startswith("5h 71% 2h10m !23:20 │ 7d 74% 2d16h !Wed10:30 │ Fable 21% 2d16h │")


def test_help_names_the_method_and_missing_estimates():
    s = state(method="odds", reasons={"5-hour": "needs 15 min of readings"})
    text = "\n".join(screen("htop", s, show_help=True))
    assert "Alerts use 'odds'" in text and "5-hour: no estimate, needs 15 min of readings" in text


# --- Forecaster and LogFeed ------------------------------------------------------------------------

class NoLogs:
    error = None

    def refresh(self, since):
        raise AssertionError("pace must not read the logs")


class Reader:
    def __init__(self, replies=(), error=None):
        self.replies, self.error, self.since = list(replies), error, []

    def refresh(self, since):
        self.since.append(since)
        return self.replies


def climbing(minutes):
    """5-hour use that will clearly run out: 40% after 100 min, then 1% a minute."""
    now = RESET_5H - 200 * 60 + minutes * 60
    return {"five_hour": window(40.0 + minutes, RESET_5H, "5-hour")}, now


def test_pace_alerts_after_two_checks_and_never_reads_logs(monkeypatch):
    monkeypatch.setattr(alerts.history_logs, "LogReader", NoLogs)
    caster = alerts.Forecaster("pace")
    assert caster.feed is None
    found = [caster.update(*climbing(m)) for m in (0, 5, 10, 15, 20, 25)]
    assert found[:4] == [[], [], [], []]            # learning, then the first likely check
    assert [k for k, _ in found[4]] == ["five_hour"]
    assert abs(found[4][0][1] - (climbing(20)[1] + 40 * 60)) < 60


def test_reason_is_reported_while_learning():
    caster = alerts.Forecaster("pace")
    caster.update(*climbing(0))
    assert "15 min" in caster.reasons["5-hour"]


def test_no_five_hour_window_means_no_five_hour_estimate():
    caster = alerts.Forecaster("pace")
    caster.update({"seven_day": SUMMARY["seven_day"]}, NOW)
    assert "5-hour" not in caster.reasons and list(caster.estimates("pace", {"seven_day": SUMMARY["seven_day"]}, NOW)) == ["seven_day"]


def test_log_feed_keeps_going_when_the_reader_fails():
    class Broken(Reader):
        def refresh(self, since):
            raise OSError("disk")
    feed = alerts.LogFeed(Broken())
    feed.refresh()
    assert feed.replies == [] and "OSError" in feed.error and feed.volume() is None


def test_log_feed_volume_is_cached_until_the_next_refresh():
    feed = alerts.LogFeed(Reader([shapes.Reply(NOW - 60, "claude-fable-5", "s", "p", output=10)]))
    assert feed.volume() is None  # not read yet
    feed.refresh()
    first = feed.volume("Fable")
    assert first is feed.volume("Fable") and first.total(NOW - 100, NOW) > 0
    feed.refresh()
    assert feed.volume("Fable") is not first


def test_forecaster_with_logs_refreshes_in_the_background():
    reader = Reader()
    caster = alerts.Forecaster("odds", alerts.LogFeed(reader))
    caster.update(SUMMARY, NOW)
    caster.feed._thread.join(5)
    assert len(reader.since) == 1 and caster.alerts == []


class GrowingLogs(Reader):
    """Reads what `now` allows, like real logs that grow between refreshes."""

    def __init__(self, replies):
        super().__init__(replies)
        self.now = 0.0

    def refresh(self, since):
        return [r for r in self.replies if r.at <= self.now]


@pytest.mark.parametrize("method", ["routine", "odds"])
@pytest.mark.parametrize("minutes", [5, 15, 30, 60])
def test_log_methods_compare_use_and_tokens_from_the_same_moment(method, minutes):
    """The same steady use every day never passes 90%: no false alert, however rare the updates."""
    start = NOW - 3600
    replies = [shapes.Reply(start - day * 86400 + m * 60, "claude-opus-5-5", "s", "p", output=100)
               for day in range(60) for m in range(300)]
    logs = GrowingLogs(sorted(replies, key=lambda r: r.at))
    caster = alerts.Forecaster(method, alerts.LogFeed(logs))
    checked = 0
    for m in range(minutes, 300, minutes):
        logs.now = start + m * 60
        caster.update({"five_hour": window(90 * m / 300, start + 5 * 3600, "5-hour")}, logs.now)
        caster.finish()
        assert caster.alerts == [], m
        checked += caster.reasons == {}
    assert checked


def test_check_waits_for_a_refresh_that_started_after_the_update():
    feed = alerts.LogFeed(Reader())
    started = []
    feed.start = lambda: started.append(1)
    caster = alerts.Forecaster("odds", feed)
    feed.started = 1  # a refresh from before is still running
    caster.update(SUMMARY, NOW)
    feed.finished = 1
    caster.settle()
    assert caster._latest is not None and len(started) == 2  # too old: asks again
    feed.finished = 2
    caster.settle()
    assert caster._latest is None and caster.reasons


@pytest.mark.parametrize("after", [
    {"five_hour": window(100.0, RESET_5H, "5-hour")},                   # limit reached
    {"five_hour": window(1.0, RESET_5H + 5 * 3600, "5-hour")}, {}])     # new window, no window
def test_alert_ends_with_its_window(after):
    caster = alerts.Forecaster("pace")
    for m in (0, 5, 10, 15, 20, 25):
        caster.update(*climbing(m))
    assert caster.alerts
    assert caster.update(after, climbing(30)[1]) == []


def test_hourly_updates_still_give_a_pace():
    caster = alerts.Forecaster("pace")
    for m in (0, 60):
        caster.update({"five_hour": window(20.0 + m / 2, NOW + 3 * 3600, "5-hour")}, NOW - 3600 + m * 60)
    assert caster.reasons == {}


def test_once_covers_weekly_windows_only():
    summary = {"five_hour": SUMMARY["five_hour"], "seven_day": window(74.0, RESET_7D, "7-day")}
    found = alerts.once("pace", summary, NOW)
    assert [k for k, _ in found] == ["seven_day"] and abs(found[0][1] - HIT_7D) < 600


# --- CLI -------------------------------------------------------------------------------------------

def test_plain_line_carries_the_alert(monkeypatch, capsys):
    class Stop(Exception):
        pass

    class Caster:
        def __init__(self, method):
            assert method == "odds"
            self.alerts = [("seven_day", time.time() + 3600)]

        def update(self, summary, now):
            pass

        def finish(self):
            pass

    def stop(_):
        raise Stop
    live = {"seven_day": window(74.0, time.time() + 2 * 86400, "7-day")}
    monkeypatch.setattr(console, "_fetch", lambda: (live, None, None, None))
    monkeypatch.setattr(console, "_fetch_profile", lambda: ({"plan": "Max"}, None))
    monkeypatch.setattr(console.alerts, "Forecaster", Caster)
    monkeypatch.setattr(console.time, "sleep", stop)
    with pytest.raises(Stop):
        console._run_plain(5, "odds")
    assert "| alert: 7-day limit likely ~" in capsys.readouterr().out


def run_once(monkeypatch, summary_raw, *args):
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.usage, "fetch_raw", lambda: summary_raw)
    monkeypatch.setattr(cli, "_plan", lambda: None)
    return cli.main(["--once", *args])


def test_once_prints_an_alert_only_when_likely(monkeypatch, capsys):
    reset = time.time() + 2.7 * 86400
    assert run_once(monkeypatch, {"seven_day": {"utilization": 74, "resets_at": iso(reset)}}) == 0
    assert "alert      7-day limit likely ~" in capsys.readouterr().out
    assert run_once(monkeypatch, {"seven_day": {"utilization": 20, "resets_at": iso(reset)}}) == 0
    assert "alert" not in capsys.readouterr().out


def test_method_option(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.console, "run", lambda *a, **kw: seen.update(kw) or 0)
    assert cli.main([]) == 0 and seen["method"] == config.METHOD == "pace"
    for m in shapes.METHOD_CHOICES:
        assert cli.main(["--method", m]) == 0 and seen["method"] == m
    with pytest.raises(SystemExit):
        cli.main(["--method", "guess"])
    monkeypatch.setattr(config, "METHOD", "nonsense")
    with pytest.raises(SystemExit):
        cli.main([])
    assert "invalid method 'nonsense'" in capsys.readouterr().err


def test_estimates_ignore_habits_older_than_the_console_reads():
    old, new = (shapes.Reply(NOW - d * 86400, "claude-opus-5-5", "s", "p", output=10) for d in (90, 1))
    feed = alerts.LogFeed(Reader([old, new]), days=3650)
    feed.refresh()
    assert len(feed.replies) == 2 and feed.volume().first == new.at


def test_estimates_are_the_same_with_a_longer_log_history():
    found = [shapes.Reply(NOW - h * 3600, "claude-opus-5-5", "s", "p", output=10 + h % 7 * (50 if h > 95 * 24 else 1))
             for h in range(200 * 24, 0, -2)]  # oldest first, like the log reader
    tables = []
    for days in (alerts.LOG_DAYS, 3650):
        feed = alerts.LogFeed(Reader(found), days=days)
        feed.refresh()
        volume = feed.volume()
        tables.append([volume.total(NOW - d * 86400, NOW) for d in range(1, alerts.LOG_DAYS - 1)])
        assert volume.first >= NOW - (alerts.LOG_DAYS + 1) * 86400
    assert tables[0] == tables[1]


def test_two_threads_never_read_the_logs_at_the_same_time():
    busy, most, go = [], [], threading.Event()

    class Slow:
        error = None

        def refresh(self, since):
            busy.append(1)
            most.append(len(busy))
            go.wait(5)
            busy.pop()
            return []
    feed = alerts.LogFeed(Slow())
    slow_check = feed.running
    feed.running = lambda: (slow_check(), time.sleep(0.01))[0]  # widen the gap between check and start
    threads = [threading.Thread(target=feed.start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    go.set()
    feed.wait()
    assert feed.started == 1 and max(most) == 1


def test_a_bug_in_a_page_estimate_never_stops_the_console(monkeypatch):
    caster = alerts.Forecaster("pace", alerts.LogFeed(Reader()))
    real = alerts.forecast.estimate
    monkeypatch.setattr(alerts.forecast, "estimate", lambda m, *a: real(m, *a) if m == "pace" else 1 / 0)
    summary, now = climbing(0)
    caster.update(summary, now)
    caster.finish()
    assert {e.reason for e in caster.table["odds"].values()} == {"can't be estimated (ZeroDivisionError)"}
    assert caster.table["pace"] and not caster.pending
