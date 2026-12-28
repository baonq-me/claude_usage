"""The dashboard page: one safe, complete HTML document from PageData.

Checks: The page has every section with the right numbers, labels and local times, and stays
balanced in every state (waiting, failed, reading logs, no logs, no use, one to six models, 4 to
12 weeks). Filters, week links and CSV links work without JavaScript and keep the other filters,
URL-encoded. Every value is escaped, including text that contains the nonce placeholder; there are
no style attributes, inline handlers or external URLs. Families keep their colour under filters,
colour is never the only sign of a state, and labels beside the chart never touch. The Machines
card lists every machine with its share and how old its data is, and warns when that is over 7 days.
The import form needs a token, carries it once with the current filters, and shows with its results
even without a report.
"""
import datetime as dt
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import pytest

from claude_usage import shapes, web_page
from claude_usage.shapes import LOCAL, Estimate, ImportResult, Machine, PageData, Report, Week


def at(*parts) -> float:
    """Local wall-clock time as Unix seconds, so the tests pass in any time zone."""
    return dt.datetime(*parts).timestamp()


NOW = at(2026, 12, 28, 22, 16)
FIVE_RESET, WEEK_RESET = at(2026, 12, 29, 0, 26), at(2026, 12, 31, 15, 0)
HOSTILE = "\"'><script>alert(1)</script>{{NONCE}} & é"
VOID = {"meta", "input", "br", "link", "img"}


def window(label, used, reset=WEEK_RESET):
    iso = None if reset is None else dt.datetime.fromtimestamp(reset, dt.timezone.utc).isoformat()
    return {"label": label, "used": used, "left": max(0.0, 100 - used), "resets_at": iso}


def summary(**extra):
    return {"five_hour": window("5-hour", 71.0, FIVE_RESET), "seven_day": window("7-day", 74.0),
            "fable_7d": window("Fable", 21.0), **extra}


ESTIMATES = {
    "pace": {"five_hour": Estimate("pace", True, at(2026, 12, 28, 23, 20)),
             "seven_day": Estimate("pace", True, at(2026, 12, 30, 10, 30)), "fable_7d": Estimate("pace")},
    "routine": {"five_hour": Estimate("routine", reason="needs 2 weeks of logs"),
                "seven_day": Estimate("routine"), "fable_7d": Estimate("routine")},
    "odds": {"five_hour": Estimate("odds", True, at(2026, 12, 28, 23, 40), 0.75),
             "seven_day": Estimate("odds", odds=0.63), "fable_7d": Estimate("odds", odds=0.0)},
}
ALERTS = [("five_hour", at(2026, 12, 28, 23, 20)), ("seven_day", at(2026, 12, 30, 10, 30))]


def report(n=8, by_model=None, **kw):
    by = {"Opus": 1_300_000, "Fable": 500_000, "Other": 200_000} if by_model is None else by_model
    weeks = [Week(dt.date(2026, 12, 21) - dt.timedelta(weeks=n - 1 - i), 40 + i, 340_000, sum(by.values()), 0,
                  170_000_000, dict(by)) for i in range(n)]
    heat = [[0] * 24 for _ in range(7)]
    heat[1][15], heat[6][3] = 58, 1
    base = dict(weeks=weeks, sessions=336, models=[(m, v * n) for m, v in by.items()],
                projects=[("web-shop", 5_200_000), ("api-server", 3_600_000)], heat=heat,
                all_models=list(by), all_projects=["web-shop", "api-server"])
    return Report(**{**base, **kw})


MACHINES = [Machine(LOCAL, 30_100_000, NOW), Machine("laptop", 9_800_000, at(2026, 12, 28, 9, 0)),
            Machine("build-server", 3_200_000, at(2026, 12, 14, 18, 30))]
IMPORTS = [ImportResult("laptop", 2914, 2610, 304), ImportResult("build-server", 1, 1, 0, 3),
           ImportResult("notes.csv", error="no reply_id column, export it again")]


def data(**kw):
    base = dict(now=NOW, summary=summary(), plan="Max", last_ok=NOW, next_at=NOW + 290, alerts=ALERTS,
                estimates=ESTIMATES, report=report())
    return PageData(**{**base, **kw})


