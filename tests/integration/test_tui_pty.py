"""The full-screen console in a real pseudo-terminal.

Checks: The real full-screen console in a pseudo-terminal, with a fake fetch and a
pre-filled history: SGR mouse wheel and keys scroll the history, a click on `F10Quit` quits,
resize redraws, help opens and
closes, `--no-mouse`, and the terminal is restored after `q` and SIGTERM. The account
(masked email) sits beside the bars at 110 columns and moves below them after a resize to
60. With the web dashboard beside it: same numbers with one request per update, `r` at most
once in 3 seconds, logs read only once the page is opened, the next port when one is taken, `--no-web`, and the
port is free after `q` and SIGTERM. Setup: live changes, saving, cancel, a file that can't be
written, and new versions looked for only when wanted.

The child process runs console.run() with a fake fetch (no network, no sign-in) and a history
pre-filled with 40 rows, so there is something to scroll. Input is written to the pty master
as the exact bytes a terminal sends (SGR mouse reports, F-key escapes).
"""
import fcntl
import http.client
import json
import os
import pty
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")

REPO = Path(__file__).resolve().parents[2]
ANSI = re.compile(rb"\x1b\[[0-9;?<]*[A-Za-z]|\x1b[()][A-Z0-9]")

CHILD = r"""
import sys, time
sys.path.insert(0, {repo!r})
from claude_usage import console, views

SUMMARY = {{"five_hour": {{"used": 24.0, "left": 76.0, "resets_at": None, "label": "5-hour"}},
           "seven_day": {{"used": 91.0, "left": 9.0, "resets_at": None, "label": "7-day"}}}}
console._fetch = lambda: (SUMMARY, None)
console._fetch_profile = lambda: ({{"name": "Alex Tran", "email": "alex@example.com", "plan": "Max 20x",
                                   "tier": None, "org": "Example Co"}}, None)

class Prefilled(views.History):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        for i in range(40):  # recorded oldest first: newest row "100.0" on top, "139.0" at the bottom
            self.record(1_700_000_000 + i, {{"five_hour": dict(SUMMARY["five_hour"], used=139.0 - i)}}, None)

views.History = Prefilled
{run}
"""
CONSOLE = "sys.exit(console.run(300, mouse={mouse!r}))"
# The whole program without the sign-in. Every usage request raises the 5-hour number by one.
PROGRAM = """
from claude_usage import __main__ as cli, history_logs
requests, log_reads = [], []
def fetch():
    requests.append(1)
    return dict(SUMMARY, five_hour=dict(SUMMARY["five_hour"], used=20.0 + len(requests))), None
console._fetch = fetch
real = history_logs.LogReader.refresh
history_logs.LogReader.refresh = lambda self, since: log_reads.append(1) or real(self, since)
cli.login = lambda: None
from claude_usage import shapes, updates
checks = []
def check(now):
    checks.append(1)
    return shapes.UpdateInfo("1.0.0", "package", "1.1.0", ("Setup screen",), now, None, True)
updates.check = check
updates.kind = lambda: "package"
code = cli.main({argv!r})
print("requests", len(requests), "log reads", min(1, len(log_reads)), "update checks", len(checks))
sys.exit(code)
"""


