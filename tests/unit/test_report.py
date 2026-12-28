"""The weekly report: full local weeks, filters and the CSV exports.

Checks: Model families, Mondays of the last full weeks, range edges, empty weeks, sessions
counted once, heat map, filters and their choices, unknown filters, daylight-saving changes in
both directions, other time zones, CSV columns, days without use, line ends, quoting, formula
injection, and that the exports and the report agree.
"""
import csv
import datetime as dt
import io
import os
import time
from zoneinfo import ZoneInfo

import pytest

from claude_usage import report
from claude_usage.shapes import Reply, Week

OPUS, FABLE = "claude-opus-5-5", "claude-fable-5"


@pytest.fixture
def zone():
    """Switch the local time zone: zone("Europe/Berlin"). The old one is put back afterwards."""
    old = os.environ.get("TZ")

    def use(name):
        os.environ["TZ"] = name
        time.tzset()
        return ZoneInfo(name)

    yield use
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


@pytest.fixture
def utc(zone):
    return zone("UTC")


def at(tz, *parts):
    return dt.datetime(*parts, tzinfo=tz).timestamp()


def reply(when, model=OPUS, session="s1", project="demo", output=10, **counts):
    return Reply(when, model, session, project, output=output, **counts)


def rows(text):
    return list(csv.DictReader(io.StringIO(text, newline="")))


@pytest.mark.parametrize("model, name", [
    (OPUS, "Opus"), (FABLE, "Fable"), ("claude-3-5-sonnet-20241022", "Sonnet"), ("CLAUDE-HAIKU-4", "Haiku"),
    ("claude-mythos-1", "Mythos"), ("unknown", "Other"), ("", "Other")])
def test_family(model, name):
    assert report.family(model) == name


def test_week_starts_leaves_out_the_current_week(utc):
    expected = [dt.date(2026, 12, 14), dt.date(2026, 12, 21)]
    assert report.week_starts(at(utc, 2026, 12, 28), 2) == expected             # Monday 00:00
    assert report.week_starts(at(utc, 2027, 1, 3, 23, 59, 59), 2) == expected   # Sunday night
    assert report.week_starts(at(utc, 2027, 1, 4), 1) == [dt.date(2026, 12, 28)]
    assert report.since(at(utc, 2026, 12, 30), 2) == at(utc, 2026, 12, 14)


def test_range_edges_and_empty_weeks(utc):
    now = at(utc, 2026, 12, 30)
    first, end = at(utc, 2026, 12, 7), at(utc, 2026, 12, 28)
    got = report.build([reply(first - 1), reply(first, output=1), reply(end - 1, output=2), reply(end)], now, 3)
    assert [w.output for w in got.weeks] == [1, 0, 2]
    assert got.weeks[1] == Week(dt.date(2026, 12, 14))
    assert sum(map(sum, got.heat)) == 2


def test_totals_sessions_and_heat(utc):
    now = at(utc, 2026, 12, 30)
    got = report.build([
        reply(at(utc, 2026, 12, 14, 9), input=1, cache_write=2, cache_read=3),
        reply(at(utc, 2026, 12, 14, 9, 30), FABLE, "s2", output=5),
        reply(at(utc, 2026, 12, 27, 23), input=4),
    ], now, 2)
    first, second = got.weeks
    assert (first.sessions, first.input, first.output, first.cache_write, first.cache_read) == (2, 1, 15, 2, 3)
    assert first.by_model == {"Opus": 10, "Fable": 5}
    assert (second.sessions, second.input) == (1, 4)
    assert got.sessions == 2  # s1 is in both weeks
    assert (got.heat[0][9], got.heat[6][23]) == (2, 1)
    assert (len(got.heat), {len(day) for day in got.heat}) == (7, {24})
    assert got.models == [("Opus", 20), ("Fable", 5)]


@pytest.fixture
def mixed(utc):
    monday = at(utc, 2026, 12, 21, 8)
    return at(utc, 2026, 12, 30), [
        reply(monday, OPUS, "s1", "small", 10), reply(monday + 1, FABLE, "s1", "big", 100),
        reply(monday + 2, OPUS, "s2", "big", 30), reply(at(utc, 2026, 12, 29), "claude-haiku-4", "s3", "now", 999)]


def test_filters_keep_the_choices(mixed):
    now, replies = mixed
    got = report.build(replies, now, 1, model="Opus", project="big")
    assert (got.weeks[0].output, got.sessions, got.model, got.project) == (30, 1, "Opus", "big")
    assert (got.models, got.projects) == ([("Opus", 30)], [("big", 30)])
    assert got.all_models == ["Fable", "Opus"]      # largest first; this week's Haiku is out of range
    assert got.all_projects == ["big", "small"]


def test_unknown_filter_and_no_replies_give_an_empty_report(mixed):
    now, replies = mixed
    for got in (report.build(replies, now, 2, model="Nope"), report.build(replies, now, 2, project="nope"),
                report.build([], now, 2)):
        assert got.weeks == [Week(dt.date(2026, 12, 14)), Week(dt.date(2026, 12, 21))]
        assert (got.sessions, got.models, got.projects, sum(map(sum, got.heat))) == (0, [], [], 0)
        assert len(rows(report.weekly_csv(got))) == 2


# --- time zones and daylight saving ---

