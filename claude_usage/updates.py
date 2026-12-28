"""Opt-in updates of this tool from its GitHub releases.

A release has the tag vX.Y.Z and one wheel. Installing happens only at start or with the
`update` command, never while the console runs. The wheel must come from this repo and match
the SHA-256 that GitHub gives for it. The running version is fetched and checked first, so it
can be put back when the new one doesn't install or start. The state file (update.json, beside
the settings) holds only what the last check found.
"""
import contextlib
import email.parser
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import math
import os
import re
import shlex
import signal
import site
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import urllib.parse
import zipfile
import zlib
from pathlib import Path

from . import __version__, config, net, settings, views
from .shapes import DAY, HOUR, UpdateInfo

CHECK_WAIT_S = 20.0         # most time for one answer from GitHub, retries included
START_WAIT_S = 4.0          # the same at start: one attempt, so a missing network hardly delays it
DOWNLOAD_WAIT_S = 60.0      # one wheel
START_DOWNLOAD_WAIT_S = 10.0    # the same at start
PIP_WAIT_S = 180.0
TEST_WAIT_S = 30.0          # the start test
STOP_WAIT_S = 10.0          # for pip to clean up after itself when it took too long
JSON_MAX = 1_000_000
WHEEL_MAX = 20_000_000
STATE_MAX = 500_000
NOTE_LINES, NOTE_CHARS = 200, 300
MAX_REDIRECTS = 5
MARK = "CLAUDE_USAGE_RESTARTED"     # set for the restarted program: the version it was updated from

_VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
_ADDRESS = re.compile(r"(https?)://([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?(/[!-\[\]-~]*)")   # no user name, no backslash
_ELSEWHERE = ("python", "target", "prefix", "root")   # pip settings that install into another place
_LOOPBACK = ("127.0.0.1", "localhost")

_unsaved: dict | None = None    # the state, when its file can't be written
_was_restarted = False


class UpdateError(Exception):
    """Why there was no update, safe to display.

    `lasting`: trying again within the hour won't help. `bad`: the version was installed but doesn't start.
    """

    def __init__(self, message: str, lasting: bool = False, bad: bool = False):
        super().__init__(message)
        self.lasting, self.bad = lasting, bad


def _parts(version: object) -> tuple[int, ...] | None:
    """(1, 2, 3) for a final version "1.2.3", else None."""
    found = _VERSION.fullmatch(version) if isinstance(version, str) else None
    return tuple(int(n) for n in found.groups()) if found else None


def _is_newer(version: object) -> bool:
    new, running = _parts(version), _parts(__version__)
    return new is not None and running is not None and new > running


def _safe(text: object, limit: int) -> str:
    """One display-safe line, also without invisible and text-direction characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in views.clean_message(text, limit)).split())


# --- how this copy was installed ----------------------------------------------------------------

def _can_install() -> bool:
    """pip works here, changes the folder that runs, and the start test (`python -I`) sees that folder."""
    folder = Path(__file__).resolve().parent
    if not sys.executable or importlib.util.find_spec("pip") is None:
        return False
    if not all(os.access(f, os.W_OK) for f in (folder, folder.parent)):
        return False
    if sys.prefix == sys.base_prefix and (Path(sysconfig.get_path("stdlib")) / "EXTERNALLY-MANAGED").exists():
        return False
    return folder.parent != Path(site.getusersitepackages()).resolve()     # -I doesn't look there


def kind() -> str:
    """"package": can install updates itself; "git": a clone or an editable install; "other": neither."""
    folder = Path(__file__).resolve().parent
    if (folder.parent / ".git").exists():
        return "git"
    try:
        for found in importlib.metadata.distributions(name="claude_usage"):
            if json.loads(found.read_text("direct_url.json") or "{}").get("dir_info", {}).get("editable"):
                return "git"
            if Path(str(found.locate_file("claude_usage"))).resolve() == folder:
                return "package" if _can_install() else "other"
    except (OSError, ValueError, AttributeError, ImportError):  # damaged package data
        pass
    return "other"


# --- the state file -----------------------------------------------------------------------------

def _state_path() -> Path:
    return settings.path().parent / "update.json"


def _time(value: object) -> float | None:
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def _notes(lines: list) -> list[str]:
    return [_safe(line, NOTE_CHARS) for line in lines[:NOTE_LINES] if isinstance(line, str)]


def _load() -> dict:
    """The saved state with every value checked. Never raises."""
    found = _unsaved
    if found is None:
        try:
            if not _state_path().is_file():
                return {}
            with open(_state_path(), "rb") as f:
                data = f.read(STATE_MAX + 1)
            found = json.loads(data.decode("utf-8")) if len(data) <= STATE_MAX else None
        except (OSError, ValueError, RecursionError):
            found = None
    if not isinstance(found, dict):
        return {}
    good = {name: _time(found.get(name)) for name in ("checked_at", "failed_at", "wait_until")}
    good |= {name: found[name] for name in ("latest", "bad_version") if _parts(found.get(name))}
    good["notes"] = _notes(found["notes"]) if isinstance(found.get("notes"), list) else []
    good["error"] = _safe(found["error"], views.MESSAGE_MAX) if isinstance(found.get("error"), str) else None
    return {name: value for name, value in good.items() if value is not None}


def _save(**changes) -> None:
    """Change the state file in one step. When that fails the state is kept in memory, so waits still work."""
    global _unsaved
    state = {name: value for name, value in {**_load(), **changes}.items() if value is not None}
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")    # 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(temp, path)
        except BaseException:
            os.unlink(temp)
            raise
        _unsaved = None
    except OSError:
        _unsaved = state


def _within(since: float | None, now: float, wait: float) -> bool:
    """Less than `wait` has passed. A time in the future (the clock was set back) doesn't count."""
    return since is not None and 0 <= now - since < wait


