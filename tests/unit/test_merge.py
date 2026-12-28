"""Combining replies from several machines, each counted once.

Checks: The CSV round trip, refused files and their wording, damaged rows (time, counts, id,
names, bytes, quotes, huge fields), extra and reordered columns, line ends, paths cut to the
folder name, machine names, that nothing makes the reader raise or slow down; that combining is
the same for every order and nesting, which copy wins, and replies without an id; the numbers
shown after an import, for the same file twice, overlaps, synced folders and our own export.
"""
import csv
import random
import time
from dataclasses import replace
from itertools import permutations

import pytest

from claude_usage.merge import MAX_BYTES, Parsed, combine, describe, parse
from claude_usage.report import REPLY_COLUMNS, build, daily_csv, rows_csv, weekly_csv
from claude_usage.shapes import LOCAL, ImportResult, Reply, reply_id

T0 = 1_790_000_000.0
HEADER = ",".join(REPLY_COLUMNS)
GOOD = dict(time="2026-09-21T10:00:00+07:00", model="claude-opus-5-5", project="demo", session="s1",
            input_tokens="1", output_tokens="2", cache_write_tokens="3", cache_read_tokens="4",
            reply_id="0123456789abcdef", machine="laptop")


def rid(n):
    return reply_id(f"msg_{n}", f"req_{n}")


def reply(n, machine="laptop", at=None, output=10, **fields):
    return Reply(T0 + n if at is None else at, fields.pop("model", "claude-opus-5-5"), fields.pop("session", "s1"),
                 fields.pop("project", "demo"), output=output, id=fields.pop("id", rid(n)), machine=machine, **fields)


def export(replies, own_name):
    return rows_csv(replies, own_name).encode()


def line(**changes):
    return ",".join({**GOOD, **changes}.values())


def read(*lines, own="desktop", header=HEADER, end="\r\n"):
    return parse(end.join([header, *lines, ""]).encode(), own)


def only(parsed):
    assert (parsed.unreadable, parsed.error, len(parsed.replies)) == (0, None, 1)
    return parsed.replies[0]


# --- reading a file ---

def test_round_trip():
    sent = [reply(1, input=5, cache_write=6, cache_read=7), reply(2, session="s2", project='a, "b" é \u2028 \ufffd'),
            reply(3, machine="server", output=0)]
    assert parse(export(sent, "laptop"), "desktop") == Parsed(sent)


def test_round_trip_drops_only_fractions_of_a_second():
    got = only(parse(export([reply(1, LOCAL, at=T0 + 0.75)], "laptop"), "desktop"))
    assert got == reply(1, "laptop", at=T0)


def test_a_file_without_rows_is_fine():
    assert read() == Parsed([])


def test_extra_columns_and_another_order():
    header = "note," + ",".join(reversed(REPLY_COLUMNS))
    cells = ",".join(reversed(GOOD.values()))
    parsed = read(f'"two\r\nlines, ""quoted""",{cells}', f"x,{cells}", header=header)
    assert parsed.replies == [only(read(line()))] * 2 and parsed.unreadable == 0


@pytest.mark.parametrize("end", ["\n", "\r\n"])
@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_bom_line_ends_and_blank_lines(bom, end):
    data = bom + end.join([HEADER, "", line(), "", "  ", line(reply_id="f" * 16)]).encode()
    parsed = parse(data, "desktop")
    assert (len(parsed.replies), parsed.unreadable, parsed.error) == (2, 0, None)


NOT_TEXT = "not a CSV text file"


