"""The data folder: exporting this computer's replies and reading other machines' files.

Checks: Machine names (chosen, bad, the default that names nobody), `export` content, name,
rights and place, one file per machine that is only extended, large exports split, unreadable ones left alone, nothing to export,
`--weeks`. The folder: missing, new, changed, removed, refused and unreadable files, other
file types. Uploads: kept once, not kept when all is known, refused, unsaveable. Export and
import again changes no total. The command line for `export` needs no sign-in.
"""
import csv
import dataclasses
import datetime as dt
import os
import runpy
import stat
from pathlib import Path

import pytest

import claude_usage.__main__ as cli
from claude_usage import config, imports, merge, report
from claude_usage.shapes import LOCAL, Reply

NOW = dt.datetime(2026, 12, 28, 15, 0).timestamp()


def replies(n=5, machine=LOCAL, first=0, **kw):
    return [Reply(NOW - 3600 * (i + 1), "claude-opus-5-5", f"s{i}", "demo", 1, 10, 3, 4, id=f"{i:016x}", machine=machine, **kw)
            for i in range(first, first + n)]


class Reader:
    error = None

    def __init__(self, found):
        self.found = found

    def refresh(self, since):
        return [r for r in self.found if r.at >= since]


def export(folder, found, name="laptop", **kw):
    return imports.export(folder, name, reader=Reader(found), now=NOW, **kw)


def ids(found):
    return sorted(int(r.id, 16) for r in found)


# --- names -----------------------------------------------------------------------------------------

def test_default_name_is_stable_and_names_nobody(monkeypatch):
    name = imports.machine_name()
    assert name == imports.machine_name() and name.startswith("machine-") and len(name) == 14
    monkeypatch.setattr(imports.sys, "platform", "other")   # no /etc/machine-id either
    monkeypatch.setattr(imports.Path, "read_text", lambda *a: "")
    monkeypatch.setattr(imports.uuid, "getnode", lambda: 0x001122334455)
    name = imports.machine_name()
    assert name == imports.machine_name() and name.startswith("machine-") and len(name) == 14
    monkeypatch.setattr(imports.uuid, "getnode", lambda: 1 << 40)  # no hardware address: a random number
    monkeypatch.setattr(imports.socket, "gethostname", lambda: "Alex-Mac")
    assert imports.machine_name() != name and "lex" not in imports.machine_name()


@pytest.mark.parametrize("bad", ["x" * 61, "a\x1b[31m", LOCAL, " \t "])
def test_bad_names(bad):
    with pytest.raises(ValueError):
        imports.machine_name(bad)


def test_chosen_name_is_tidied():
    assert imports.machine_name("  my   laptop ") == "my laptop"


# --- export ----------------------------------------------------------------------------------------

def test_export_writes_a_private_file_with_every_reply(tmp_path):
    path, count = export(tmp_path / "new" / "data", replies(), "my laptop/2")
    assert path == tmp_path / "new" / "data" / f"claude-usage_{imports._file_part('my laptop/2')}.csv" and count == 5
    assert path.name.startswith("claude-usage_my-laptop-2-")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    rows = list(csv.DictReader(open(path, newline="")))
    assert {r["machine"] for r in rows} == {"my laptop/2"} and len(rows) == 5
    assert os.listdir(path.parent) == [path.name]  # no temporary file left


def test_second_export_never_loses_rows(tmp_path):
    export(tmp_path, replies(5))
    path, count = export(tmp_path, replies(3, first=4))
    assert count == 7 and ids(merge.parse(path.read_bytes(), "").replies) == list(range(7))


def test_export_of_some_weeks(tmp_path):
    old = Reply(NOW - 30 * 86400, "claude-opus-5-5", "s", "demo", id="f" * 16)
    assert export(tmp_path / "a", replies() + [old], weeks=2)[1] == 5
    assert export(tmp_path / "b", replies() + [old])[1] == 6


def test_nothing_to_export(tmp_path):
    with pytest.raises(ValueError, match="no replies"):
        export(tmp_path / "x", [])
    assert not (tmp_path / "x").exists()


def test_names_that_look_alike_get_their_own_files(tmp_path):
    assert len({export(tmp_path, replies(1), n)[0] for n in ("my laptop", "my-laptop", "my/laptop", "Bảo", "机器")}) == 5


def test_large_export_is_split_and_reads_back(tmp_path, monkeypatch):
    monkeypatch.setattr(merge, "MAX_BYTES", 3000)
    assert export(tmp_path, replies(100))[1] == 100
    path, count = export(tmp_path, replies(3, first=100))   # the logs are gone, the files keep everything
    assert count == 103 and len(list(tmp_path.iterdir())) > 3
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    assert f.problems == [] and ids(f.replies) == list(range(103))