# --- what GitHub has ----------------------------------------------------------------------------

def _limited(limit: int, end: float):
    """A requests hook that stops reading an answer after `limit` bytes or at the time `end`."""
    def hook(r, **_):
        stream = r.raw.stream

        def counted(*args, **kwargs):
            size = 0
            for chunk in stream(*args, **kwargs):
                size += len(chunk)
                if size > limit:
                    raise UpdateError("the download is too large", lasting=True)
                if time.monotonic() > end:
                    raise UpdateError("GitHub is too slow")
                yield chunk
        r.raw.stream = counted
    return hook


def _give_up(_seconds: float) -> None:
    raise UpdateError("GitHub can't be reached")


def _get(url: str, accept: str, limit: int, wait: float):
    """One answer, redirects not followed. The thread makes `wait` hold for slow name lookups too."""
    quick = wait <= 5
    options = {"timeout": (wait, wait), "sleep": _give_up} if quick else {}
    box = []

    def run():
        try:
            box.append(net.get(
                url, allow_redirects=False, stream=True, hooks={"response": _limited(limit, time.monotonic() + wait)},
                auth=lambda r: r,   # else requests sends a login from ~/.netrc
                headers={"Accept": accept, "User-Agent": "claude_usage", "Accept-Encoding": "identity"}, **options))
        except Exception as e:  # handed to the caller below
            box.append(e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(wait)
    got = box[0] if box else None
    if isinstance(got, UpdateError):
        raise got
    if got is None or isinstance(got, Exception):
        raise UpdateError("GitHub can't be reached")
    return got


def _release(path: str, wait: float) -> dict:
    """A release from the API. Only a final version with a tag like v1.2.3 is accepted."""
    r = _get(f"{config.RELEASES_URL}/{path}", "application/vnd.github+json", JSON_MAX, wait)
    if r.status_code == 404:
        raise UpdateError("no release yet" if path == "latest" else f"release {path.rpartition('/v')[2]} is gone")
    if r.status_code in (403, 429):
        raise UpdateError("GitHub's rate limit is reached, try again later")
    if r.status_code != 200:
        raise UpdateError(f"GitHub answered with HTTP {r.status_code}")
    try:
        found = json.loads(r.content)
    except (ValueError, RecursionError):
        found = None
    if not isinstance(found, dict):
        raise UpdateError("GitHub's answer can't be read")
    tag = found.get("tag_name")
    if not (isinstance(tag, str) and tag[:1] == "v" and _parts(tag[1:])
            and found.get("draft") is False and found.get("prerelease") is False):
        raise UpdateError("the release is not a final version")
    return found


def _info(state: dict) -> UpdateInfo:
    latest = state.get("latest")
    return UpdateInfo(__version__, kind(), latest, tuple(state.get("notes", ())), state.get("checked_at"),
                      state.get("error"), _is_newer(latest))


def known(now: float) -> UpdateInfo:
    """What the last check found, without network."""
    return _info(_load())


def due(info: UpdateInfo, now: float) -> bool:
    """A day after the last good check; an hour after a failed one (kept in the state file)."""
    return not _within(info.checked_at, now, DAY) and not _within(_load().get("failed_at"), now, HOUR)


def check(now: float, wait: float = CHECK_WAIT_S) -> UpdateInfo:
    """Ask GitHub for the newest release, for at most `wait` seconds. Never raises: see `.error`."""
    try:
        found = _release("latest", wait)
    except UpdateError as e:
        gone = {"latest": None, "notes": None} if str(e) == "no release yet" else {}
        _save(failed_at=now, error=str(e), **gone)
    else:
        body = found.get("body")
        notes = _notes(body.strip().splitlines()) if isinstance(body, str) else []
        _save(checked_at=now, failed_at=None, error=None, latest=found["tag_name"][1:], notes=notes)
    return _info(_load())


# --- fetching a wheel ---------------------------------------------------------------------------

def _wheel_url(version: str) -> str:
    """The only address that this version's wheel may have."""
    found = _ADDRESS.fullmatch(config.RELEASES_URL)
    repo = re.fullmatch(r"(?:/api/v3)?/repos/([\w.-]+/[\w.-]+)/releases", found[4], re.ASCII) if found else None
    if not repo or found[1] != "https" and found[2] not in _LOOPBACK:
        raise UpdateError("the address of the releases can't be used")
    origin = "https://github.com" if found[2] == "api.github.com" else config.RELEASES_URL[:found.start(4)]
    return f"{origin}/{repo[1]}/releases/download/v{version}/claude_usage-{version}-py3-none-any.whl"


def _allowed(url: str, first: str) -> bool:
    """A redirect stays on GitHub's hosts; with other releases (tests) on the same origin."""
    to, start = _ADDRESS.fullmatch(url), _ADDRESS.fullmatch(first)
    if not to:
        return False
    if start[2] != "github.com":
        return to.group(1, 2, 3) == start.group(1, 2, 3)
    host = to[2].lower()
    return to[1] == "https" and to[3] in (None, "443") and (
        host == "github.com" or host.endswith(".githubusercontent.com"))


def _download(url: str, wait: float) -> bytes:
    first = url
    for _ in range(MAX_REDIRECTS + 1):
        r = _get(url, "application/octet-stream", WHEEL_MAX, wait)
        if r.status_code == 200:
            if len(r.content) > WHEEL_MAX:
                raise UpdateError("the download is too large", lasting=True)
            return r.content
        if r.status_code not in (301, 302, 303, 307, 308):
            raise UpdateError(f"the download failed with HTTP {r.status_code}")
        try:
            url = urllib.parse.urljoin(url, r.headers.get("Location") or "")
        except ValueError:
            url = ""
        if not _allowed(url, first):
            raise UpdateError("the download leads to another site", lasting=True)
    raise UpdateError("the download has too many redirects")


def _check_wheel(data: bytes, version: str) -> None:
    """The wheel says itself that it is this version of this package."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            found = [i for i in z.infolist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", i.filename)]
            if len(found) != 1 or found[0].filename != f"claude_usage-{version}.dist-info/METADATA" or found[0].file_size > JSON_MAX:
                raise ValueError
            meta = email.parser.BytesParser().parsebytes(z.read(found[0]), headersonly=True)
        if meta.get_all("Name") != ["claude_usage"] or meta.get_all("Version") != [version]:
            raise ValueError
    except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError, zlib.error):
        raise UpdateError(f"the file is not claude_usage {version}", lasting=True) from None


def _fetch(version: str, folder: Path, wait: float) -> Path:
    """Download this version's wheel into the folder, with everything checked. Raises UpdateError."""
    release = _release(f"tags/v{version}", wait)
    if release["tag_name"] != f"v{version}":
        raise UpdateError("GitHub sent another release")
    url = _wheel_url(version)
    name = url.rpartition("/")[2]
    assets = release.get("assets")
    found = [a for a in assets if isinstance(a, dict) and a.get("name") == name] if isinstance(assets, list) else []
    if len(found) != 1:
        raise UpdateError(f"release {version} has no {name}")
    if found[0].get("browser_download_url") != url:
        raise UpdateError("the download is on another site", lasting=True)
    digest = found[0].get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise UpdateError(f"release {version} has no SHA-256 to check the file with")
    data = _download(url, START_DOWNLOAD_WAIT_S if wait <= START_WAIT_S else DOWNLOAD_WAIT_S)
    if type(found[0].get("size")) is int and len(data) < found[0]["size"]:
        raise UpdateError("the download was cut off")
    if hashlib.sha256(data).hexdigest() != digest[7:].lower():
        raise UpdateError("the file doesn't match its SHA-256", lasting=True)
    _check_wheel(data, version)
    file = folder / name
    file.write_bytes(data)
    return file


# --- installing ---------------------------------------------------------------------------------

def _run(args: list[str], wait: float, folder: Path, lock: int | None = None) -> tuple[int | None, str]:
    """(exit code, output); the code is None when it didn't start or took too long.

    It runs in its own session, so Ctrl-C in the terminal can't stop it half-way, and keeps the
    lock while it lives. PYTHON* variables and the user's folder can't bring in other modules.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != MARK
           and k.upper() not in {"PIP_" + name.upper() for name in (*_ELSEWHERE, "constraint", "requirement", "editable")}}
    # change this installation or fail, whatever pip's own settings say; a variable beats pip.conf
    env |= {"PIP_" + name: "0" for name in ("USER", "DRY_RUN", "REQUIRE_HASHES", "REQUIRE_VIRTUALENV", "NO_DEPS", "IGNORE_INSTALLED")}
    if os.name == "posix":
        own = {"start_new_session": True, "pass_fds": () if lock is None else (lock,)}
    else:
        own = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    try:
        p = subprocess.Popen([sys.executable, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, cwd=folder,
                             stderr=subprocess.PIPE, encoding="utf-8", errors="replace", env=env, **own)
    except OSError:
        return None, ""
    try:
        out, _ = p.communicate(timeout=wait)
        return p.returncode, out
    except subprocess.TimeoutExpired:
        _stop(p)
        return None, ""
    except BaseException:
        _stop(p)
        raise


def _stop(p: subprocess.Popen) -> None:
    """Ask first, so that pip can undo its changes; then stop everything it started."""
    for sig in ("SIGINT", "SIGKILL"):
        with contextlib.suppress(OSError):
            os.killpg(p.pid, getattr(signal, sig)) if os.name == "posix" else p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=STOP_WAIT_S)


@contextlib.contextmanager
def _lock():
    """One update at a time. The system frees the lock when its program ends, so it is never stale."""
    try:
        path = _state_path().with_name("update.lock")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        raise UpdateError("the lock file can't be written") from None
    try:
        try:
            if os.name == "posix":
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            raise UpdateError("another claude_usage is updating") from None
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def _signals_wait():
    """Ctrl-C, or closing the terminal, takes effect only after this block."""
    if threading.current_thread() is not threading.main_thread():   # signals never arrive here
        yield
        return
    got, before = [], {}
    try:
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                sig = getattr(signal, name)
                before[sig] = signal.signal(sig, lambda n, _: got.append(n))
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)
        if got:
            signal.raise_signal(got[0])


def _installed(folder: Path) -> str | None:
    """The start test: run the installed program and return the version it says it is."""
    code, out = _run(["-I", "-m", "claude_usage", "--version"], TEST_WAIT_S, folder)
    return out.strip() if code == 0 else None


def _check_pip(folder: Path) -> None:
    """pip.conf can send an install elsewhere, and no option takes that back."""
    code, out = _run(["-m", "pip", "config", "list", "--disable-pip-version-check"], TEST_WAIT_S, folder)
    if code != 0:
        raise UpdateError("pip doesn't work here", lasting=True)
    for name in re.findall(r"^[^\s=]+\.([a-z-]+)=", out, re.MULTILINE):
        if name in _ELSEWHERE:
            raise UpdateError(f"pip is set up to install elsewhere ({name} in its settings)", lasting=True)


def _pip(wheel: Path, folder: Path, lock: int, *options: str) -> bool:
    code, _ = _run(["-m", "pip", "install", "--no-input", "--disable-pip-version-check", "--no-cache-dir",
                       *options, str(wheel)], PIP_WAIT_S, folder, lock)
    return code == 0


def _replace(new: Path, version: str, old: Path, folder: Path, lock: int) -> None:
    """Install the new wheel; when it doesn't install or start, put the old one back and raise UpdateError."""
    done = _pip(new, folder, lock)
    if done and _installed(folder) == version:
        return
    problem = f"{version} didn't start" if done else f"{version} couldn't be installed"
    if _installed(folder) == __version__:
        raise UpdateError(f"{version} couldn't be installed, {__version__} is unchanged", lasting=True)
    if _pip(old, folder, lock, "--force-reinstall", "--no-deps") and _installed(folder) == __version__:
        raise UpdateError(f"{problem}, {__version__} was put back", lasting=True, bad=done)
    repair = f"{shlex.quote(sys.executable)} -m pip install --force-reinstall --no-deps {_wheel_url(__version__)}"
    raise UpdateError(f"{problem}, and putting {__version__} back failed. To repair it: {repair}", lasting=True, bad=done)


def _install(info: UpdateInfo, now: float, wait: float) -> str:
    version = info.latest
    if kind() != "package":
        raise UpdateError("this copy can't update itself")
    if not _is_newer(version):
        raise UpdateError(f"there is nothing newer than {__version__}")
    with _lock() as lock:
        try:
            with tempfile.TemporaryDirectory(prefix="claude_usage-", ignore_cleanup_errors=True) as temp:
                folder = Path(temp)
                found = _installed(folder)
                if found == version:    # another program installed it after this one started
                    return version
                if found != __version__:
                    raise UpdateError(f"the installed copy doesn't start as {__version__}, so nothing was changed")
                _check_pip(folder)
                _save(wait_until=now + HOUR)    # already now, for when this is interrupted
                try:
                    old = _fetch(__version__, folder, wait)
                except UpdateError as e:
                    raise UpdateError(f"{__version__} couldn't be put back if needed, so nothing was changed: {e}",
                                      e.lasting) from None
                new = _fetch(version, folder, wait)
                with _signals_wait():
                    try:
                        _replace(new, version, old, folder, lock)
                    except UpdateError as e:
                        if e.bad:
                            _save(bad_version=version)  # here, because Ctrl-C may end the program next
                        raise
                    _save(bad_version=None, wait_until=None)
                return version
        except OSError as e:
            error = UpdateError(f"a file can't be written ({type(e).__name__})")
        except UpdateError as e:
            error = e
        _save(wait_until=now + (DAY if error.lasting else HOUR))
        raise error


def _tell(say, text: str, **options) -> None:
    with contextlib.suppress(OSError, ValueError):  # a closed or limited output must not stop an update
        say(text, flush=True, **options)


def _announced(info: UpdateInfo, now: float, say, wait: float, reason: bool) -> str:
    """Install with one line of output: "Updating 1.0.0 -> 1.1.0 … done"."""
    _tell(say, f"Updating {__version__} -> {_safe(info.latest, 20)} …", end=" ")
    try:
        version = _install(info, now, wait)
    except UpdateError as e:
        _tell(say, f"not done: {e}" if reason else "not done")
        raise
    except BaseException:
        _tell(say, "")
        raise
    _tell(say, "done")
    return version


def install(info: UpdateInfo, now: float, say=print) -> str:
    """Install info.latest and return the version that is installed now.

    Raises UpdateError when nothing was changed or the old version was put back. `say` takes the
    arguments of print. Afterwards start again with `restart`: this program is still the old one.
    """
    return _announced(info, now, say, CHECK_WAIT_S, reason=False)


def at_start(now: float, auto: bool, say=print) -> str | None:
    """Before the sign-in: check when due, install a newer version and return it, else None.

    Without `auto`, for copies that can't update themselves and in a restarted program it does
    nothing. A version that didn't start is not tried again; after other trouble it waits an hour or a day.
    """
    if not auto or _was_restarted or MARK in os.environ or kind() != "package":
        return None
    info = known(now)
    if due(info, now):
        info = check(now, START_WAIT_S)
        if info.error:
            _tell(say, f"No update check: {info.error}")
            return None
    state = _load()
    until = state.get("wait_until")     # more than a day ahead: the clock was set back
    if not info.newer or state.get("bad_version") == info.latest or until is not None and now < until <= now + DAY:
        return None
    try:
        return _announced(info, now, say, START_WAIT_S, reason=True)
    except UpdateError:
        return None


# --- starting again -----------------------------------------------------------------------------

def restart(argv: list[str]) -> None:
    """Replace this program with the installed version, with the same arguments. Raises UpdateError."""
    os.environ[MARK] = __version__
    # a claude_usage folder in the current folder must not be started instead of the installed one
    args = [sys.executable, "-P" if sys.version_info >= (3, 11) else "-I", "-m", "claude_usage", *argv]
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            stream.flush()
    try:
        if os.name == "posix":
            os.execv(sys.executable, args)
        else:
            signal.signal(signal.SIGINT, signal.SIG_IGN)    # Ctrl-C is for the new program
            sys.exit(subprocess.call(args))
    except OSError:
        os.environ.pop(MARK, None)
        raise UpdateError("the new version is installed; start the program again to use it") from None


def restarted() -> str | None:
    """The version this program was updated from, when it was started by `restart`. Removes the marker."""
    global _was_restarted
    before = os.environ.pop(MARK, None)
    _was_restarted = _was_restarted or before is not None
    return before if _parts(before) else None