class App:
    def __init__(self, tmp_path, cols=60, rows=20, mouse=True, argv=None):
        self.master, slave = pty.openpty()
        self.resize(cols, rows, signal_child=False)
        env = {k: v for k, v in os.environ.items() if (not k.startswith("CLAUDE_") or k == "CLAUDE_USAGE_SETTINGS")}
        env.update(NO_COLOR="1", TERM="xterm-256color", CLAUDE_CONFIG_DIR=str(tmp_path), CLAUDE_USAGE_DATA_DIR=str(tmp_path / "data"))
        run = CONSOLE.format(mouse=mouse) if argv is None else PROGRAM.format(argv=argv)
        self.proc = subprocess.Popen(
            [sys.executable, "-c", CHILD.format(repo=str(REPO), run=run)],
            stdin=slave, stdout=slave, stderr=slave, cwd=tmp_path, env=env, start_new_session=True)
        os.close(slave)
        self.raw = b""

    def resize(self, cols, rows, signal_child=True):
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        if signal_child:
            os.kill(self.proc.pid, signal.SIGWINCH)

    def pump(self, seconds=0.4):
        end = time.monotonic() + seconds
        start = len(self.raw)
        while time.monotonic() < end:
            if select.select([self.master], [], [], 0.05)[0]:
                try:
                    chunk = os.read(self.master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                self.raw += chunk
        return self.raw[start:]

    def wait_for(self, needle: bytes, seconds=5.0) -> bytes:
        start = len(self.raw)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.pump(0.1)
            if needle in ANSI.sub(b"", self.raw[start:]) or needle in self.raw[start:]:
                return self.raw[start:]
        raise AssertionError(f"{needle!r} not seen; last output: {self.raw[-600:]!r}")

    def send(self, data: bytes):
        os.write(self.master, data)

    def finish(self, timeout=3):
        """Wait for exit while still reading: on macOS, pty output not read before the
        child exits is thrown away, which would lose the terminal-restore sequences."""
        end = time.monotonic() + timeout
        while self.proc.poll() is None and time.monotonic() < end:
            self.pump(0.05)
        self.pump(0.1)
        return self.proc.wait(timeout=0.5)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(3)
        os.close(self.master)


@pytest.fixture
def app_factory(tmp_path):
    apps = []

    def make(**kw):
        a = App(tmp_path, **kw)
        apps.append(a)
        return a

    yield make
    for a in apps:
        a.close()


def numbers(chunk: bytes) -> set[float]:
    return {float(x) for x in re.findall(rb"\b(1[0-3]\d\.0)\b", ANSI.sub(b" ", chunk))}


def sgr(button: int, x: int, y: int, release: bool = False) -> bytes:
    """An xterm SGR mouse report; x and y are 1-based as on the wire."""
    return f"\x1b[<{button};{x};{y}{'m' if release else 'M'}".encode()


def test_starts_full_screen_with_mouse_and_draws_htop(app_factory):
    app = app_factory()
    out = app.wait_for(b"F1Help")
    assert b"\x1b[?1049h" in app.raw and b"\x1b[?25l" in app.raw     # alternate screen, cursor hidden
    assert b"\x1b[?1000h" in app.raw and b"\x1b[?1006h" in app.raw   # SGR mouse on
    text = ANSI.sub(b"", app.raw)
    assert b"5-hour [" in text and b"24.0%" in text and b"TIME" in text


def test_mouse_wheel_scrolls_history(app_factory):
    """Newest row (100.0) is at the top; wheel down brings older rows (up to 139.0) into view."""
    app = app_factory(rows=20)
    app.wait_for(b"F1Help")
    app.pump(0.5)
    before = numbers(app.raw)
    assert 100.0 in before and 139.0 not in before
    app.send(sgr(65, 5, 10))  # wheel down one notch = 3 rows
    after = numbers(app.pump(0.6))
    assert after and max(after) == max(before) + 3
    app.send(sgr(64, 5, 10) * 20)  # wheel up far past the top: clamped at the newest row
    assert 100.0 in numbers(app.pump(0.6))


def test_keyboard_scrolls_like_the_wheel(app_factory):
    app = app_factory(rows=20)
    app.wait_for(b"F1Help")
    app.pump(0.4)
    top = max(numbers(app.raw))
    app.send(b"\x1b[6~")  # PgDn
    assert max(numbers(app.pump(0.6))) > top
    app.send(b"\x1b[F")   # End: the oldest row comes into view
    assert 139.0 in numbers(app.pump(0.6))


def test_click_on_f10_quit_exits_and_restores(app_factory):
    app = app_factory(cols=60, rows=20)
    app.wait_for(b"F10Quit")
    x = len("F1Help  F2Setup F5UpdateF9Clear ") + 2  # inside "F10Quit", 1-based
    app.send(sgr(0, x, 20) + sgr(0, x, 20, release=True))
    assert app.finish() == 0
    tail = app.raw[app.raw.rfind(b"\x1b[?1049h"):]
    for seq in (b"\x1b[?1000l", b"\x1b[?1006l", b"\x1b[?25h", b"\x1b[?1049l"):
        assert seq in tail


def test_resize_redraws_at_the_new_size(app_factory):
    app = app_factory(cols=60, rows=20)
    app.wait_for(b"F1Help")
    app.pump(0.3)
    app.resize(100, 30)
    out = app.pump(0.8)
    assert b"\x1b[2J" in out          # full redraw after the resize
    assert b"\x1b[30;1H" in out       # the function bar moved to the new last row


def test_q_quits_and_restores_terminal(app_factory):
    app = app_factory()
    app.wait_for(b"F1Help")
    app.send(b"q")
    assert app.finish() == 0
    assert b"\x1b[?1049l" in app.raw and b"\x1b[?25h" in app.raw and b"\x1b[?1000l" in app.raw


def test_sigterm_restores_terminal(app_factory):
    app = app_factory()
    app.wait_for(b"F1Help")
    app.proc.send_signal(signal.SIGTERM)
    code = app.finish()
    assert code in (143, -signal.SIGTERM)
    tail = app.raw[app.raw.rfind(b"F1Help"):]
    assert b"\x1b[?1049l" in tail and b"\x1b[?25h" in tail and b"\x1b[?1000l" in tail


def test_help_overlay_opens_and_any_key_closes(app_factory):
    app = app_factory(cols=70, rows=20)
    app.wait_for(b"F1Help")
    app.send(b"\x1bOP")  # F1
    app.wait_for(b"Shift-drag")
    app.send(b"x")
    app.wait_for(b"TIME")


def test_no_mouse_leaves_mouse_reporting_off(app_factory):
    app = app_factory(mouse=False)
    app.wait_for(b"F1Help")
    app.send(b"q")
    app.finish()
    assert b"\x1b[?1000h" not in app.raw and b"\x1b[?1006h" not in app.raw


def test_header_shows_account_beside_bars_then_stacks_when_narrow(app_factory):
    app = app_factory(cols=110, rows=24)
    app.wait_for(b"Max 20x")  # the profile is read right after the first usage update
    app.pump(0.3)
    screen = ANSI.sub(b"", app.raw)
    assert b"Alex Tran a\xe2\x80\xa2\xe2\x80\xa2\xe2\x80\xa2@example.com" in screen  # masked email
    assert b"alex@example.com" not in app.raw
    # Two columns: the account meter is on the same row as the 5-hour bar.
    row1 = app.raw[app.raw.rfind(b"\x1b[1;1H"):]
    row1 = row1[:row1.find(b"\x1b[", 6)]
    assert b"5-hour [" in row1 and b"Account:" in row1
    app.resize(60, 24)
    out = app.pump(0.8)
    assert b"\x1b[2J" in out
    row1 = out[out.rfind(b"\x1b[1;1H"):]
    row1 = row1[:row1.find(b"\x1b[", 6)]
    assert b"5-hour [" in row1 and b"Account:" not in row1  # stacked below the bars now


# --- the web dashboard beside the console ----------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def page(port: int) -> str:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request("GET", "/")
        return c.getresponse().read().decode()
    finally:
        c.close()


def test_console_and_dashboard_run_together(app_factory):
    port = free_port()
    app = app_factory(cols=120, argv=["--port", str(port)])
    app.wait_for(b"21.0%")
    assert f"Web: http://127.0.0.1:{port}".encode() in app.raw
    html = page(port)
    assert "Claude usage" in html and re.search(r">21<", html) and "Alex" not in html and "example.com" not in html
    app.send(b"r")                              # one update for both
    app.wait_for(b"22.0%")
    assert re.search(r">22<", page(port))
    app.send(b"rrrrr")                          # at most one manual update in 3 seconds
    app.pump(0.6)
    app.send(b"q")
    assert app.finish() == 0
    assert b"requests 2 log reads 1" in app.raw and b"Traceback" not in app.raw
    with pytest.raises(OSError):                # the port is free again
        page(port)


def test_logs_are_not_read_until_the_page_is_opened(app_factory):
    app = app_factory(cols=120, argv=["--port", str(free_port())])
    app.wait_for(b"21.0%")
    app.pump(0.6)
    app.send(b"q")
    assert app.finish() == 0 and b"requests 1 log reads 0" in app.raw


def test_busy_port_moves_the_dashboard_to_the_next_one(app_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        taken = s.getsockname()[1]
        app = app_factory(cols=120, argv=["--port", str(taken)])
        app.wait_for(b"21.0%")
        port = int(re.search(rb"Web: http://127\.0\.0\.1:(\d+)", app.raw).group(1))
        assert port != taken and "Claude usage" in page(port)
        app.send(b"q")
        assert app.finish() == 0


def test_two_consoles_get_a_dashboard_each(app_factory):
    want = free_port()
    ports = []
    for _ in range(2):
        app = app_factory(cols=120, argv=["--port", str(want)])
        app.wait_for(b"21.0%")
        ports.append(int(re.search(rb"Web: http://127\.0\.0\.1:(\d+)", app.raw).group(1)))
    assert ports[0] == want != ports[1] and all("Claude usage" in page(p) for p in ports)


def test_unusable_port_leaves_only_the_dashboard_out(app_factory):
    app = app_factory(cols=120, argv=["--port", "99999"])
    app.wait_for(b"21.0%")
    assert "Web: off · can't use port 99999".encode() in app.raw


def test_no_web_starts_no_server(app_factory):
    port = free_port()
    app = app_factory(cols=120, argv=["--no-web", "--port", str(port)])
    app.wait_for(b"21.0%")
    assert b"Web:" not in app.raw
    with pytest.raises(OSError):
        page(port)


def test_sigterm_also_stops_the_dashboard(app_factory):
    port = free_port()
    app = app_factory(cols=120, argv=["--port", str(port)])
    app.wait_for(b"21.0%")
    app.proc.terminate()
    app.finish()
    assert b"Traceback" not in app.raw
    with pytest.raises(OSError):
        page(port)


# --- Setup, saved settings and new versions --------------------------------------------------------

def saved(tmp_path) -> dict:
    file = tmp_path / "settings" / "settings.json"
    return json.loads(file.read_text()) if file.exists() else {}


@pytest.fixture
def own_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_USAGE_SETTINGS", str(tmp_path / "settings" / "settings.json"))


def test_setup_changes_apply_at_once_and_are_saved(app_factory, tmp_path, own_settings):
    app = app_factory(cols=110, rows=24, argv=["--no-web"])
    app.wait_for(b"example.com")
    assert b"alex@example.com" not in app.raw
    app.send(b"\x1bOQ")                          # F2
    app.wait_for(b"Show full email")
    app.send(b"\x1b[B\x1b[B ")                    # down to the email box, change it
    app.pump(0.4)
    app.send(b"\x1b[21~")                        # F10 saves and goes back
    app.wait_for(b"alex@example.com")
    assert saved(tmp_path) == {"show_email": True}
    app.send(b"q")
    assert app.finish() == 0 and b"update checks 0" in app.raw
    again = app_factory(cols=110, rows=24, argv=["--no-web"])
    again.wait_for(b"alex@example.com")           # remembered


def test_setup_cancel_undoes_and_saves_nothing(app_factory, tmp_path, own_settings):
    app = app_factory(cols=110, rows=24, argv=["--no-web"])
    app.wait_for(b"example.com")
    app.send(b"s")
    app.wait_for(b"Mouse")
    app.send(b"\x1b[B ")                          # the mouse goes off at once
    app.wait_for(b"\x1b[?1000l")
    app.send(b"\x1b")                            # Esc: and on again
    app.wait_for(b"\x1b[?1000h")
    app.pump(0.4)
    assert b"F1Help" in ANSI.sub(b"", app.raw[app.raw.rfind(b"\x1b[?1000l"):])
    assert saved(tmp_path) == {}


def test_new_versions_are_looked_for_only_when_wanted(app_factory, tmp_path, own_settings):
    app = app_factory(cols=110, rows=24, argv=["--no-web"])
    app.wait_for(b"21.0%")
    app.pump(0.5)
    assert b"New version" not in app.raw
    app.send(b"s")
    app.wait_for(b"Show full email")
    app.send(b"\x1b[D\x1b[B\x1b[B\x1b[B\x1b[C")    # to the categories, Updates, back to the options
    app.wait_for(b"Tell me about new versions")
    app.send(b"\x1b[B ")                          # install automatically
    app.wait_for(b"1.1.0 available")
    app.send(b"\x1b[21~")
    app.wait_for("New version: 1.1.0 · installs at next start".encode())
    assert saved(tmp_path) == {"update_auto": True, "update_check": True}
    app.send(b"q")
    assert app.finish() == 0 and b"update checks 1" in app.raw


def test_settings_that_cannot_be_saved_keep_setup_open(app_factory, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("CLAUDE_USAGE_SETTINGS", str(tmp_path / "file" / "settings.json"))
    app = app_factory(cols=110, rows=24, argv=["--no-web"])
    app.wait_for(b"example.com")
    app.send(b"s")
    app.wait_for(b"Show full email")
    app.send(b"\x1b[B\x1b[B \x1b[21~")
    app.wait_for(b"can't save the settings")


def test_setup_leaves_an_interval_it_cannot_save_alone(app_factory, tmp_path, own_settings):
    app = app_factory(cols=110, rows=24, argv=["--no-web", "--interval", "10"])
    app.wait_for(b"example.com")
    app.send(b"s")
    app.wait_for(b"Show full email")
    app.send(b"\x1b[B\x1b[B \x1b[21~")            # only the email changes
    app.wait_for(b"alex@example.com")
    app.pump(0.5)
    waits = re.findall(rb"next (?:(\d+)m)?(\d+)s", ANSI.sub(b"", app.raw))
    assert waits and all(m == b"" and int(s) <= 10 for m, s in waits) and saved(tmp_path) == {"show_email": True}