@pytest.mark.parametrize("sunday, hours", [((2026, 3, 29), 167), ((2026, 10, 25), 169)], ids=["spring", "autumn"])
def test_week_with_a_clock_change(zone, sunday, hours):
    tz = zone("Europe/Berlin")
    monday = dt.date(*sunday) + dt.timedelta(days=1)
    first = monday - dt.timedelta(days=7)
    start, end = at(tz, *first.timetuple()[:3]), at(tz, *monday.timetuple()[:3])
    assert end - start == hours * 3600
    now = end + 3600
    assert report.since(now, 1) == start
    replies = [reply(start - 1), reply(start, output=1), reply(end - 1, output=2), reply(end)]
    got = report.build(replies, now, 1)
    assert [(w.start, w.output) for w in got.weeks] == [(first, 3)]
    assert (got.heat[0][0], got.heat[6][23]) == (1, 1)
    days = rows(report.daily_csv(replies, now, 1))
    assert [d["start"] for d in days] == [(first + dt.timedelta(days=n)).isoformat() for n in range(7)]
    assert [d["output_tokens"] for d in days] == ["1", "0", "0", "0", "0", "0", "2"]


def test_day_follows_the_local_zone(zone):
    instant = at(ZoneInfo("UTC"), 2026, 12, 20, 18)  # Sunday in UTC, Monday 01:00 in Ho Chi Minh City
    now = at(ZoneInfo("UTC"), 2026, 12, 30)
    zone("UTC")
    assert [w.output for w in report.build([reply(instant)], now, 2).weeks] == [10, 0]
    zone("Asia/Ho_Chi_Minh")
    got = report.build([reply(instant)], now, 2)
    assert ([w.output for w in got.weeks], got.heat[0][1]) == ([0, 10], 1)
    assert rows(report.replies_csv([reply(instant)], now, 2))[0]["time"] == "2026-12-21T01:00:00+07:00"


# --- CSV ---

def test_weekly_csv(mixed):
    now, replies = mixed
    text = report.weekly_csv(report.build(replies, now, 2))
    assert text == (
        "week,start,end,sessions,input_tokens,output_tokens,cache_write_tokens,cache_read_tokens,"
        "output_Fable,output_Opus\r\n"
        "W51,2026-12-14,2026-12-20,0,0,0,0,0,0,0\r\n"
        "W52,2026-12-21,2026-12-27,2,0,140,0,0,100,40\r\n")


def test_daily_csv_has_every_day_and_agrees_with_the_weeks(mixed):
    now, replies = mixed
    weekly = rows(report.weekly_csv(report.build(replies, now, 2, model="Opus")))
    daily = rows(report.daily_csv(replies, now, 2, model="Opus"))
    assert len(daily) == 14 and daily[0].keys() == weekly[0].keys()
    assert all(d["start"] == d["end"] for d in daily)
    assert (daily[7]["week"], daily[7]["sessions"], daily[7]["output_Opus"]) == ("W52", "2", "40")
    assert sum(int(d["output_tokens"]) for d in daily) == sum(int(w["output_tokens"]) for w in weekly) == 40


def test_replies_csv_is_sorted_and_filtered(mixed):
    now, replies = mixed
    text = report.replies_csv(replies[::-1], now, 1, project="big")
    assert text == (
        "time,model,project,session,input_tokens,output_tokens,cache_write_tokens,cache_read_tokens,reply_id,machine\r\n"
        "2026-12-21T08:00:01+00:00,claude-fable-5,big,s1,0,100,0,0,,this computer\r\n"
        "2026-12-21T08:00:02+00:00,claude-opus-5-5,big,s2,0,30,0,0,,this computer\r\n")


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_formulas_are_disarmed(utc, start):
    now, bad = at(utc, 2026, 12, 30), start + 'cmd|"x",1'
    [row] = rows(report.replies_csv([reply(at(utc, 2026, 12, 21), bad, bad, bad)], now, 1))
    assert row["model"] == row["project"] == row["session"] == "'" + bad
    assert row["output_tokens"] == "10"


def test_machines_keep_their_place_whatever_the_machine_filter(utc):
    now, week = at(utc, 2026, 12, 30), at(utc, 2026, 12, 22)
    replies = [reply(week, output=5), reply(week, output=30, machine="laptop"), reply(week, output=20, machine="server", project="x"),
               reply(at(utc, 2026, 12, 29), output=99, machine="laptop"), reply(at(utc, 2026, 1, 5), machine="old")]
    r = report.build(replies, now, 1)
    assert [(m.name, m.output, m.live) for m in r.machines] == [
        ("this computer", 5, True), ("laptop", 30, False), ("server", 20, False), ("old", 0, False)]
    assert r.machines[1].last == at(utc, 2026, 12, 29)     # newer than the range
    only = report.build(replies, now, 1, machine="laptop")
    assert only.machines == r.machines and only.machine == "laptop"
    assert (only.weeks[0].output, only.projects, only.all_projects) == (30, [("demo", 30)], ["demo", "x"])
    assert [m.output for m in report.build(replies, now, 1, project="x").machines] == [0, 20, 0, 0]


def test_csv_files_follow_the_machine_filter_and_name_this_computer(utc):
    now, week = at(utc, 2026, 12, 30), at(utc, 2026, 12, 22)
    replies = [reply(week, output=5), reply(week, output=30, machine="laptop")]
    assert sum(int(d["output_tokens"]) for d in rows(report.daily_csv(replies, now, 1, machine="laptop"))) == 30
    assert [r["machine"] for r in rows(report.replies_csv(replies, now, 1, own_name="mac"))] == ["mac", "laptop"]