def test_unreadable_earlier_export_is_left_alone(tmp_path):
    path, _ = export(tmp_path, replies(3))
    path.write_text("something else")
    with pytest.raises(ValueError, match="Move it away"):
        export(tmp_path, replies(3))
    assert path.read_text() == "something else"


def test_odd_folder_names_survive_an_export(tmp_path):
    odd = imports.history_logs._project("/work/line\nbreak\t" + "x" * 500)
    path, _ = export(tmp_path, [Reply(NOW - 60, "m", "s", odd, id="a" * 16)])
    parsed = merge.parse(path.read_bytes(), "")
    assert parsed.unreadable == 0 and parsed.replies[0].project == odd and "\n" not in odd


# --- folder ----------------------------------------------------------------------------------------

def test_missing_folder_is_empty(tmp_path):
    f = imports.Folder(tmp_path / "none", "mac")
    f.refresh()
    assert f.replies == [] and f.problems == [] and not (tmp_path / "none").exists()


def test_folder_follows_its_files(tmp_path):
    f = imports.Folder(tmp_path, "mac")
    path, _ = export(tmp_path, replies(3))
    (tmp_path / "notes.txt").write_text("not mine")
    f.refresh()
    first = f.replies
    assert ids(first) == [0, 1, 2] and {r.machine for r in first} == {"laptop"}
    f.refresh()
    assert f.replies is first                       # nothing changed, nothing read
    export(tmp_path, replies(5))
    f.refresh()
    assert ids(f.replies) == [0, 1, 2, 3, 4]
    path.unlink()
    f.refresh()
    assert f.replies == []


def test_own_export_in_the_folder_counts_as_this_computer(tmp_path):
    export(tmp_path, replies(3), "mac")
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    assert {r.machine for r in f.replies} == {LOCAL}


def test_bad_files_are_reported_and_the_rest_still_counts(tmp_path):
    export(tmp_path, replies(2))
    (tmp_path / "weekly.csv").write_text(report.weekly_csv(report.build([], NOW, 1)))
    (tmp_path / "secret.csv").write_text("x")
    (tmp_path / "secret.csv").chmod(0)
    (tmp_path / "folder.csv").mkdir()
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    assert ids(f.replies) == [0, 1]
    assert [p.name for p in f.problems] == ["secret.csv", "weekly.csv"] and "replies.csv" in f.problems[1].error


def test_one_broken_link_never_hides_the_rest(tmp_path):
    export(tmp_path, replies(4))
    (tmp_path / "loop.csv").symlink_to("loop.csv")
    (tmp_path / "gone.csv").symlink_to("nowhere.csv")
    (tmp_path / "._claude-usage_laptop.csv").write_bytes(b"\x00\x05\x16\x07")
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    assert ids(f.replies) == [0, 1, 2, 3] and [p.name for p in f.problems] == ["gone.csv", "loop.csv"]


def test_unreadable_file_is_tried_again(tmp_path):
    path, _ = export(tmp_path, replies(4))
    path.chmod(0)
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    assert f.replies == [] and f.problems[0].error == "can't read this file"
    path.chmod(0o600)
    f.refresh()
    assert ids(f.replies) == [0, 1, 2, 3] and f.problems == []


def test_data_folder_that_is_a_file_is_reported(tmp_path):
    (tmp_path / "file").write_text("")
    f = imports.Folder(tmp_path / "file", "mac")
    f.refresh()
    assert [p.name for p in f.problems] == ["data folder"]


# --- uploads ---------------------------------------------------------------------------------------

def upload(found, name="laptop"):
    return report.rows_csv(found, name).encode()


def test_upload_is_kept_once(tmp_path):
    f = imports.Folder(tmp_path / "data", "mac")
    r = f.add("replies.csv", upload(replies(5)), known={f"{0:016x}"})
    assert (r.name, r.rows, r.new, r.known, r.error) == ("laptop", 5, 4, 1, None)
    f.refresh()
    assert ids(f.replies) == [0, 1, 2, 3, 4]
    again = f.add("replies.csv", upload(replies(5)), known={r.id for r in f.replies})
    assert (again.new, again.known) == (0, 5) and len(os.listdir(tmp_path / "data")) == 1
    [saved] = (tmp_path / "data").iterdir()
    assert saved.name.startswith("import_laptop_") and stat.S_IMODE(saved.stat().st_mode) == 0o600