class Page(HTMLParser):
    """Collects tags and text, and fails on an unbalanced document."""

    def __init__(self, page: str):
        super().__init__()
        self.tags, self.open, self.words = [], [], []
        self.feed(page)
        self.close()
        assert self.open == []
        self.text = re.sub(r"\s+", " ", " ".join(self.words))

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        assert self.open and self.open.pop() == tag, f"unbalanced </{tag}>"

    def handle_data(self, text):
        if not self.open or self.open[-1] not in ("style", "script"):
            self.words.append(text)

    def all(self, tag, css=None):
        return [a for t, a in self.tags if t == tag and (css is None or css in (a.get("class") or "").split())]


def page(d=None, **kw) -> Page:
    return Page(web_page.render(d or data(), **kw))


NO_USE = Report([Week(dt.date(2026, 12, 21))], 0, [], [], [[0] * 24 for _ in range(7)])
SIX = {f: 300_000 for f in web_page.FAMILIES}
STATES = {
    "full": data(), "all methods": data(method="all"), "waiting": PageData(NOW, None),
    "failed": data(error="timed out", last_ok=None, summary=None, alerts=[]),
    "no logs": data(report=None, report_error="no Claude Code logs found"),
    "no use": data(report=NO_USE), "no weeks": data(report=Report([], 0, [], [], [])),
    "no windows": data(summary={}), "4 weeks": data(report=report(4)), "12 weeks": data(report=report(12)),
    "one model": data(report=report(by_model={"Haiku": 5})), "six models": data(report=report(by_model=SIX)),
    "machines": data(report=report(machines=MACHINES, machine="laptop"), imports=IMPORTS, import_token="t0k"),
    "only this computer": data(report=report(machines=MACHINES[:1]), import_token="t0k"),
    "many machines": data(report=report(machines=[Machine(f"m{i}", 0, None) for i in range(12)])),
    "reading, import": data(report=None, imports=IMPORTS, import_token="t0k"),
    "no logs, import": data(report=None, report_error="no Claude Code logs found", import_token="t0k"),
    "hostile": data(plan=HOSTILE, error=HOSTILE, report_error=HOSTILE, alerts=[(HOSTILE, NOW + 60)],
                    summary={HOSTILE: window(HOSTILE, 5.0)},
                    estimates={"pace": {HOSTILE: Estimate("pace", reason=HOSTILE)}}, import_token=HOSTILE,
                    imports=[ImportResult(HOSTILE, 1), ImportResult(HOSTILE, error=HOSTILE)],
                    report=report(by_model={HOSTILE: 9}, model=HOSTILE, project=HOSTILE,
                                  projects=[(HOSTILE, 9)], all_models=[HOSTILE], all_projects=[HOSTILE],
                                  machine=HOSTILE, machines=[Machine(HOSTILE, 5, NOW)])),
}


# --- the document -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", STATES)
def test_every_state_is_balanced_and_safe(name):
    raw = web_page.render(STATES[name])
    p = Page(raw)
    assert raw.startswith("<!doctype html>") and raw.rstrip().endswith("</html>")
    assert raw.count("{{NONCE}}") == 2
    assert [a["nonce"] for t, a in p.tags if t in ("style", "script")] == ["{{NONCE}}"] * 2
    for tag, attrs in p.tags:
        assert "style" not in attrs and not [k for k in attrs if k.startswith("on")]
        for key in ("href", "src", "action"):
            assert attrs.get(key, "/").startswith("/") and not attrs.get(key, "/").startswith("//")
    assert not re.search(r"https?://|url\(|@import", raw)
    assert "mockup" not in raw.lower() and "None" not in p.text and "nan" not in p.text.split()
    ids = [a["id"] for _, a in p.tags if "id" in a]
    assert len(ids) == len(set(ids))


def test_hostile_text_is_shown_as_text():
    p = page(STATES["hostile"])
    assert len(p.all("script")) == 1
    assert p.text.count("<script>alert(1)</script>") >= 5
    assert HOSTILE in [a.get("value") for a in p.all("option")]


def test_lone_surrogates_do_not_break_the_page():
    d = data(report=report(project="a\ud800", projects=[("a\ud800", 5)]))
    assert web_page.render(d).encode("utf-8")


