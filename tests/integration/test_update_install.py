"""Updates with real pip in a throwaway environment and a fake GitHub on 127.0.0.1.

Checks: A good update through a redirect, then a start as the new version. Nothing changes after
a wrong digest, a foreign host, a redirect elsewhere, a file that is too large, a cut-off
download or a missing wheel. A version that doesn't start, a pip that fails, breaks the files or
hangs: the old version is unchanged or put back; when that fails too, the message has the repair command. pip's own settings
can't send an install elsewhere. Two
programs at once install once. A killed program leaves no lock. Ctrl-C during pip ends the
program only after the install is whole. A real restart runs the new version and never loops.
"""
import hashlib
import io
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

PACKAGE = pathlib.Path(__file__).resolve().parents[2] / "claude_usage"
NOW = 1_800_000_000

# The fake versions: the real modules, and this as __main__.
MAIN = '''
import sys
from claude_usage import __version__, updates
if sys.argv[1:] == ["--version"]:
    print(__version__)
elif sys.argv[1:] == ["start"]:     # what the owner's main() does
    if updates.at_start(NOW, True):
        updates.restart(sys.argv[1:])
    print("running", __version__, "from", updates.restarted())
'''.replace("NOW", str(NOW))

# Stands in front of pip in the throwaway environment; FAKE_PIP says what goes wrong, and for which version.
HOOK = '''
import os, pathlib, sys, time
how, _, version = os.environ.get("FAKE_PIP", "").partition(" ")
args = sys.orig_argv
if how and "pip" in args and "install" in args and version in args[-1]:
    log = pathlib.Path(os.environ["FAKE_LOG"])
    with log.open("a") as f:
        f.write("pip\\n")
    if how == "slow":
        time.sleep(1)
    if how == "break":
        (pathlib.Path(__file__).parent / "claude_usage" / "__init__.py").unlink(missing_ok=True)
    if how == "hang":
        time.sleep(60)
    if how in ("fail", "break"):
        os._exit(1)
'''

INSTALL = f'''
import sys
from claude_usage import updates
from claude_usage.shapes import UpdateInfo
updates.PIP_WAIT_S = float(sys.argv[1])
try:
    print(updates.install(UpdateInfo("1.0.0", latest="1.1.0", newer=True), {NOW}))
except updates.UpdateError as e:
    print("error:", e)
except KeyboardInterrupt:
    print("interrupted")
'''