def test_upload_known_only_from_the_logs_is_kept(tmp_path):
    f = imports.Folder(tmp_path, "mac")
    r = f.add("replies.csv", upload(replies(3)), known={r.id for r in replies(3)})
    f.refresh()
    assert (r.new, r.known) == (0, 3) and len(f.replies) == 3    # still there once the logs are deleted


def test_upload_with_fuller_counts_is_kept_and_only_what_is_missing(tmp_path):
    f = imports.Folder(tmp_path, "mac")
    f.add("a.csv", upload(replies(5)), known=set())
    f.refresh()
    full = [dataclasses.replace(r, output=1000) if i == 2 else r for i, r in enumerate(replies(6))]
    f.add("b.csv", upload(full), known=set())
    f.refresh()
    assert sum(r.output for r in f.replies) == 5 * 10 + 1000
    assert sorted(p.read_text().count("\n") - 1 for p in tmp_path.iterdir()) == [2, 5]


def test_upload_that_grows_when_saved_is_split(tmp_path, monkeypatch):
    data = upload(replies(60)).replace(b"\r\n", b"\n")
    monkeypatch.setattr(merge, "MAX_BYTES", len(data))
    f = imports.Folder(tmp_path, "mac")
    assert f.add("a.csv", data, known=set()).new == 60
    f.refresh()
    assert f.problems == [] and len(f.replies) == 60


def test_upload_name_cannot_leave_the_folder(tmp_path):
    f = imports.Folder(tmp_path / "data", "mac")
    f.add("../../evil.csv", upload(replies(1), "../../../evil"), known=set())
    assert [p.parent.name for p in tmp_path.rglob("*.csv")] == ["data"]


def test_refused_upload_is_not_kept(tmp_path):
    r = imports.Folder(tmp_path / "data", "mac").add("photo.csv", b"\x89PNG\r\n\x00", known=set())
    assert r.error and r.name == "photo.csv" and not (tmp_path / "data").exists()


def test_unsaveable_upload_says_so(tmp_path):
    (tmp_path / "file").write_text("")
    r = imports.Folder(tmp_path / "file", "mac").add("replies.csv", upload(replies(1)), known=set())
    assert "can't save" in r.error and str(tmp_path) not in r.error


def test_export_and_import_again_changes_no_total(tmp_path):
    local = [Reply(NOW - 86400 * d - 1, "claude-fable-5", f"s{d % 7}", "demo", 1, d, 3, 4, id=f"{d:016x}") for d in range(1, 60)]
    export(tmp_path, local, "mac")
    export(tmp_path, local, "copy of mac")          # a synced ~/.claude on another machine
    f = imports.Folder(tmp_path, "mac")
    f.refresh()
    both = merge.combine(local, f.replies)
    assert report.build(both, NOW, 8) == report.build(local, NOW, 8)


# --- command line ----------------------------------------------------------------------------------

def test_export_command_needs_no_sign_in(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: pytest.fail("no sign-in for export"))
    monkeypatch.setattr(imports.history_logs, "LogReader", lambda: Reader(replies(3)))
    assert cli.main(["export", "--machine", "laptop", "--data-dir", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "3 replies as 'laptop'" in out and str(tmp_path / "out") in out


def test_export_out_is_the_same_as_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(imports.history_logs, "LogReader", lambda: Reader(replies(3)))
    assert cli.main(["export", "--machine", "laptop", "--out", str(tmp_path / "x")]) == 0
    assert (tmp_path / "x" / "claude-usage_laptop.csv").exists()


def test_export_command_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(imports.history_logs, "LogReader", lambda: Reader([]))
    assert cli.main(["export", "--data-dir", str(tmp_path)]) == 1
    for bad in (["export", "--machine", "\x1b"], ["export", "--weeks", "0"], ["export", "--once"]):
        with pytest.raises(SystemExit):
            cli.main(bad)
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(imports.history_logs, "LogReader", lambda: Reader(replies(1)))
    assert cli.main(["export", "--data-dir", str(tmp_path / "file")]) == 1
    assert "Traceback" not in capsys.readouterr().err


def test_default_folder(monkeypatch):
    monkeypatch.delenv("CLAUDE_USAGE_DATA_DIR", raising=False)
    assert runpy.run_module("claude_usage.config")["DATA_DIR"] == Path.home() / ".claude_usage"
    monkeypatch.setenv("CLAUDE_USAGE_DATA_DIR", "~/Sync/usage")
    assert runpy.run_module("claude_usage.config")["DATA_DIR"] == Path.home() / "Sync" / "usage"