def test_script_reloads_only_without_a_focused_control():
    raw = web_page.render(data(), refresh_s=45)
    script = raw.split("<script")[1]
    assert "45000" in script and "activeElement" in script and "SELECT" in script and "location.reload()" in script


def test_script_never_drops_a_chosen_file():
    script = web_page.render(data()).split("<script")[1]
    assert script.index("files.length)return") < script.index("location.reload()")


def test_svgs_have_a_name_or_are_hidden():
    for a in page().all("svg"):
        assert a.get("aria-hidden") == "true" or (a["role"] == "img" and (a.get("aria-label") or a["aria-labelledby"]))


# --- header, banner, meters ---------------------------------------------------------------------------

def test_header():
    text = page().text
    assert "Max" in text and "Updated 22:16 · next in 4m" in text


def test_failed_update_keeps_the_old_numbers():
    text = page(data(error="network: timed out", last_ok=NOW - 3000)).text
    assert "Update failed · showing 21:26" in text and "network: timed out" in text and "71 %" in text


def test_waiting_and_reading():
    text = page(PageData(NOW, None)).text
    assert "Waiting for the first update" in text and "Reading Claude Code logs" in text
    assert "No estimates yet" in text


def test_banner_names_each_window_its_time_and_how_early():
    text = page().text
    assert "5-hour limit likely ~23:20 (1h06m early) and 7-day limit likely ~Wed 10:30 (1d4h early)" in text


def test_no_banner_without_alerts():
    assert not [a for _, a in page(data(alerts=[])).tags if a.get("role") == "alert"]


def test_banner_without_a_known_reset_leaves_out_how_early():
    s = summary(seven_day=window("7-day", 74.0, None))
    text = page(data(summary=s, alerts=[("seven_day", NOW - 5)])).text
    assert "7-day limit likely now" in text and "early)" not in text


def test_meters_follow_the_summary():
    names = [a["aria-label"] for _, a in page().tags if a.get("role") == "meter"]
    assert names == ["5-hour usage", "7-day usage", "Fable usage"]
    s = summary()
    del s["five_hour"]
    names = [a["aria-label"] for _, a in page(data(summary=s)).tags if a.get("role") == "meter"]
    assert names == ["7-day usage", "Fable usage"]


@pytest.mark.parametrize("used, colour, word, shown", [
    (0.0, "ok", "OK", 0), (69.9, "ok", "OK", 69), (70.0, "warn", "High", 70), (89.6, "warn", "High", 89),
    (90.0, "crit", "Very high", 90), (100.0, "crit", "Limit reached", 100), (104.0, "crit", "Limit reached", 104),
])
def test_meter_levels(used, colour, word, shown):
    p = page(data(summary={"seven_day": window("7-day", used)}, alerts=[]))
    fill, = p.all("rect", f"f-{colour}")
    assert fill["width"] == f"{min(used, 100):.1f}%"
    meter, = [a for _, a in p.tags if a.get("role") == "meter"]
    assert meter["aria-valuetext"] == f"{shown}% used, {word}" and float(meter["aria-valuenow"]) <= 100
    assert word in p.text and f"{shown} %" in p.text


@pytest.mark.parametrize("key, resets_at, expected", [
    ("five_hour", None, "Not started"), ("seven_day", None, "No reset time"),
    ("seven_day", "garbage", "Reset time unknown"),
])
def test_missing_reset_times(key, resets_at, expected):
    assert expected in page(data(summary={key: {**window("x", 1.0), "resets_at": resets_at}}, alerts=[])).text


def test_reset_times():
    text = page().text
    assert "Resets 00:26 · in 2h10m" in text and "Resets Thu 15:00 · in 2d16h" in text
    past = {"seven_day": window("7-day", 5.0, NOW - 60)}
    assert "Reset was due 22:15" in page(data(summary=past, alerts=[])).text


# --- estimates ------------------------------------------------------------------------------------------

def test_estimates_table():
    p = page()
    for part in ("likely ~23:20", "likely ~Wed 10:30", "not likely", "needs 2 weeks of logs", "75%", "63%", "0%"):
        assert part in p.text
    assert len(p.all("span", "tag")) == 1 and "Recent pace ✓ active" in p.text and "--method" in p.text


