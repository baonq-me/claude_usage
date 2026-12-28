"""Saved settings: reading, checking, saving, and what wins over them.

Checks: Defaults without a file, round trip, file rights, one step writing, damaged files and
values are ignored and named, settings of a newer version survive, every kind of value, bad
values are never saved, no secrets in the fields. Priority: flag, environment variable, saved
setting, default, and which one the Setup screen is told about. A saved "off" can be turned on
by a flag.
"""
import json
import runpy
import stat

import pytest

import claude_usage
import claude_usage.__main__ as cli
from claude_usage import settings


@pytest.fixture
def file(tmp_path, monkeypatch):
    for f in settings.FIELDS.values():
        monkeypatch.delenv(f.env, raising=False)
    monkeypatch.setenv("CLAUDE_USAGE_SETTINGS", str(tmp_path / "new" / "settings.json"))
    return tmp_path / "new" / "settings.json"


def config():
    return runpy.run_module("claude_usage.config")


def test_no_file_means_defaults(file):
    assert settings.load() == ({}, None)
    c = config()
    assert (c["POLL_INTERVAL_S"], c["MOUSE"], c["SHOW_EMAIL"], c["METHOD"], c["WEB"], c["PORT"], c["MACHINE"]) == (
        300, True, False, "pace", True, 8765, None)
    assert c["UPDATE_CHECK"] is c["UPDATE_AUTO"] is False and not file.parent.exists()


def test_round_trip_private_and_keeps_what_it_does_not_know(file):
    settings.save({"port": "9000", "mouse": False})
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    file.write_text(json.dumps({**json.loads(file.read_text()), "from_the_future": [1]}))
    settings.save({"port": 9001})
    assert json.loads(file.read_text()) == {"port": 9001, "mouse": False, "from_the_future": [1]}
    assert settings.load() == ({"port": 9001, "mouse": False}, None)
    assert [p.name for p in file.parent.iterdir()] == ["settings.json"]


@pytest.mark.parametrize("text", ["", "[]", "{", "null", "\xff", "[" * 100_000, '{"a": "' + "x" * 200_000 + '"}'])
def test_damaged_file_is_ignored_and_replaced(file, text):
    file.parent.mkdir()
    file.write_bytes(text.encode("latin-1"))
    found, problem = settings.load()
    assert found == {} and "can't read the file" in problem and str(file.parent) not in problem
    settings.save({"web": False})
    assert settings.load() == ({"web": False}, None)


def test_bad_values_are_ignored_one_by_one(file):
    file.parent.mkdir()
    file.write_text('{"port": 99999, "mouse": "yes", "method": ["pace"], "interval": 60, "data_dir": ""}')
    found, problem = settings.load()
    assert found == {"interval": 60} and problem == "saved settings ignored: mouse, method, port, data_dir"


@pytest.mark.parametrize("name, value", [
    ("interval", 29), ("interval", 86401), ("interval", True), ("interval", 1.5), ("interval", "1e3"), ("interval", "-60"),
    ("interval", "٣٠٠"), ("port", 0), ("port", 65536), ("port", ""), ("mouse", 1), ("mouse", "true"), ("method", "guess"),
    ("machine", "x" * 61), ("machine", "a\x1b[31m"), ("machine", "this computer"), ("machine", None), ("data_dir", "  ")])
def test_bad_values_are_never_saved(file, name, value):
    with pytest.raises(ValueError):
        settings.save({"web": False, name: value})
    assert not file.exists()


def test_good_values():
    assert settings.clean("port", " 8080 ") == 8080 and settings.clean("machine", " my laptop ") == "my laptop"
    assert settings.clean("machine", "") == "" and settings.clean("data_dir", "~/Sync") == "~/Sync"
    for name, f in settings.FIELDS.items():
        assert settings.clean(name, f.default) == f.default


def test_unwritable_place(tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(OSError):
        settings.save({"web": False}, tmp_path / "file" / "settings.json")


def test_environment_wins_over_saved(file, monkeypatch):
    settings.save({"port": 9000, "method": "odds", "mouse": False, "machine": "mac", "data_dir": "~/a"})
    c = config()
    assert (c["PORT"], c["METHOD"], c["MOUSE"], c["MACHINE"], c["DATA_DIR"].name) == (9000, "odds", False, "mac", "a")
    monkeypatch.setenv("CLAUDE_USAGE_PORT", "9100")
    monkeypatch.setenv("CLAUDE_USAGE_MOUSE", "1")
    c = config()
    assert (c["PORT"], c["MOUSE"], c["METHOD"]) == (9100, True, "odds")


def test_flag_wins_and_setup_learns_what_overrides(monkeypatch):
    for name, value in (("MOUSE", False), ("WEB", False), ("METHOD", "odds")):
        monkeypatch.setattr(cli.config, name, value)
    monkeypatch.setenv("CLAUDE_USAGE_MOUSE", "0")
    monkeypatch.setenv("CLAUDE_USAGE_INTERVAL", "60")
    seen = []
    monkeypatch.setattr(cli, "_console", lambda a: seen.append(a) or 0)
    assert cli.main(["--mouse", "--web", "--method", "pace"]) == 0
    a = seen[0]
    assert a.mouse is a.web is True and a.method == "pace"
    assert a.set_by == {"mouse": "--mouse", "web": "--web", "method": "--method", "interval": "CLAUDE_USAGE_INTERVAL"}


def test_nothing_secret_can_be_saved():
    assert not {n for n in settings.FIELDS if any(w in n for w in ("token", "secret", "code", "name", "address"))}


def test_update_info_and_version():
    from claude_usage.shapes import UpdateInfo
    assert UpdateInfo(claude_usage.__version__).newer is False
    assert claude_usage.__version__.count(".") == 2


def test_version_option_prints_only_the_version(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0 and capsys.readouterr().out == claude_usage.__version__ + "\n"


def test_folder_of_an_unknown_user_never_stops_the_start(file, monkeypatch, capsys):
    with pytest.raises(ValueError, match="unknown user"):
        settings.save({"data_dir": "~no-such-user-here/usage"})
    file.parent.mkdir()
    file.write_text('{"data_dir": "~no-such-user-here/usage"}')
    assert config()["DATA_DIR"].name == ".claude_usage" and "data_dir" in config()["SETTINGS_PROBLEM"]
    monkeypatch.setenv("CLAUDE_USAGE_DATA_DIR", "~no-such-user-here/usage")
    assert config()["DATA_DIR"].name == ".claude_usage" and "CLAUDE_USAGE_DATA_DIR" in config()["SETTINGS_PROBLEM"]
    with pytest.raises(SystemExit):
        cli.main(["export", "--data-dir", "~no-such-user-here/x"])
    assert "Traceback" not in capsys.readouterr().err


def test_machine_name_is_tidied_like_in_exports():
    assert settings.clean("machine", "my   laptop") == "my laptop"
    with pytest.raises(ValueError):
        settings.clean("machine", "this  computer")


def test_linked_settings_file_stays_a_link(file, tmp_path):
    (tmp_path / "dotfiles").mkdir()
    file.parent.mkdir()
    file.symlink_to(tmp_path / "dotfiles" / "usage.json")
    settings.save({"web": False})
    assert file.is_symlink() and settings.load() == ({"web": False}, None)
