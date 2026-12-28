"""Reading Claude Code's local logs: which lines count, once each, and only what is new.

Checks: Duplicates across lines and files (largest output kept, earliest time, session and
project), lines to skip (synthetic, API errors, no usage, bad JSON, wrong types, no time),
half-written last lines, appended, shrunk, replaced and deleted files, files older than the
range, unreadable files, damaged UTF-8, huge lines, the default folder, folder names without
their path, and that message text is never kept. After each change the incremental reader must
equal a fresh one.
"""
import builtins
import datetime as dt
import json
import os
from pathlib import Path

import pytest

from claude_usage import history_logs
from claude_usage.history_logs import LogReader
from claude_usage.shapes import Reply

SECRET = "TOP-SECRET-MESSAGE-TEXT"
T0 = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc).timestamp()


def line(n=1, at=T0, out=10, **changes):
    """One made-up log line. `changes` replace top-level, message_ or usage_ fields; ... removes one."""
    stamp = dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat(timespec="milliseconds")
    data = {"type": "assistant", "timestamp": stamp.replace("+00:00", "Z"), "sessionId": "s1",
            "cwd": "/made/up/parent/demo", "requestId": f"req_{n}",
            "message": {"id": f"msg_{n}", "model": "claude-opus-5-5",
                        "content": [{"type": "text", "text": SECRET}],
                        "usage": {"input_tokens": 1, "output_tokens": out,
                                  "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4}}}
    for name, value in changes.items():
        target = data
        if name.startswith("message_"):
            target, name = data["message"], name.removeprefix("message_")
        elif name.startswith("usage_"):
            target, name = data["message"]["usage"], name.removeprefix("usage_")
        if value is ...:
            del target[name]
        else:
            target[name] = value
    return json.dumps(data) + "\n"


def write(path, *lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines))
    return path


def append(path, text):
    with open(path, "a") as f:
        f.write(text)


def fresh(root, since=0.0):
    return LogReader(root).refresh(since)


def outputs(replies):
    return [r.output for r in replies]


@pytest.fixture
def log(tmp_path):
    return tmp_path / "p" / "a.jsonl"


def test_reads_all_fields(tmp_path, log):
    write(log, line())
    reader = LogReader(tmp_path)
    [r] = reader.refresh(0)
    assert r == Reply(T0, "claude-opus-5-5", "s1", "demo", 1, 10, 3, 4, id=r.id, machine="this computer")
    assert reader.error is None


def test_filters_by_time_and_sorts(tmp_path):
    write(tmp_path / "a.jsonl", line(3, T0 + 30, 3), line(1, T0 + 10, 1))
    write(tmp_path / "b" / "subagents" / "c.jsonl", line(2, T0 + 20, 2, isSidechain=True))
    reader = LogReader(tmp_path)
    assert outputs(reader.refresh(0)) == [1, 2, 3]
    assert outputs(reader.refresh(T0 + 20)) == [2, 3]  # `since` itself is included
    assert outputs(reader.refresh(0)) == [1, 2, 3]     # and may move back


# --- each reply once ---

def test_same_reply_on_several_lines_keeps_the_largest_output(tmp_path, log):
    write(log, line(1, T0, 2), line(1, T0 + 5, 50, usage_input_tokens=7), line(1, T0 + 6, 20))
    [reply] = fresh(tmp_path)
    assert (reply.at, reply.output, reply.input) == (T0, 50, 7)


@pytest.mark.parametrize("names", [("a", "b"), ("b", "a")])
def test_copy_in_another_file_keeps_the_earliest_origin(tmp_path, names):
    first, second = (tmp_path / f"{n}.jsonl" for n in names)
    write(first, line(1, T0, 5))
    write(second, line(1, T0 + 9, 80, sessionId="s2", cwd="/x/other"))
    [reply] = fresh(tmp_path)
    assert (reply.at, reply.session, reply.project, reply.output) == (T0, "s1", "demo", 80)


def test_copy_with_the_same_time_belongs_to_the_older_file(tmp_path, monkeypatch):
    write(tmp_path / "a.jsonl", line(sessionId="copy"))
    write(tmp_path / "b.jsonl", line(sessionId="original"))
    reader = LogReader(tmp_path)
    reader.refresh(0)
    created = {"a.jsonl": 2.0, "b.jsonl": 1.0}
    for path, file in reader._files.items():
        file.created = created[os.path.basename(path)]
    assert [r.session for r in reader._merge()] == ["original"]


def test_same_message_id_with_another_request_is_another_reply(tmp_path, log):
    write(log, line(1), line(1, requestId="req_other"), line(1, requestId=...))
    assert len(fresh(tmp_path)) == 3


# --- lines that do not count ---

@pytest.mark.parametrize("changes", [
    {"message_model": "<synthetic>"}, {"isApiErrorMessage": True}, {"type": "attachment"}, {"type": ...},
    {"message": None}, {"message": [1]}, {"message_usage": ...}, {"message_usage": {}}, {"message_usage": [1]},
    {"message_id": ...}, {"message_id": 5}, {"message_model": ...}, {"message_model": 5},
    {"timestamp": ...}, {"timestamp": 5}, {"timestamp": "yesterday"}, {"timestamp": ""},
    {"usage_output_tokens": -1}, {"usage_output_tokens": True}, {"usage_input_tokens": "9"},
    {"usage_input_tokens": 1.5}, {"usage_cache_read_input_tokens": [1]},
], ids=str)
def test_skipped_lines(tmp_path, log, changes):
    write(log, line(1, **changes), line(2, out=22))
    assert outputs(fresh(tmp_path)) == [22]


@pytest.mark.parametrize("junk", ['{"usage": \n', '["usage"]\n', '"usage"\n', "\n", '{"usage": ' + "[" * 200_000 + "\n"],
                         ids=["cut", "list", "string", "empty", "deep"])
def test_bad_json_is_skipped(tmp_path, log, junk):
    write(log, junk, line(out=7))
    assert outputs(fresh(tmp_path)) == [7]


def test_missing_or_null_counts_are_zero(tmp_path, log):
    write(log, line(usage_cache_creation_input_tokens=..., usage_cache_read_input_tokens=None))
    [reply] = fresh(tmp_path)
    assert (reply.cache_write, reply.cache_read) == (0, 0)


@pytest.mark.parametrize("cwd, project", [
    ("/made/up/parent/demo/", "demo"), ("C:\\made\\demo", "demo"), ("/", "unknown"), ("", "unknown"),
    (None, "unknown"), (..., "unknown"), (5, "unknown"), ("/x/caf\ud800", "caf?"),
])
def test_project_is_the_last_folder_name(tmp_path, log, cwd, project):
    write(log, line(cwd=cwd))
    assert [r.project for r in fresh(tmp_path)] == [project]


def test_missing_session_is_unknown(tmp_path, log):
    write(log, line(sessionId=...))
    assert [r.session for r in fresh(tmp_path)] == ["unknown"]


def test_damaged_utf8_and_huge_lines(tmp_path, log):
    damaged = line(1, out=1).encode().replace(b"TOP", b"\xff\xfe\xc3")
    huge = line(2, T0 + 1, 2, message_content="x" * 5_000_000).encode()
    log.parent.mkdir()
    log.write_bytes(b"\xff\xff\"usage\"\n" + damaged + huge + line(3, T0 + 2, 3).encode())
    assert outputs(fresh(tmp_path)) == [1, 2, 3]


# --- files that change ---

def check(reader, root, expected):
    got = reader.refresh(0)
    assert outputs(got) == expected
    assert got == fresh(root)


def test_half_written_last_line_is_picked_up_later(tmp_path, log):
    second = line(2, T0 + 1, 2)
    write(log, line(1, out=1), second[:-40])
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [1])
    append(log, second[-40:-1])     # complete, but the line end is still missing
    check(reader, tmp_path, [1])
    append(log, "\n" + line(3, T0 + 2, 3))
    check(reader, tmp_path, [1, 2, 3])


def test_only_appended_bytes_are_read(tmp_path, log, monkeypatch):
    write(log, line(1, out=1), line(2, T0 + 1, 2))
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [1, 2])
    parsed, real = [], history_logs._parse
    monkeypatch.setattr(history_logs, "_parse", lambda raw: parsed.append(raw) or real(raw))
    append(log, line(2, T0 + 1, 20) + line(3, T0 + 2, 3))
    assert outputs(reader.refresh(0)) == [1, 20, 3]
    assert len(parsed) == 2
    monkeypatch.setattr(builtins, "open", None)  # nothing changed: no file is opened at all
    assert outputs(reader.refresh(0)) == [1, 20, 3]


