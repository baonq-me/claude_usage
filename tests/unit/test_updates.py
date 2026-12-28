"""Updates: versions, the state file, when to check, what GitHub may send, and refused downloads.

Checks: Only final versions; prereleases, drafts and odd tags are refused. State file: rights,
one step, damaged or hostile content, a folder that can't be written. A check is due daily, an
hour after a failure, and after the clock was set back. Errors are short and never the server's
text; hostile notes become plain lines. Every refused wheel (digest, name, version, host,
redirects, size) leaves the installation alone. How the copy was installed; a failed version is
not tried again by itself; the lock; Ctrl-C waits; one short attempt at start; restart marker.
"""
import hashlib
import io
import json
import os
import signal
import stat
import sys
import time
import zipfile

import pytest
import requests

from claude_usage import config, net, updates
from claude_usage.shapes import DAY, HOUR, UpdateInfo

NOW = 1_800_000_000.0
API = "https://api.github.com/repos/baonq-me/claude_usage/releases"
SITE = "https://github.com/baonq-me/claude_usage/releases/download"
NEWER = UpdateInfo("1.0.0", latest="1.1.0", newer=True)


def url(version):
    return f"{SITE}/v{version}/claude_usage-{version}-py3-none-any.whl"


def wheel(version, name="claude_usage", folder=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(f"{folder or 'claude_usage-' + version}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nx")
    return out.getvalue()


def release(version="1.1.0", data=b"", **changes):
    asset = {"name": f"claude_usage-{version}-py3-none-any.whl", "browser_download_url": url(version),
             "digest": "sha256:" + hashlib.sha256(data).hexdigest(), "size": len(data)}
    return {"tag_name": f"v{version}", "draft": False, "prerelease": False, "body": "Better", "assets": [asset], **changes}


def answer(status=200, body=b"", headers=None):
    r = requests.Response()
    r.status_code, r._content = status, body if isinstance(body, bytes) else json.dumps(body).encode()
    r.headers.update(headers or {})
    return r


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    """A folder of its own, version 1.0.0, and no way to run a real pip."""
    monkeypatch.setenv("CLAUDE_USAGE_SETTINGS", str(tmp_path / "own" / "settings.json"))
    monkeypatch.delenv(updates.MARK, raising=False)
    monkeypatch.setattr(updates, "__version__", "1.0.0")
    monkeypatch.setattr(updates, "_unsaved", None)
    monkeypatch.setattr(updates, "_was_restarted", False)
    monkeypatch.setattr(config, "RELEASES_URL", API)
    monkeypatch.setattr(updates, "_run", lambda *a, **k: pytest.fail("a program was started"))
    return tmp_path / "own" / "update.json"


@pytest.fixture
def web(monkeypatch):
    """Answers by address; the list `asked` has every request."""
    pages, asked = {}, []

    def get(address, **options):
        asked.append((address, options))
        found = pages.get(address, answer(404))
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr(net.requests, "get", get)
    pages["asked"] = asked
    return pages


@pytest.fixture
def machine(monkeypatch, web):
    """An installation that pip can change: `ran` has the calls, `broken` the versions that don't work."""
    class Fake:
        version, ran, broken, pip_fails, pip_config, on_pip = "1.0.0", [], set(), set(), "", staticmethod(lambda: None)
    fake = Fake()
    fake.ran = []

    def run(args, wait, folder, lock=None):
        fake.ran.append(args)
        if "--version" in args:
            return (1, "") if fake.version in fake.broken else (0, fake.version + "\n")
        if "config" in args:
            return 0, fake.pip_config
        fake.on_pip()
        target = os.path.basename(args[-1]).split("-")[1]
        assert os.path.exists(args[-1]) and os.path.dirname(args[-1]) == str(folder)
        if target in fake.pip_fails:
            return 1, "ERROR"
        fake.version = target
        return 0, ""
    monkeypatch.setattr(updates, "_run", run)
    monkeypatch.setattr(updates, "kind", lambda: "package")
    for v in ("1.0.0", "1.1.0"):
        web[url(v)] = answer(body=wheel(v))
        web[f"{API}/tags/v{v}"] = answer(body=release(v, wheel(v)))
    web[f"{API}/latest"] = web[f"{API}/tags/v1.1.0"]
    return fake


def pip_runs(machine):
    return [a for a in machine.ran if "install" in a]


# --- versions and checks ---

@pytest.mark.parametrize("text", ["1.0", "1.0.0.0", "01.0.0", "1.0.0\n", "1.0.0rc1", "v1.0.0", "", None, 1, "١.0.0", "1.0.-1", "1.0.9999999"])
def test_not_a_final_version(text):
    assert updates._parts(text) is None and not updates._is_newer(text)


def test_newer_compares_numbers():
    assert updates._is_newer("1.0.10") and updates._is_newer("2.0.0")
    assert not updates._is_newer("1.0.0") and not updates._is_newer("0.9.9")


def test_good_check(web, state):
    web[f"{API}/latest"] = answer(body=release(body="## New\r\n\r\n- faster"))
    info = updates.check(NOW)
    assert (info.current, info.latest, info.newer, info.checked_at, info.error) == ("1.0.0", "1.1.0", True, NOW, None)
    assert info.notes == ("## New", "", "- faster") and updates.known(NOW) == info
    assert stat.S_IMODE(state.stat().st_mode) == 0o600 and [p.name for p in state.parent.iterdir()] == ["update.json"]
    (address, options), = web["asked"]
    assert options["headers"] == {"Accept": "application/vnd.github+json", "User-Agent": "claude_usage", "Accept-Encoding": "identity"}
    assert options["allow_redirects"] is False and callable(options["auth"])


@pytest.mark.parametrize("reply, error", [
    (answer(404), "no release yet"), (answer(403, b"<b>secret"), "rate limit"), (answer(429), "rate limit"),
    (answer(500, b"<b>secret"), "HTTP 500"), (answer(301, headers={"Location": "https://evil.example"}), "HTTP 301"),
    (answer(body=b"<b>secret"), "can't be read"), (answer(body=b"[" * 100_000), "can't be read"), (answer(body=[]), "can't be read"),
    (requests.ConnectionError("secret"), "can't be reached"), (RuntimeError("secret"), "can't be reached"),
    *((answer(body=release(**c)), "not a final version") for c in (
        {"prerelease": True}, {"draft": True}, {"draft": None}, {"tag_name": "1.1.0"}, {"tag_name": "v1.1.0-rc1"},
        {"tag_name": "vv1.1.0"}, {"tag_name": ["v1.1.0"]}, {"tag_name": "v1.1.0\n"}))])
def test_failed_check(web, reply, error):
    web[f"{API}/latest"] = reply
    info = updates.check(NOW)
    assert error in info.error and "secret" not in info.error and not info.newer and info.checked_at is None
    assert not updates.due(info, NOW + HOUR - 1) and updates.due(info, NOW + HOUR + 1)


def test_failed_check_keeps_what_was_known(web):
    web[f"{API}/latest"] = answer(body=release())
    updates.check(NOW)
    web[f"{API}/latest"] = answer(500)
    info = updates.check(NOW + DAY)
    assert info.error and info.newer and info.checked_at == NOW
    web[f"{API}/latest"] = answer(404)      # withdrawn
    assert updates.check(NOW + 2 * DAY).latest is None


def test_due_daily_and_clock_set_back(web):
    assert updates.due(updates.known(NOW), NOW)
    web[f"{API}/latest"] = answer(body=release())
    info = updates.check(NOW)
    assert not updates.due(info, NOW + DAY - 1) and updates.due(info, NOW + DAY)
    assert updates.due(info, NOW - 5)
    web[f"{API}/latest"] = answer(500)
    assert updates.due(updates.check(NOW), NOW - 5)


def test_hostile_notes(web):
    body = "\x1b[31mred\x1b]0;t\x07\n\u202eabc\u200b\ud800\x00\x9b2J\n" + "x" * 1000 + "\n" * 500 + "end"
    web[f"{API}/latest"] = answer(body=release(body=body))
    notes = updates.check(NOW).notes
    assert len(notes) == 200 and max(map(len, notes)) == 300 and all(n.isprintable() for n in notes)
    assert notes[0].startswith("red") and notes[1].startswith("abc")
    web[f"{API}/latest"] = answer(body=release(body={"a": 1}))
    assert updates.check(NOW).notes == ()


# --- the state file ---

@pytest.mark.parametrize("text", ["", "[]", "{", "null", "\xff", "[" * 100_000, '{"latest": "' + "x" * 600_000 + '"}',
                                  '{"latest": "9.9", "checked_at": NaN, "failed_at": 1e999, "notes": 5, "error": []}',
                                  '{"checked_at": true, "failed_at": "1", "latest": ["1.1.0"], "bad_version": {}}',
                                  '{"checked_at": 1' + "0" * 400 + "}"])
def test_damaged_state_is_ignored(state, web, text):
    state.parent.mkdir()
    state.write_bytes(text.encode("latin-1"))
    info = updates.known(NOW)
    assert (info.latest, info.checked_at, info.notes, info.newer, info.error) == (None, None, (), False, None)
    assert updates.due(info, NOW)
    web[f"{API}/latest"] = answer(body=release())
    updates.check(NOW)
    assert updates.known(NOW).latest == "1.1.0"


def test_hostile_state_is_cleaned(state):
    state.parent.mkdir()
    state.write_text(json.dumps({"latest": "0.9.0", "newer": True, "notes": ["\x1b[2Ja\u202e", 5] * 300, "error": "\x1b[2Jbad"}))
    info = updates.known(NOW)
    assert not info.newer and info.notes[0] == "a" and len(info.notes) <= 200 and info.error == "bad"


def test_state_that_cannot_be_written_still_waits(state, web):
    state.parent.write_text("a file, not a folder")
    info = updates.check(NOW)
    assert info.error and not updates.due(info, NOW + 60)


# --- how it was installed ---

class Dist:
    def __init__(self, place, direct=None):
        self.place, self.direct = place, direct

    def read_text(self, _):
        return self.direct

    def locate_file(self, name):
        return self.place / name


def test_kind(monkeypatch, tmp_path):
    assert updates.kind() == "git"      # this repo, or a worktree of it
    folder = tmp_path / "lib" / "claude_usage"
    folder.mkdir(parents=True)
    monkeypatch.setattr(updates, "__file__", str(folder / "updates.py"))
    monkeypatch.setattr(updates.sys, "base_prefix", "elsewhere")     # as in a virtual environment
    found = []
    monkeypatch.setattr(updates.importlib.metadata, "distributions", lambda name: found)
    assert updates.kind() == "other"
    found[:] = [Dist(tmp_path / "elsewhere")]
    assert updates.kind() == "other"
    found[:] = [Dist(tmp_path / "elsewhere", '{"dir_info": {"editable": true}}')]
    assert updates.kind() == "git"
    found[:] = [Dist(tmp_path / "lib", '{"url": "file:///x.whl", "archive_info": {}}')]
    assert updates.kind() == "package"
    with monkeypatch.context() as m:
        m.setattr(updates.site, "getusersitepackages", lambda: str(tmp_path / "lib"))
        assert updates.kind() == "other"
    with monkeypatch.context() as m:
        m.setattr(updates.importlib.util, "find_spec", lambda name: None)
        assert updates.kind() == "other"
    with monkeypatch.context() as m:
        m.setattr(updates.os, "access", lambda *a: False)
        assert updates.kind() == "other"
    (tmp_path / "EXTERNALLY-MANAGED").write_text("")
    with monkeypatch.context() as m:
        m.setattr(updates.sys, "base_prefix", sys.prefix)
        m.setattr(updates.sysconfig, "get_path", lambda name: str(tmp_path))
        assert updates.kind() == "other"
    found[:] = [Dist(tmp_path / "lib", "[]")]
    assert updates.kind() == "other"
    (folder.parent / ".git").write_text("gitdir: elsewhere")
    assert updates.kind() == "git"


# --- installing ---

def test_good_install(machine, capsys):
    assert updates.install(NEWER, NOW) == "1.1.0" and machine.version == "1.1.0"
    assert capsys.readouterr().out == "Updating 1.0.0 -> 1.1.0 … done\n"
    (args,) = pip_runs(machine)
    assert args[:-1] == ["-m", "pip", "install", "--no-input", "--disable-pip-version-check", "--no-cache-dir"]
    assert not os.path.exists(args[-1])


@pytest.mark.parametrize("latest", ["1.0.0", "0.9.0", None, "1.1", "../1.1.0"])
def test_never_same_older_or_odd(machine, latest):
    with pytest.raises(updates.UpdateError):
        updates.install(UpdateInfo("0.1.0", latest=latest, newer=True), NOW, lambda *a, **k: None)
    assert machine.ran == []


@pytest.mark.parametrize("how", ["git", "other"])
def test_only_a_package_is_changed(machine, monkeypatch, how):
    monkeypatch.setattr(updates, "kind", lambda: how)
    with pytest.raises(updates.UpdateError):
        updates.install(NEWER, NOW, lambda *a, **k: None)
    assert updates.at_start(NOW, True) is None and machine.ran == []


def asset(**changes):
    r = release("1.1.0", wheel("1.1.0"))
    r["assets"][0].update(changes)
    return {f"{API}/tags/v1.1.0": answer(body=r)}


def redirect(to):
    return {url("1.1.0"): answer(302, headers={"Location": to} if to else {})}


def other_wheel(data):
    return {url("1.1.0"): answer(body=data), f"{API}/tags/v1.1.0": answer(body=release("1.1.0", data))}


@pytest.mark.parametrize("pages, error", [
    (asset(digest="sha256:" + "0" * 64), "doesn't match"), (asset(digest=None), "no SHA-256"), (asset(digest="md5:1"), "no SHA-256"),
    (asset(name="claude_usage-1.1.0.tar.gz"), "has no"), (asset(size=10**6), "cut off"),
    ({f"{API}/tags/v1.1.0": answer(body=release(assets=None))}, "has no"),
    ({f"{API}/tags/v1.1.0": answer(body=release("1.2.0"))}, "another release"),
    ({f"{API}/tags/v1.1.0": answer(body=release(prerelease=True))}, "final version"),
    ({f"{API}/tags/v1.1.0": answer(404)}, "1.1.0 is gone"),
    *((asset(browser_download_url=u), "another site") for u in (
        url("1.1.0").replace("github.com", "evil.example"), url("1.1.0").replace("https", "http"),
        url("1.1.0").replace("baonq-me", "someone"), url("1.1.0") + "?a=1", url("1.0.0"), None)),
    *((redirect(u), "another site") for u in (
        "https://evil.example/a", "http://github.com/a", "https://github.com.evil.example/a", "https://evilgithubusercontent.com/a",
        "https://github.com@evil.example/a", "https://github.com:8443/a", "https://evil.example\\@github.com/a",
        "//evil.example/a", "file:///etc/passwd", "https://[::1/a")),
    (redirect(url("1.1.0")), "too many redirects"),
    (other_wheel(wheel("1.2.0")), "is not claude_usage 1.1.0"), (other_wheel(b"no zip"), "is not claude_usage 1.1.0"),
    (other_wheel(wheel("1.1.0", name="other")), "is not claude_usage 1.1.0"),
    (other_wheel(wheel("1.2.0", folder="claude_usage-1.1.0")), "is not claude_usage 1.1.0"),
    ({url("1.1.0"): answer(body=b"x" * (updates.WHEEL_MAX + 1))}, "too large"),
    ({url("1.0.0"): answer(500)}, "1.0.0 couldn't be put back if needed, so nothing was changed"),
])
def test_refused_downloads_change_nothing(machine, web, pages, error):
    web.update(pages)
    with pytest.raises(updates.UpdateError, match=error):
        updates.install(NEWER, NOW, lambda *a, **k: None)
    assert machine.version == "1.0.0" and pip_runs(machine) == []


def test_redirect_to_githubs_file_host(machine, web):
    signed = "https://release-assets.githubusercontent.com/a?sig=x%2B"
    web.update({**redirect("/baonq-me/next"), "https://github.com/baonq-me/next": answer(302, headers={"Location": signed}),
                signed: answer(body=wheel("1.1.0"))})
    assert updates.install(NEWER, NOW, lambda *a, **k: None) == "1.1.0"


@pytest.mark.parametrize("address", ["http://example.com/repos/a/b/releases", "https://x/y", "ftp://127.0.0.1/repos/a/b/releases"])
def test_odd_releases_address(monkeypatch, address):
    monkeypatch.setattr(config, "RELEASES_URL", address)
    with pytest.raises(updates.UpdateError):
        updates._wheel_url("1.1.0")


@pytest.mark.parametrize("setup, message", [
    ({"broken": {"1.1.0"}}, "1.1.0 didn't start, 1.0.0 was put back"),
    ({"pip_fails": {"1.1.0"}}, "1.1.0 couldn't be installed, 1.0.0 was put back"),
    ({"broken": {"1.1.0"}, "pip_fails": {"1.0.0"}}, f"-m pip install --force-reinstall --no-deps {url('1.0.0')}")])
def test_put_back_and_remembered(machine, web, capsys, setup, message):
    vars(machine).update(setup)
    with pytest.raises(updates.UpdateError) as e:
        updates.install(NEWER, NOW)
    assert message in str(e.value) and pip_runs(machine)[-1][-3:-1] == ["--force-reinstall", "--no-deps"]
    machine.version, machine.ran = "1.0.0", []
    updates.check(NOW)
    assert updates.at_start(NOW + 60, True) is None and updates.at_start(NOW + 3 * DAY, True) is None and machine.ran == []
    vars(machine).update(broken=set(), pip_fails=set())
    assert updates.install(NEWER, NOW) == "1.1.0"       # the command may try again


def test_a_newer_version_is_tried_after_a_bad_one(machine, web):
    updates._save(bad_version="1.1.0", checked_at=NOW, latest="1.1.0")
    web[f"{API}/latest"] = web[f"{API}/tags/v1.2.0"] = answer(body=release("1.2.0", wheel("1.2.0")))
    web[url("1.2.0")] = answer(body=wheel("1.2.0"))
    assert updates.at_start(NOW + 60, True, lambda *a, **k: None) is None
    assert updates.at_start(NOW + DAY, True, lambda *a, **k: None) == "1.2.0"


def test_installed_copy_is_not_the_running_one(machine):
    machine.version = "0.5.0"
    with pytest.raises(updates.UpdateError, match="nothing was changed"):
        updates.install(NEWER, NOW, lambda *a, **k: None)
    machine.version = "1.1.0"   # another program updated it a moment ago
    assert updates.install(NEWER, NOW, lambda *a, **k: None) == "1.1.0" and pip_runs(machine) == []


def test_lock(machine, state):
    state.parent.mkdir()
    (state.parent / "update.lock").write_text("left by a program that was killed")
    with updates._lock():
        with pytest.raises(updates.UpdateError, match="another claude_usage"):
            updates.install(NEWER, NOW, lambda *a, **k: None)
    assert machine.ran == [] and updates.install(NEWER, NOW, lambda *a, **k: None) == "1.1.0"


@pytest.mark.parametrize("broken, left", [(set(), "1.1.0"), ({"1.1.0"}, "1.0.0")])
def test_ctrl_c_waits_until_the_install_is_whole(machine, broken, left):
    machine.broken, machine.on_pip = broken, lambda: signal.raise_signal(signal.SIGINT)
    # a test run started in the background has Ctrl-C ignored
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            updates.install(NEWER, NOW, lambda *a, **k: None)
        assert machine.version == left and signal.getsignal(signal.SIGINT) is signal.default_int_handler
    finally:
        signal.signal(signal.SIGINT, before)
    assert updates._load().get("bad_version") == ("1.1.0" if broken else None)


# --- at start ---

def test_at_start(machine, web, capsys):
    assert updates.at_start(NOW, False) is None and web["asked"] == []
    assert updates.at_start(NOW, True) == "1.1.0"
    assert capsys.readouterr().out == "Updating 1.0.0 -> 1.1.0 … done\n"


def test_at_start_nothing_new(machine, web, capsys):
    web[f"{API}/latest"] = answer(body=release("1.0.0"))
    assert updates.at_start(NOW, True) is None and updates.at_start(NOW + 60, True) is None
    assert len(web["asked"]) == 1 and capsys.readouterr().out == ""


def test_at_start_one_line_and_an_hour_of_rest(machine, web, capsys):
    web[url("1.1.0")] = answer(503)
    assert updates.at_start(NOW, True) is None
    assert capsys.readouterr().out == "Updating 1.0.0 -> 1.1.0 … not done: the download failed with HTTP 503\n"
    asked = len(web["asked"])
    assert updates.at_start(NOW + 60, True) is None and len(web["asked"]) == asked
    web[url("1.1.0")] = answer(body=wheel("1.1.0"))
    assert updates.at_start(NOW + HOUR, True) == "1.1.0"


def test_no_network_makes_one_short_attempt(machine, web, capsys):
    web[f"{API}/latest"] = requests.ConnectTimeout("x")
    assert updates.at_start(NOW, True) is None and len(web["asked"]) == 1
    assert capsys.readouterr().out == "No update check: GitHub can't be reached\n"


def test_a_hanging_name_lookup_does_not_delay_the_start(machine, monkeypatch):
    monkeypatch.setattr(updates, "START_WAIT_S", 0.2)
    monkeypatch.setattr(net.requests, "get", lambda *a, **k: time.sleep(2))
    begin = time.monotonic()
    assert updates.at_start(NOW, True, lambda *a, **k: None) is None and time.monotonic() - begin < 1


def test_closed_output_does_not_stop_the_update(machine):
    def say(*_, **__):
        raise BrokenPipeError
    assert updates.at_start(NOW, True, say) == "1.1.0"


# --- starting again ---

def test_restart_and_marker(machine, web, monkeypatch):
    seen = []
    monkeypatch.setattr(updates.os, "execv", lambda *a: seen.append(a))
    monkeypatch.setenv(updates.MARK, "")    # so that the test cleans up
    updates.restart(["--once", "--port", "1"])
    (program, args), = seen
    assert program == args[0] == sys.executable and args[2:] == ["-m", "claude_usage", "--once", "--port", "1"]
    assert updates.at_start(NOW, True) is None and web["asked"] == []
    assert updates.restarted() == "1.0.0" and updates.restarted() is None and updates.MARK not in os.environ
    assert updates.at_start(NOW, True) is None and web["asked"] == []


def test_restart_fails_or_marker_is_odd(monkeypatch):
    def execv(*_):
        raise OSError
    monkeypatch.setattr(updates.os, "execv", execv)
    monkeypatch.setenv(updates.MARK, "")
    with pytest.raises(updates.UpdateError, match="start the program again"):
        updates.restart([])
    assert updates.MARK not in os.environ
    monkeypatch.setenv(updates.MARK, "\x1b[2J")
    assert updates.restarted() is None


# --- pip's own settings, and what is tried again ---

@pytest.mark.parametrize("line", ["global.target='/x'", "install.prefix='/x'", ":env:.python='/x'", "user.root='/'"])
def test_pip_set_up_for_another_place_changes_nothing(machine, line):
    machine.pip_config = f"global.index-url='https://example.org/target='\n{line}\n"
    with pytest.raises(updates.UpdateError, match="install elsewhere"):
        updates.install(NEWER, NOW, lambda *a, **k: None)
    assert pip_runs(machine) == [] and machine.version == "1.0.0"


def test_pip_variables_that_change_the_target_are_dropped(monkeypatch):
    monkeypatch.undo()
    seen = {}

    class Program:
        returncode = 0

        def __init__(self, args, env, **_):
            seen.update(env)

        def communicate(self, timeout):
            return "", ""
    monkeypatch.setattr(updates.subprocess, "Popen", Program)
    for name in ("PYTHON", "TARGET", "PREFIX", "ROOT", "CONSTRAINT", "DRY_RUN", "REQUIRE_HASHES", "INDEX_URL", "PROXY"):
        monkeypatch.setenv("PIP_" + name, "1")
    updates._run(["x"], 1, None)
    assert not {"PIP_PYTHON", "PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_CONSTRAINT"} & seen.keys()
    assert seen["PIP_DRY_RUN"] == seen["PIP_REQUIRE_HASHES"] == seen["PIP_USER"] == "0"
    assert seen["PIP_INDEX_URL"] == seen["PIP_PROXY"] == "1"


def test_failed_pip_is_tried_again_the_next_day(machine, web, capsys):
    machine.pip_fails = {"1.1.0"}
    assert updates.at_start(NOW, True) is None and "1.0.0 is unchanged" in capsys.readouterr().out
    machine.pip_fails = set()
    assert updates.at_start(NOW + HOUR, True) is None
    assert updates.at_start(NOW + DAY, True) == "1.1.0"


def test_interrupted_download_rests_for_an_hour(machine, monkeypatch):
    def stop(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(updates, "_fetch", stop)
        with pytest.raises(KeyboardInterrupt):
            updates.at_start(NOW, True)
    assert updates.at_start(NOW + 60, True) is None
    assert updates.at_start(NOW + HOUR, True) == "1.1.0"