def test_all_methods_are_marked_and_explained():
    p = page(data(method="all"))
    assert len(p.all("span", "tag")) == 3 and "needs two to agree" in p.text


def test_only_known_methods_with_data_get_a_row():
    p = page(data(estimates={"odds": {}, "all": {}}, method="odds"))
    assert "Odds from past windows" in p.text and "Weekly routine" not in p.text
    assert p.text.count("no estimate") == 3
    assert not [a for a in p.all("input") if a.get("type") == "radio"]


# --- filters and links ------------------------------------------------------------------------------------

def test_filters_are_a_plain_form():
    p = page(data(report=report(model="Fable", project="web-shop")), weeks=4)
    form, = p.all("form")
    assert (form["method"], form["action"]) == ("get", "/")
    assert [a["name"] for a in p.all("select")] == ["model", "project"]
    assert [a["value"] for a in p.all("option") if "selected" in a] == ["Fable", "web-shop"]
    assert [(a["name"], a["value"]) for a in p.all("input")] == [("weeks", "4")]
    assert [a["type"] for a in p.all("button")] == ["submit"] and "Clear" in p.text


def test_an_active_filter_missing_from_the_choices_stays_selected():
    p = page(data(report=report(project="gone")))
    assert [a["value"] for a in p.all("option") if "selected" in a] == ["gone"]


def test_links_keep_the_filters_and_are_encoded():
    project = "a&b=c d/é#?"
    p = page(data(report=report(model="Opus", project=project)), weeks=12)
    links = [urlsplit(a["href"]) for a in p.all("a")]
    weeks = [parse_qs(u.query) for u in links if u.path == "/"]
    keep = {"model": ["Opus"], "project": [project]}
    assert weeks == [{"weeks": [str(n)], **keep} for n in (4, 8, 12)] + [{"weeks": ["12"]}]  # the last is Clear
    csv = {u.path: parse_qs(u.query) for u in links if u.path != "/"}
    assert csv == {f"/{n}.csv": {"weeks": ["12"], **keep} for n in ("weekly", "daily", "replies")}
    assert [a["href"][:10] for a in p.all("a") if a.get("aria-current")] == ["/?weeks=12"]


# --- report ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("n, text", [
    (0, "0"), (999, "999"), (1234, "1.2k"), (9_960, "10k"), (340_000, "340k"), (999_499, "999k"), (999_960, "1.0M"),
    (11_800_000, "11.8M"), (99_960_000, "100M"), (999_600_000, "1.00B"), (1_360_000_000, "1.36B"),
])
def test_number_format(n, text):
    assert web_page.fmt(n) == text


def test_tiles_table_and_range():
    p = page()
    for part in ("Output tokens 16.0M", "Input tokens 2.7M", "Cache read 1.36B", "Sessions 336", "no change",
                 "Range 2 Nov – 27 Dec 2026", "W52 21–27 Dec 47 340k 2.0M 170M Opus", "W49 30 Nov–6 Dec",
                 "past % isn't recorded", "Local only"):
        assert part in p.text
    assert p.text.index("W52 21–27") < p.text.index("W45 2–8")  # newest first


def test_range_across_two_years_shows_both():
    weeks = [Week(dt.date(2026, 12, 21)), Week(dt.date(2026, 12, 28))]
    assert "21 Dec 2026 – 3 Jan 2027" in page(data(report=report(weeks=weeks))).text


@pytest.mark.parametrize("before, last, text", [
    (100, 111, "▲ +11%"), (100, 95, "▼ −5%"), (100, 0, "▼ −100%"), (0, 50, "nothing earlier")])
def test_week_over_week(before, last, text):
    weeks = [Week(dt.date(2026, 12, 14), output=before), Week(dt.date(2026, 12, 21), output=last)]
    assert text in page(data(report=report(weeks=weeks))).text


def test_no_use_says_so():
    text = page(data(report=NO_USE)).text
    for part in ("No Claude Code use", "No replies", "No model use", "No project use"):
        assert part in text


def test_report_error():
    text = page(STATES["no logs"]).text
    assert "no Claude Code logs found" in text and "Reading" not in text