def test_shrunk_file_is_read_again(tmp_path, log):
    write(log, line(1, out=1), line(2, T0 + 1, 2))
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [1, 2])
    write(log, line(3, out=3))
    check(reader, tmp_path, [3])


def test_replaced_file_is_read_again(tmp_path, log):
    write(log, line(1, out=1))
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [1])
    os.replace(write(tmp_path / "new.tmp", line(1, out=1), line(4, T0 + 1, 4)), log)  # new inode, longer
    check(reader, tmp_path, [1, 4])


def test_file_rewritten_in_place_is_read_again(tmp_path, log):
    write(log, line(1, out=11))
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [11])
    write(log, line(2, out=22, sessionId="longer-than-before"), line(3, T0 + 1, 33))  # same inode, longer
    check(reader, tmp_path, [22, 33])
    before = log.stat()
    write(log, line(2, out=44, sessionId="longer-than-before"), line(3, T0 + 1, 33))  # same size
    os.utime(log, ns=(before.st_atime_ns, before.st_mtime_ns + 10**9))
    check(reader, tmp_path, [44, 33])


def test_deleted_file_is_forgotten_but_its_copy_stays(tmp_path):
    a = write(tmp_path / "a.jsonl", line(1, out=1), line(2, T0 + 1, 2))
    b = write(tmp_path / "b.jsonl", line(2, T0 + 1, 2, sessionId="s2"))
    reader = LogReader(tmp_path)
    check(reader, tmp_path, [1, 2])
    a.unlink()
    check(reader, tmp_path, [2])
    b.unlink()
    check(reader, tmp_path, [])
    assert reader.error == "no Claude Code logs found"
    write(a, line(5, out=5))
    check(reader, tmp_path, [5])
    assert reader.error is None