@pytest.mark.parametrize("data, error", [
    (b"", "empty file"),
    (b"\r\n\r\n", "empty file"),
    (b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR", NOT_TEXT),
    (b"PK\x03\x04\0\0\0,secret", NOT_TEXT),
    (HEADER.encode("utf-16"), NOT_TEXT),
    (b'"time,model', NOT_TEXT),
    (b"," * 200_000, NOT_TEXT),
    (b'{"secret": 1}', "not a replies.csv file"),
    (b"<script>,secret\n1,2", "not a replies.csv file"),
    (HEADER.replace(",session", "").encode(), "missing the column session"),
    (HEADER.replace(",machine", "").encode(), "missing the column machine"),
    (HEADER.replace(",reply_id,machine", "").encode(), "made by an older version; export it again"),
    (HEADER.replace(",reply_id", "").encode(), "made by an older version; export it again"),
])
def test_refused_files(data, error):
    assert parse(data, "desktop") == Parsed([], error=error)


def test_the_exports_with_totals_are_refused():
    replies = [reply(1)]
    now = T0 + 14 * 86400
    for text in (weekly_csv(build(replies, now)), daily_csv(replies, now)):
        assert parse(text.encode(), "desktop").error == "has only totals; import replies.csv instead"


def test_size_limit():
    data = f"{HEADER}\n{line()}\n".encode()
    assert parse(data.ljust(MAX_BYTES + 1), "desktop") == Parsed([], error="larger than 50 MB")


@pytest.mark.parametrize("changes", [
    *(dict(time=t) for t in ("", "yesterday", "2026-09-21T10:00:00", "2026-09-21", "1999-12-31T10:00:00+00:00",
                             "2200-01-01T00:00:00+00:00", "2026-02-30T10:00:00+00:00", "2026-09-21T10:00:00+99:00",
                             "20260921T100000+0000", "٢٠٢٦-09-21T10:00:00+00:00", "1790000000")),
    *(dict(output_tokens=n) for n in ("", "-1", "+1", "1.0", "1e3", "1_000", " 1", "٣", "²", "0x1", "nan",
                                      "1000000000000", "9" * 5000)),
    dict(input_tokens="x"), dict(cache_write_tokens="x"), dict(cache_read_tokens="x"),
    *(dict(reply_id=i) for i in ("", "0123456789abcde", "0123456789abcdef0", "0123456789ABCDEF", "0123456789abcdeg",
                                 " 123456789abcdef")),
    dict(model=""), dict(model="  "), dict(model="x" * 301), dict(session="x" * 301), dict(project="x" * 301),
    dict(machine="x" * 301), dict(machine="a\x1b[31mb"), dict(project="a\tb"), dict(session="a\0b"),
    dict(model="a\x9bb"), dict(project='"two\nlines"'), dict(project="'\tx"), dict(project="one,more"),
    dict(project="/a\x1b/b"), dict(machine="laptop,"),
])
def test_damaged_rows_are_skipped_and_counted(changes):
    parsed = read(line(), line(**changes), line())
    assert (len(parsed.replies), parsed.error) == (2, None)
    assert parsed.unreadable == 1


def test_short_rows_are_damage():
    assert read("a", line().rsplit(",", 1)[0], line()).unreadable == 2


@pytest.mark.parametrize("when", ["2026-09-21T03:00:00Z", "2026-09-21T03:00:00.000+00:00", "2026-09-21T10:00+07:00"])
def test_other_spellings_of_the_same_time(when):
    assert only(read(line(time=when))).at == only(read(line())).at


def test_undecodable_bytes_damage_only_their_row():
    rows = f"{HEADER}\n{line()}\n{line(project='caf#')}\n{line(project='café')}\n".encode().replace(b"#", b"\xe9")
    parsed = parse(rows, "desktop")
    assert ([r.project for r in parsed.replies], parsed.unreadable) == (["demo", "café"], 1)


@pytest.mark.parametrize("project", ['"open', '"a"b', '"""', '"' + "x" * 200_000])
def test_a_stray_quote_costs_only_its_row(project):
    good = [line(project=f'"p, {n}"') for n in range(50)]
    parsed = read(*good[:25], line(project=project), *good[25:])
    assert ([r.project for r in parsed.replies], parsed.unreadable) == ([f"p, {n}" for n in range(50)], 1)


@pytest.mark.parametrize("huge", ["x" * 200_000, '"' + "x" * 200_000 + '"', "x," * 200_000])
def test_a_huge_field_is_damage_and_the_csv_limit_stays(huge):
    limit = csv.field_size_limit()
    parsed = read(line(), line(project=huge), line())
    assert (len(parsed.replies), parsed.unreadable) == (2, 1)
    assert csv.field_size_limit() == limit


def test_a_huge_field_over_several_lines():
    limit = csv.field_size_limit()
    parsed = read(line(), line(project='"' + ("x" * 100_000 + "\n") * 2 + '"'), line())
    assert len(parsed.replies) == 2 and parsed.unreadable >= 1
    assert csv.field_size_limit() == limit


def test_the_longest_names_fit():
    assert only(read(line(project="x" * 300, machine="'=" + "y" * 299))).machine == "=" + "y" * 299


def test_empty_names_become_unknown():
    got = only(read(line(session="", project=" ", machine="")))
    assert (got.session, got.project, got.machine) == ("unknown",) * 3


@pytest.mark.parametrize("name", ["=1+1", "+x", "-x", "@x", "'x", "''=x", "' =x", "x'=y", "'"])
def test_formula_like_names_come_back_exactly(name):
    sent = reply(1, machine=name, project=name, session=name, model=name)
    assert only(parse(export([sent], "laptop"), "desktop")) == sent


def test_only_the_guard_apostrophe_is_removed():
    projects = [r.project for r in read(*(line(project=p) for p in ("'=x", "'x", "''=x", "=x"))).replies]
    assert projects == ["=x", "'x", "''=x", "=x"]


@pytest.mark.parametrize("name", ["<script>alert(1)</script>", '"><img src=x onerror=1>', "&amp;", "'; DROP TABLE x--",
                                  "\u202eevil", "{{x}}", "%s%n"])
def test_hostile_names_stay_text(name):
    sent = reply(1, machine=name.replace("/", ""), session=name)
    assert only(parse(export([sent], "laptop"), "desktop")) == sent


@pytest.mark.parametrize("path, folder", [
    ("/srv/work/secret/app", "app"), ("/srv/app/", "app"), (r"D:\work\app", "app"), (r"D:\work/app\\", "app"),
    (r"/srv/work\app", "app"), ("work/app", "app"), ("'-x/app", "app"), ("/", "unknown"), ("//\\", "unknown"),
    ("/Users/someone", "home"), ("/home/someone/", "home"), (r"C:\Users\someone", "home"),
    ("/Users/someone/app", "app"), ("/" + "x" * 400 + "/app", "app"),
])
def test_a_path_is_cut_to_the_folder_name(path, folder):
    assert only(read(line(project=path))).project == folder


def test_machine_names():
    rows = [line(machine=m) for m in ("desktop", LOCAL, "server", "Desktop")]
    assert [r.machine for r in read(*rows).replies] == [LOCAL, "unknown", "server", "Desktop"]


@pytest.mark.parametrize("own", ["=mac", "'=mac", "mac"])
def test_our_own_name_is_recognised_in_our_export(own):
    assert only(parse(export([reply(1, LOCAL)], own), own)).machine == LOCAL


def test_without_an_own_name_this_computer_means_this_one():
    assert only(read(line(machine=LOCAL), own=LOCAL)).machine == LOCAL


def test_an_empty_machine_is_never_this_computer():
    assert only(read(line(machine=""), own="")).machine == "unknown"


def test_damaged_files_never_raise():
    rng = random.Random(1)
    good = export([reply(n, project='a "b", c') for n in range(8)], "laptop")
    for _ in range(1500):
        data = bytearray(good)
        for _ in range(rng.randint(1, 6)):
            data[rng.randrange(len(data))] = rng.choice(b'",\n\r\0\xff\'=a1')
        parsed = parse(bytes(data[rng.randrange(20):rng.randrange(len(data))]), "desktop")
        assert not (parsed.error and parsed.replies)


# --- combining ---

def test_local_keeps_its_names_and_exact_time():
    local = reply(1, LOCAL, at=T0 + 0.75, session="mine", project="here", output=5)
    copy = parse(export([replace(local, project="there")], "a-laptop"), "desktop").replies
    assert combine(copy, [local]) == combine([local], copy) == [local]


def test_the_first_machine_from_a_to_z_wins_without_a_local_copy():
    b, a = reply(1, "b", at=T0, project="pb", session="sb"), reply(1, "a", at=T0 + 5, project="pa", session="sa")
    assert combine([b], [a]) == combine([a], [b]) == [a]


def test_ties_on_one_machine_go_to_the_smallest():
    copies = [reply(1, at=T0 + 1, session="a"), reply(1, at=T0, session="b", project="b"),
              reply(1, at=T0, session="b", project="a", model="b"), reply(1, at=T0, session="b", project="a", model="a")]
    for order in permutations(copies):
        assert combine(order) == [copies[3]]


def test_counts_come_together_from_the_finished_copy():
    unfinished = reply(1, LOCAL, output=3, input=900, cache_write=900, cache_read=900)
    finished = reply(1, "laptop", output=50, input=1, cache_write=2, cache_read=3, project="other")
    expected = replace(unfinished, output=50, input=1, cache_write=2, cache_read=3)
    assert combine([unfinished], [finished]) == combine([finished], [unfinished]) == [expected]


def test_equal_output_goes_to_the_largest_other_counts():
    copies = [reply(1, input=1, cache_write=9, cache_read=9), reply(1, input=2, cache_write=1, cache_read=9),
              reply(1, input=2, cache_write=2, cache_read=0)]
    for order in permutations(copies):
        assert combine(order) == [copies[2]]


def test_replies_without_an_id_are_all_kept():
    same = reply(1, id="")
    assert combine([same, same], [same]) == [same] * 3


def test_sorted_by_time_then_id():
    rows = [reply(3, at=T0), reply(1, at=T0), reply(2, at=T0 - 1)]
    assert combine(rows) == sorted(rows, key=lambda r: (r.at, r.id))


def test_sessions_shared_by_machines_stay_separate_replies():
    assert len(combine([reply(1, LOCAL)], [reply(2, "laptop")])) == 2


def test_nothing_to_combine():
    assert combine() == combine([], iter(())) == []


def some_replies(rng, count):
    """Few distinct values, so that copies and ties are common."""
    return [Reply(T0 + rng.randrange(2), rng.choice("mn"), rng.choice("st"), rng.choice("pq"), rng.randrange(2),
                  rng.randrange(3), rng.randrange(2), rng.randrange(2), rng.choice(["", "a", "b", "c", "d"]),
                  rng.choice([LOCAL, "a", "z"])) for _ in range(count)]


def test_every_order_of_four_sources():
    rng = random.Random(2)
    for _ in range(20):
        sources = [some_replies(rng, 6) for _ in range(4)]
        expected = combine(*sources)
        for order in permutations(sources):
            assert combine(*(rng.sample(rows, len(rows)) for rows in order)) == expected


def test_combining_in_steps_changes_nothing():
    rng = random.Random(3)
    for _ in range(500):
        a, b, c = (some_replies(rng, rng.randrange(8)) for _ in range(3))
        assert combine(combine(a, b), c) == combine(a, b, c) == combine(a, combine(b, c))
        with_ids = [r for r in a if r.id]
        assert combine(with_ids, combine(with_ids)) == combine(with_ids)


# --- whole imports ---

def imported(data, known=(), own="desktop"):
    parsed = parse(data, own)
    return parsed.replies, describe("file.csv", parsed, known)


def test_the_same_file_twice():
    first, result = imported(export([reply(1), reply(2)], "laptop"))
    assert result == ImportResult("laptop", rows=2, new=2, known=0)
    again, result = imported(export([reply(1), reply(2)], "laptop"), [r.id for r in first])
    assert result == ImportResult("laptop", rows=2, new=0, known=2)
    assert combine(first, again) == combine(first)


def test_overlapping_exports():
    first, _ = imported(export([reply(1), reply(2)], "laptop"))
    second, result = imported(export([reply(2), reply(3)], "laptop"), {r.id for r in first})
    assert (result.new, result.known) == (1, 1)
    assert [r.id for r in combine(first, second)] == [rid(1), rid(2), rid(3)]


def test_a_synced_folder_seen_by_two_machines():
    logs = [reply(1, LOCAL), reply(2, LOCAL)]
    copies, result = imported(export(logs, "laptop"), {r.id for r in logs})
    assert (result.new, result.known) == (0, 2)
    assert combine(copies, logs) == logs


def test_our_own_export_comes_back():
    logs = [reply(1, LOCAL), reply(2, LOCAL)]
    back, result = imported(export(logs, "desktop"), {r.id for r in logs})
    assert result == ImportResult(LOCAL, rows=2, new=0, known=2)
    assert combine(logs, back) == logs


def test_our_own_export_with_fractions_stays_in_the_same_second():
    log = reply(1, LOCAL, at=T0 + 0.75)
    back, _ = imported(export([log], "desktop"))
    assert combine([log], back) == combine(back, [log]) == [replace(log, at=T0)]


def test_a_file_that_already_combines_machines():
    laptop, server = [reply(1, LOCAL), reply(2, LOCAL)], [reply(2, "server"), reply(3, "server")]
    rows, result = imported(export(combine(laptop, server), "laptop"))
    assert result == ImportResult("2 machines", rows=3, new=3)
    assert [r.machine for r in rows] == ["laptop", "laptop", "server"]
    direct, _ = imported(export(server, "server"))
    assert [r.id for r in combine(rows, direct)] == [rid(1), rid(2), rid(3)]


def test_copies_inside_one_file_count_as_known():
    _, result = imported(export([reply(1), reply(1), reply(2)], "laptop"), {rid(2)})
    assert result == ImportResult("laptop", rows=3, new=1, known=2)


def test_a_file_without_machines_goes_by_its_name():
    assert describe("x.csv", Parsed([], error="empty file"), ()) == ImportResult("x.csv", error="empty file")
    assert describe("x.csv", Parsed([], unreadable=3), ()) == ImportResult("x.csv", unreadable=3)


# --- speed ---

def test_a_large_file_is_read_quickly():
    start_of_row = GOOD["time"] + ",claude-opus-5-5,demo,s1,1,2,3,4"
    data = "\n".join([HEADER, *(f"{start_of_row},{n:016x},laptop" for n in range(200_000))]).encode()
    start = time.perf_counter()
    parsed = parse(data, "desktop")
    result = combine(parsed.replies, parsed.replies[::2])
    assert len(result) == 200_000 and parsed.unreadable == 0
    assert time.perf_counter() - start < 20


@pytest.mark.parametrize("row", ['"', 'a","', ',"",""', "x"])
def test_broken_rows_are_not_read_again_and_again(row):
    start = time.perf_counter()
    assert not parse(f"{HEADER}\n".encode() + f"{row}\n".encode() * 20_000, "desktop").replies
    assert time.perf_counter() - start < 10