def test_family_colours_do_not_depend_on_rank_or_filters():
    for by in (SIX, {"Haiku": 9, "Opus": 1}, {"Haiku": 4}):
        p = page(data(report=report(by_model=by)))
        for family in web_page.FAMILIES:
            assert bool(p.all("rect", f"c-{family.lower()}")) == (family in by)


def test_unknown_families_count_as_other():
    parts = web_page._by_family([("Other", 5), ("Newname", 7), ("Opus", 1), ("Fable", 0)])
    assert parts == {"Opus": 1, "Other": 12}


@pytest.mark.parametrize("weeks", [4, 8, 12])
@pytest.mark.parametrize("by", [SIX, {"Opus": 5_000_000, "Fable": 1, "Sonnet": 1, "Other": 1}, {"Opus": 1}])
def test_chart_labels_fit_and_never_touch(weeks, by):
    p = page(data(report=report(weeks, by_model=by)))
    ys = [float(a["y"]) for a in p.all("text", "dl")]
    assert all(a - b >= 13.9 for a, b in zip(ys, ys[1:]))
    assert all(float(a["x"]) + 50 <= 1100 for a in p.all("text", "dl"))
    assert len(p.all("text", "total")) == weeks and all(float(a["y"]) >= 12 for a in p.all("text", "total"))
    for a in p.all("rect", "mark"):
        assert float(a["height"]) > 0


def test_tiny_segments_stay_visible_side_by_side():
    week = Week(dt.date(2026, 12, 21))
    parts = {"Opus": 5_000_000, "Fable": 1, "Sonnet": 1, "Other": 1}
    marks, top, middles = web_page._stack(week, parts, 0, 50, 252, 200 / 5_000_003)
    ys = list(middles.values())
    assert marks.count("<title>") == 4 and all(a - b >= 2.9 for a, b in zip(ys, ys[1:])) and top < ys[-1]


@pytest.mark.parametrize("top", [1, 3, 7, 99, 100, 101, 340_000, 1e6, 2.9e6, 3e6, 9.9e9])
def test_axis_covers_the_tallest_week(top):
    ticks = web_page._axis(top)
    assert ticks[0] == 0 and ticks[-1] >= top and 2 <= len(ticks) <= 5


def test_heatmap():
    p = page()
    assert len(p.all("rect", "h5")) == 2 and len(p.all("rect", "h1")) == 2  # one cell and one legend swatch each
    assert "Tuesday 15:00–16:00 · 58 replies" in p.text and "Sunday 03:00–04:00 · 1 reply" in p.text


def test_projects_beyond_the_top_are_summed():
    p = page(data(report=report(projects=[(f"p{i}", 1000) for i in range(9)])))
    assert "p5" in p.text and "p6" not in p.text and "3 more: 3.0k" in p.text


def test_clock_names_the_day_unless_it_is_obvious():
    now = dt.datetime(2026, 12, 28, 15, 14).timestamp()
    for hours, text in ((2, "17:14"), (8, "23:14"), (20.75, "Tue 11:59"), (-14, "01:14"), (-20, "Sun 19:14")):
        assert web_page._clock(now + hours * 3600, now) == text
    late = dt.datetime(2026, 12, 28, 22, 16).timestamp()
    assert web_page._clock(late + 2 * 3600, late) == "00:16"


# --- machines and import ----------------------------------------------------------------------------------------

def test_machine_filter_only_with_a_choice():
    def names(**kw):
        return [a["name"] for a in page(data(report=report(**kw))).all("select")]
    assert names(machines=MACHINES[:1]) == names() == ["model", "project"]
    assert names(machines=MACHINES) == names(machine="gone") == ["model", "project", "machine"]


def test_every_link_keeps_the_machine():
    machine = "a&b=c d/é#?"
    keep = {"model": ["Opus"], "machine": [machine]}
    p = page(data(report=report(model="Opus", machine=machine)), weeks=12)
    links = [urlsplit(a["href"]) for a in p.all("a")]
    weeks = [parse_qs(u.query) for u in links if u.path == "/"]
    assert weeks == [{"weeks": [str(n)], **keep} for n in (4, 8, 12)] + [{"weeks": ["12"], "machine": [machine]}]
    csv = [parse_qs(u.query) for u in links if u.path != "/"]
    assert csv == [{"weeks": ["12"], **keep}] * 3