def test_files_older_than_the_range_are_not_opened(tmp_path, log, monkeypatch):
    write(log, line())
    os.utime(log, (T0, T0))
    reader = LogReader(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(builtins, "open", None)
        assert reader.refresh(T0 + 1) == []
        assert reader.error is None  # there are logs, only no recent ones
    assert len(reader.refresh(T0)) == 1


# --- folders and errors ---

def test_missing_or_empty_folder(tmp_path):
    for root in (tmp_path / "missing", tmp_path):
        reader = LogReader(root)
        assert reader.refresh(0) == []
        assert reader.error == "no Claude Code logs found"


def test_unreadable_entries_are_skipped(tmp_path, monkeypatch):
    bad = write(tmp_path / "bad.jsonl", line(1))
    write(tmp_path / "good.jsonl", line(2, out=2))
    (tmp_path / "folder.jsonl").mkdir()
    (tmp_path / "dangling.jsonl").symlink_to(tmp_path / "nowhere")
    os.mkfifo(tmp_path / "pipe.jsonl")  # opening it would wait forever
    real = open

    def guarded(path, *a, **kw):
        if str(path) == str(bad):
            raise PermissionError(path)
        return real(path, *a, **kw)

    monkeypatch.setattr(builtins, "open", guarded)
    reader = LogReader(tmp_path)
    assert outputs(reader.refresh(0)) == [2]
    assert reader.error is None
    monkeypatch.setattr(builtins, "open", real)
    assert len(reader.refresh(0)) == 2  # readable again


def test_default_root(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert history_logs.default_root() == tmp_path / "projects" == LogReader().root
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert history_logs.default_root() == Path.home() / ".claude" / "projects"


def test_message_text_and_paths_are_never_kept(tmp_path, log):
    write(log, line(1), line(2, isApiErrorMessage=True), line(3)[:-30])
    reader = LogReader(tmp_path)
    kept = repr(reader.refresh(0)) + repr(reader._files) + repr(reader._merged)
    assert "demo" in kept
    assert SECRET not in kept
    assert "/made/up" not in kept and "parent" not in kept


@pytest.mark.parametrize("cwd, project", [
    ("/Users/alice.smith", "home"), ("/home/alice", "home"), ("/home/alice/", "home"), ("C:\\Users\\Alice", "home"),
    ("/Users/alice/code", "code"), ("/home/alice/work/home", "home"), ("/srv/app", "app"), ("/", "unknown"),
])
def test_home_folder_is_not_named_after_its_user(cwd, project):
    assert history_logs._project(cwd) == project


def test_absurd_token_counts_are_damaged_lines():
    assert history_logs._count(10 ** 400) is None and history_logs._count(10 ** 11) == 10 ** 11


def test_reply_id_is_the_same_in_every_copy_and_reveals_nothing(tmp_path):
    for name in ("mac", "laptop"):
        write(tmp_path / name / "a.jsonl", line())
    [mac], [laptop] = (LogReader(tmp_path / name).refresh(0) for name in ("mac", "laptop"))
    assert mac.id == laptop.id and len(mac.id) == 16 and int(mac.id, 16) >= 0
    assert history_logs.reply_id("a", "b") != history_logs.reply_id("ab", "") != history_logs.reply_id("a", "")