def wheel(version, main=MAIN):
    """A small wheel of the real modules, made by hand: no build tools and no network."""
    info, out = f"claude_usage-{version}.dist-info", io.BytesIO()
    files = {f"claude_usage/{p.name}": p.read_text(encoding="utf-8") for p in PACKAGE.glob("*.py")}
    files |= {"claude_usage/__init__.py": f'__version__ = "{version}"\n', "claude_usage/__main__.py": main,
              f"{info}/METADATA": f"Metadata-Version: 2.1\nName: claude_usage\nVersion: {version}\nRequires-Dist: requests>=2.31\n",
              f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    files[f"{info}/RECORD"] = "".join(f"{name},,\n" for name in [*files, f"{info}/RECORD"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


class FakeGitHub:
    """Releases, redirects and wheels. `pages`: path -> (status, headers, body); `cut`: paths that end too early."""

    def __init__(self):
        fake = self
        self.pages, self.cut = {}, set()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, headers, body = fake.pages.get(self.path, (404, {}, b"{}"))
                self.send_response(status)
                for name, value in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                try:
                    self.wfile.write(body[:len(body) // 2] if self.path in fake.cut else body)
                except OSError:     # the client stopped reading
                    pass

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.api = "/repos/o/r/releases"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def path(self, version):
        return f"/o/r/releases/download/v{version}/claude_usage-{version}-py3-none-any.whl"

    def publish(self, version, data, **changes):
        path = self.path(version)
        asset = {"name": path.rpartition("/")[2], "browser_download_url": self.base + path, "size": len(data),
                 "digest": "sha256:" + hashlib.sha256(data).hexdigest(), **changes}
        body = json.dumps({"tag_name": f"v{version}", "draft": False, "prerelease": False, "assets": [asset]}).encode()
        self.pages[f"{self.api}/tags/v{version}"] = self.pages[f"{self.api}/latest"] = (200, {}, body)
        self.pages[path] = (302, {"Location": f"/files/{version}?sig=1"}, b"")
        self.pages[f"/files/{version}?sig=1"] = (200, {}, data)


@pytest.fixture(scope="module")
def venv(tmp_path_factory):
    """An environment with 1.0.0 installed by its own pip; it sees this one's requests, and never changes it."""
    root = tmp_path_factory.mktemp("venv")
    subprocess.run([sys.executable, "-m", "venv", root / "env"], check=True, timeout=60)
    python = root / "env" / "bin" / "python"
    site = pathlib.Path(subprocess.run([python, "-c", "import site; print(site.getsitepackages()[0])"], check=True,
                                       capture_output=True, text=True).stdout.strip())
    assert root.resolve() in site.resolve().parents
    (site / "requests.pth").write_text(str(pathlib.Path(requests.__file__).parents[1]) + "\n")
    file = root / "claude_usage-1.0.0-py3-none-any.whl"
    file.write_bytes(wheel("1.0.0"))
    subprocess.run([python, "-m", "pip", "install", "--no-index", "--disable-pip-version-check", "-q", file],
                   check=True, timeout=60, cwd=root)
    (site / "fake_pip.py").write_text(HOOK)
    (site / "fake_pip.pth").write_text("import fake_pip\n")     # runs at every start of this Python
    kept = root / "kept"
    kept.mkdir()
    for p in site.glob("claude_usage*"):
        shutil.copytree(p, kept / p.name)
    return python, site, kept


class Box:
    """The environment and the fake GitHub, for one test."""

    def __init__(self, venv, github, folder):
        self.python, self.site, _ = venv
        self.github, self.folder = github, folder

    def start(self, *args, pip="", env_more=None, **options):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.folder), "NO_PROXY": "127.0.0.1", "PIP_NO_INDEX": "1",
               "PIP_CONFIG_FILE": os.devnull, "PYTHONIOENCODING": "utf-8", "FAKE_PIP": pip, "FAKE_LOG": str(self.folder / "log"),
               "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",   # anything else fails
               "CLAUDE_USAGE_SETTINGS": str(self.folder / "own" / "settings.json"),
               "CLAUDE_USAGE_RELEASES_URL": self.github.base + self.github.api, **(env_more or {})}
        return subprocess.Popen([self.python, *args], env=env, cwd=self.folder, text=True, encoding="utf-8",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)

    def install(self, pip="", wait=60):
        return self.start("-c", INSTALL, str(wait), pip=pip).communicate(timeout=60)[0]

    def version(self):
        return self.start("-I", "-m", "claude_usage", "--version").communicate(timeout=20)[0].strip()

    def pips(self):
        log = self.folder / "log"
        return len(log.read_text().splitlines()) if log.exists() else 0


@pytest.fixture
def box(venv, tmp_path):
    _, site, kept = venv
    for p in [*site.glob("claude_usage*"), *site.glob("~*")]:
        shutil.rmtree(p)
    for p in kept.iterdir():
        shutil.copytree(p, site / p.name)
    github = FakeGitHub()
    github.publish("1.0.0", wheel("1.0.0"))
    github.publish("1.1.0", wheel("1.1.0"))
    yield Box(venv, github, tmp_path)
    github.server.shutdown()
    github.server.server_close()


def test_update_and_restart(box):
    out = box.start("-m", "claude_usage", "start").communicate(timeout=60)[0]
    assert out == "Updating 1.0.0 -> 1.1.0 … done\nrunning 1.1.0 from 1.0.0\n"
    assert box.version() == "1.1.0" and [p.name for p in box.site.glob("claude_usage-*")] == ["claude_usage-1.1.0.dist-info"]
    assert box.start("-m", "claude_usage", "start").communicate(timeout=20)[0] == "running 1.1.0 from None\n"


def test_refused_downloads(box):
    good, path = wheel("1.1.0"), box.github.path("1.1.0")
    file = "/files/1.1.0?sig=1"

    def refused(reason, status=302, headers=None, body=b"", **changes):
        box.github.publish("1.1.0", good, **changes)
        if headers or body:
            box.github.pages[path] = (status, headers or {}, body)
        out = box.install(pip="fail")
        assert "not done\nerror: " in out and reason in out
    refused("doesn't match", digest="sha256:" + "0" * 64)
    refused("another site", browser_download_url="http://localhost:1" + path)
    refused("another site", headers={"Location": "http://localhost:1/x"})
    refused("has no claude_usage-1.1.0-py3-none-any.whl", name="other.whl")
    refused("too large", status=200, body=b"x" * 20_000_001)
    box.github.publish("1.1.0", wheel("1.2.0"))
    assert "is not claude_usage 1.1.0" in box.install()
    box.github.publish("1.1.0", good)
    box.github.cut.add(file)
    assert "not done\nerror: " in box.install()
    assert box.pips() == 0 and box.version() == "1.0.0"


def test_new_version_that_does_not_start_is_put_back_and_remembered(box):
    box.github.publish("1.1.0", wheel("1.1.0", main="import nothing_like_this\n"))
    out = box.start("-m", "claude_usage", "start").communicate(timeout=60)[0]
    assert out == "Updating 1.0.0 -> 1.1.0 … not done: 1.1.0 didn't start, 1.0.0 was put back\nrunning 1.0.0 from None\n"
    assert box.version() == "1.0.0"
    assert box.start("-m", "claude_usage", "start").communicate(timeout=20)[0] == "running 1.0.0 from None\n"


@pytest.mark.parametrize("how, wait", [("break", 60), ("hang", 1), ("fail", 60)])
def test_pip_fails_or_hangs(box, how, wait):
    out = box.install(pip=f"{how} 1.1.0", wait=wait)
    assert f"1.1.0 couldn't be installed, 1.0.0 {'was put back' if how == 'break' else 'is unchanged'}" in out and box.version() == "1.0.0" and box.pips() == 1


def test_putting_back_fails(box):
    out = box.install(pip="break")
    assert "putting 1.0.0 back failed. To repair it: " in out and box.pips() == 2
    assert f"-m pip install --force-reinstall --no-deps {box.github.base}{box.github.path('1.0.0')}" in out


def test_pip_set_up_to_install_elsewhere(box, tmp_path):
    (tmp_path / "pip.conf").write_text(f"[install]\ntarget = {tmp_path / 'elsewhere'}\n")
    env = dict(PIP_CONFIG_FILE=str(tmp_path / "pip.conf"))
    out = box.start("-c", INSTALL, "60", env_more=env).communicate(timeout=60)[0]
    assert "install elsewhere (target" in out and box.version() == "1.0.0"
    env = dict(PIP_TARGET=str(tmp_path / "elsewhere"), PIP_DRY_RUN="1", PIP_REQUIRE_HASHES="1", PIP_PYTHON="/nowhere")
    out = box.start("-c", INSTALL, "60", env_more=env).communicate(timeout=60)[0]
    assert "done\n1.1.0" in out and box.version() == "1.1.0" and not (tmp_path / "elsewhere").exists()


def test_two_at_once_install_once(box):
    both = [box.start("-m", "claude_usage", "start", pip="slow") for _ in range(2)]
    outs = sorted(p.communicate(timeout=60)[0] for p in both)
    assert outs[0] == "Updating 1.0.0 -> 1.1.0 … done\nrunning 1.1.0 from 1.0.0\n"
    assert outs[1] == "Updating 1.0.0 -> 1.1.0 … not done: another claude_usage is updating\nrunning 1.0.0 from None\n"
    assert box.pips() == 1 and box.version() == "1.1.0"


def _wait_for_pip(box):
    end = time.monotonic() + 20
    while not box.pips():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_ctrl_c_during_pip(box):
    p = box.start("-c", INSTALL, "60", pip="slow", start_new_session=True,
                  # a test run started in the background would hand down an ignored Ctrl-C
                  preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
    _wait_for_pip(box)
    os.killpg(p.pid, signal.SIGINT)     # as the terminal does
    assert p.communicate(timeout=60)[0].endswith("interrupted\n") and box.version() == "1.1.0"


def test_killed_program(box):
    """Its pip goes on and holds the lock until it ends; the next program can update again."""
    p = box.start("-c", INSTALL, "60", pip="slow")
    _wait_for_pip(box)
    p.kill()
    p.communicate(timeout=20)
    assert "another claude_usage is updating" in box.install()
    end = time.monotonic() + 20
    while "is updating" in (out := box.install()):
        assert time.monotonic() < end
    assert "1.1.0 … " in out and box.version() == "1.1.0" and (box.folder / "own" / "update.lock").exists()