def test_machines_card():
    p = page(data(report=report(machines=MACHINES, machine="laptop")))
    for part in ("this computer 30.1M · 70% live", "laptop ✓ shown 9.8M · 23% to 28 Dec 09:00",
                 "build-server 3.2M · 7% to 14 Dec 18:30 ! 14 days old"):
        assert part in p.text
    assert [a.get("aria-current") for a in p.all("li")] == [None, "true", None]
    assert p.text.count("days old") == 1 and "export" not in p.text


@pytest.mark.parametrize("last, text, stale", [
    (NOW - 7 * 86400, "to 21 Dec 22:16", False), (NOW - 7 * 86400 - 60, "to 21 Dec 22:15 ! 7 days old", True),
    (NOW + 3600, "to 28 Dec 23:16", False), (at(2025, 12, 28, 9, 0), "to 28 Dec 2025 09:00 ! 365 days old", True),
    (None, "no replies", False),
])
def test_freshness(last, text, stale):
    p = page(data(report=report(machines=[Machine("laptop", 0, last)])))
    assert f"laptop 0 · 0% {text}" in p.text and ("days old" in p.text) == stale


def test_an_idle_computer_is_still_live():
    p = page(data(report=report(machines=[Machine(LOCAL, 5, NOW - 30 * 86400), MACHINES[1]])))
    assert "this computer 5 · 0% live" in p.text and "days old" not in p.text


def test_machines_beyond_the_top_are_summed_but_the_filtered_one_stays():
    machines = [Machine(f"m{i}", 1000, NOW - (0 if i < 9 else 30 * 86400)) for i in range(11)]
    text = page(data(report=report(machines=machines))).text
    assert "m7 1.0k" in text and "m8 1.0k" not in text and "3 more: 3.0k · ! 2 over 7 days old" in text
    text = page(data(report=report(machines=machines, machine="m10"))).text
    assert "m6 1.0k" in text and "m7 1.0k" not in text and "m10 ✓ shown 1.0k" in text and "3 more: 3.0k" in text


def test_only_this_computer_says_how_to_add_another():
    p = page(STATES["only this computer"])
    assert "python -m claude_usage export" in p.text and "import the file here" in p.text and not p.all("li")


def test_import_form():
    d = data(report=report(model="Opus", machine="laptop"), import_token="t0k")
    p = page(d, weeks=4)
    form, = [a for a in p.all("form") if a["action"] == "/import"]
    assert (form["method"], form["enctype"]) == ("post", "multipart/form-data")
    fields = p.all("input")[1:]  # the first belongs to the filters
    assert [(a["name"], a.get("value")) for a in fields] == [
        ("token", "t0k"), ("weeks", "4"), ("model", "Opus"), ("project", ""), ("machine", "laptop"), ("file", None)]
    assert fields[-1]["type"] == "file" and fields[-1]["accept"] == ".csv,text/csv"
    assert "multiple" in fields[-1] and "required" in fields[-1]
    assert "50 MB" in p.text and web_page.render(d).count("t0k") == 1


def test_no_import_form_without_a_token():
    for d in (data(imports=IMPORTS), data(report=None, imports=IMPORTS)):
        p = page(d)
        assert not p.all("input", None)[1:] and "/import" not in [a["action"] for a in p.all("form")]
        assert "2,610 new" in p.text  # the results still show


def test_import_results():
    p = page(data(imports=IMPORTS))
    assert "laptop : 2,914 rows · 2,610 new · 304 already counted ✓" in p.text
    assert "build-server : 1 row · 1 new · 0 already counted · 3 unreadable" in p.text
    assert "notes.csv not imported: no reply_id column, export it again" in p.text and len(p.all("li", "err")) == 1
    assert [t for t, a in p.tags if a.get("role") == "status"] == ["div"]


@pytest.mark.parametrize("name", ["reading, import", "no logs, import"])
def test_import_works_without_a_report(name):
    p = page(STATES[name])
    assert [a["name"] for a in p.all("input")] == ["token", "weeks", "model", "project", "machine", "file"]
    assert "Machines" in p.text and ("2,610 new" in p.text) == (name == "reading, import")


def test_no_machines_card_when_there_is_nothing_to_say():
    assert "Machines" not in page(data(report=None)).text
