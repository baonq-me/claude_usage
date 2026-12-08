"""Terminal engine: decoder, panel, function bar, screen, terminal.

Checks: Terminal engine: key/F-key/SGR mouse decoding (every split point), `Panel` scroll
clamp, `FunctionBar` hit/render, `fit`/`visible_len`, diff `Screen`, `Terminal`
enter/restore on a pty (SIGWINCH, SIGTERM, handlers put back).
"""
import os
import re
import signal
import sys
import termios
import time

import pytest

from claude_usage import tui
from claude_usage.tui import Decoder, FunctionBar, Key, Mouse, Panel, Screen, fit, visible_len

E = b"\x1b"


def decode(data: bytes) -> list:
    d = Decoder()
    return d.feed(data) + d.flush()


# --------------------------------------------------------------------------- Decoder

@pytest.mark.parametrize("data,name", [
    (b"q", "q"), (b"Q", "q"), (b"r", "r"), (b"L", "l"), (b"?", "?"), (b"1", "1"), (b" ", " "),
    (b"\r", "enter"), (b"\n", "enter"), (b"\t", "tab"), (b"\x7f", "backspace"), (b"\x08", "backspace"),
    (E + b"[A", "up"), (E + b"[B", "down"), (E + b"[C", "right"), (E + b"[D", "left"),
    (E + b"OA", "up"), (E + b"OB", "down"), (E + b"OC", "right"), (E + b"OD", "left"),
    (E + b"[H", "home"), (E + b"[F", "end"), (E + b"[1~", "home"), (E + b"[4~", "end"),
    (E + b"[7~", "home"), (E + b"[8~", "end"), (E + b"OH", "home"), (E + b"OF", "end"),
    (E + b"[5~", "pgup"), (E + b"[6~", "pgdn"),
    (E + b"OM", "enter"),
])
def test_keys(data, name):
    assert decode(data) == [Key(name)]


F_KEYS = [
    ("f1", [b"OP", b"[11~"]), ("f2", [b"OQ", b"[12~"]), ("f3", [b"OR", b"[13~"]), ("f4", [b"OS", b"[14~"]),
    ("f5", [b"[15~"]), ("f6", [b"[17~"]), ("f7", [b"[18~"]), ("f8", [b"[19~"]), ("f9", [b"[20~"]),
    ("f10", [b"[21~"]), ("f11", [b"[23~"]), ("f12", [b"[24~"]),
]


@pytest.mark.parametrize("name,forms", F_KEYS)
def test_function_keys_all_forms(name, forms):
    for form in forms:
        assert decode(E + form) == [Key(name)], form


@pytest.mark.parametrize("data,name", [
    (E + b"[1;2P", "f1"), (E + b"[1;5Q", "f2"), (E + b"[1;3R", "f3"), (E + b"[1;2S", "f4"),
    (E + b"[15;2~", "f5"), (E + b"[21;5~", "f10"), (E + b"[24;6~", "f12"),
    (E + b"[1;5A", "up"), (E + b"[1;2D", "left"), (E + b"[5;5~", "pgup"), (E + b"O2P", "f1"),
    (E + b"[[A", "f1"), (E + b"[[E", "f5"),
])
def test_modifier_and_variant_forms(data, name):
    assert decode(data) == [Key(name)]


@pytest.mark.parametrize("data,event", [
    (E + b"[<64;10;5M", Mouse("wheel_up", 9, 4)),
    (E + b"[<65;1;1M", Mouse("wheel_down", 0, 0)),
    (E + b"[<68;3;3M", Mouse("wheel_up", 2, 2)),  # shift modifier ignored
    (E + b"[<0;12;24m", Mouse("click", 11, 23)),
    (E + b"[<2;80;1m", Mouse("right_click", 79, 0)),
    (E + b"[<16;5;5m", Mouse("click", 4, 4)),  # ctrl modifier ignored
    (E + b"[<0;200;100m", Mouse("click", 199, 99)),
])
def test_sgr_mouse(data, event):
    assert decode(data) == [event]


@pytest.mark.parametrize("data", [
    E + b"[<0;5;5M",    # left press (htop reacts on release)
    E + b"[<1;5;5M",    # middle press
    E + b"[<1;5;5m",    # middle release
    E + b"[<2;5;5M",    # right press
    E + b"[<32;5;5M",   # drag motion
    E + b"[<35;5;5M",   # motion, no button
    E + b"[<64;5;5m",   # wheel "release"
    E + b"[<66;5;5M",   # wheel left/right
    E + b"[<0;5M",      # malformed
    E + b"[<0;1;2;3M",  # malformed (4 params)
])
def test_sgr_mouse_ignored(data):
    assert decode(data) == []


def test_x10_mouse_fallback():
    # ESC [ M cb cx cy, values offset by 32 and 1-based.
    assert decode(E + b"[M" + bytes([32 + 64, 33 + 4, 33 + 2])) == [Mouse("wheel_up", 4, 2)]
    assert decode(E + b"[M" + bytes([32 + 65, 33, 33])) == [Mouse("wheel_down", 0, 0)]
    assert decode(E + b"[M" + bytes([32 + 3, 33 + 7, 33 + 1])) == [Mouse("click", 7, 1)]
    assert decode(E + b"[M" + bytes([32 + 0, 40, 40])) == []


STREAM = (
    b"q" + E + b"[A" + E + b"[<64;3;4M" + b"\xc3\xa9" + E + b"[15;2~" + E + b"OP"
    + E + b"[<0;7;9m" + E + b"[99Z" + b"\r" + E + b"[<65;1;2M" + E + b"[6~" + b"\xe2\x82\xac" + b"L"
    + E + b"[<2;3;3m" + E + b"[21~" + E + b"[M" + bytes([96, 40, 40]) + b"\t"
)
STREAM_EVENTS = [
    Key("q"), Key("up"), Mouse("wheel_up", 2, 3), Key("é"), Key("f5"), Key("f1"),
    Mouse("click", 6, 8), Key("enter"), Mouse("wheel_down", 0, 1), Key("pgdn"), Key("€"), Key("l"),
    Mouse("right_click", 2, 2), Key("f10"), Mouse("wheel_up", 7, 7), Key("tab"),
]


def test_mixed_stream_in_one_feed():
    d = Decoder()
    assert d.feed(STREAM) == STREAM_EVENTS
    assert not d.pending


def test_every_split_point_decodes_the_same():
    for cut in range(len(STREAM) + 1):
        d = Decoder()
        events = d.feed(STREAM[:cut]) + d.feed(STREAM[cut:]) + d.flush()
        assert events == STREAM_EVENTS, f"split at {cut}"


def test_byte_by_byte_decodes_the_same():
    d = Decoder()
    events = []
    for i in range(len(STREAM)):
        events += d.feed(STREAM[i:i + 1])
    assert events + d.flush() == STREAM_EVENTS


def test_every_pair_of_split_points():
    s = E + b"[<64;10;20M" + E + b"[15;2~" + b"\xe2\x82\xac"
    want = [Mouse("wheel_up", 9, 19), Key("f5"), Key("€")]
    for i in range(len(s) + 1):
        for j in range(i, len(s) + 1):
            d = Decoder()
            assert d.feed(s[:i]) + d.feed(s[i:j]) + d.feed(s[j:]) + d.flush() == want, (i, j)


def test_lone_esc_pending_until_flush():
    d = Decoder()
    assert d.feed(E) == []
    assert d.pending
    assert d.flush() == [Key("esc")]
    assert not d.pending
    assert d.flush() == []


def test_esc_then_key_is_esc_and_key():
    assert decode(E + b"q") == [Key("esc"), Key("q")]
    assert decode(E + E) == [Key("esc"), Key("esc")]


def test_incomplete_sequence_pending_and_dropped_on_flush():
    d = Decoder()
    assert d.feed(E + b"[1") == []
    assert d.pending
    assert d.flush() == []
    assert not d.pending
    assert d.feed(b"x") == [Key("x")]  # the leftover "1" never leaks


@pytest.mark.parametrize("data", [
    E + b"[2~", E + b"[3~", E + b"[99~", E + b"[Z", E + b"[?1;2c", E + b"[200~", E + b"OZ", E + b"[>0;276;0c",
])
def test_unknown_sequences_swallowed(data):
    assert decode(data) == []
    assert decode(data + b"x") == [Key("x")]


def test_utf8_chars():
    assert decode("é".encode()) == [Key("é")]
    assert decode("É".encode()) == [Key("é")]
    assert decode("中".encode()) == [Key("中")]
    assert decode("😀".encode()) == [Key("😀")]
    d = Decoder()
    assert d.feed(b"\xe4") == []
    assert d.pending
    assert d.feed(b"\xb8\xad") == [Key("中")]


@pytest.mark.parametrize("junk", [
    b"\xff\xfe\x80", b"\xc3", b"\xc3q", b"\xe2\x82", E + b"[" + b"1" * 200 + b"q",
    E + b"[\x01A", bytes(range(256)), E + b"[<", E + b"O", b"\x00\x01\x02",
])
def test_junk_does_not_crash(junk):
    d = Decoder()
    events = d.feed(junk) + d.flush()
    assert all(isinstance(e, (Key, Mouse)) for e in events)
    assert not d.pending
    # The decoder still works afterwards.
    assert d.feed(E + b"[A") == [Key("up")]


def test_invalid_utf8_lead_then_ascii_keeps_ascii():
    assert decode(b"\xc3q") == [Key("q")]


# --------------------------------------------------------------------------- Panel

ROWS = [f"row {i}" for i in range(20)]


def test_panel_scroll_clamps_both_ends():
    p = Panel(ROWS, 5)
    assert p.max_scroll == 15
    p.scroll(-3)
    assert p.scroll_v == 0
    p.scroll(4)
    assert p.scroll_v == 4
    assert p.visible() == ROWS[4:9]
    p.scroll(100)
    assert p.scroll_v == 15
    assert p.visible() == ROWS[15:20]
    p.scroll(-1)
    assert p.scroll_v == 14


def test_panel_fewer_rows_than_height():
    p = Panel(ROWS[:3], 10)
    assert p.max_scroll == 0
    p.scroll(5)
    p.page(1)
    p.end()
    assert p.scroll_v == 0
    assert p.visible() == ROWS[:3]


def test_panel_page_home_end():
    p = Panel(ROWS, 6)
    p.page(1)
    assert p.scroll_v == 6
    p.page(1)
    assert p.scroll_v == 12
    p.page(1)
    assert p.scroll_v == 14
    p.page(-1)
    assert p.scroll_v == 8
    p.home()
    assert p.scroll_v == 0
    p.end()
    assert p.scroll_v == 14
    p.page(-1)
    p.page(-1)
    p.page(-1)
    assert p.scroll_v == 0


def test_panel_set_rows_shrinking_clamps():
    p = Panel(ROWS, 5)
    p.end()
    p.set_rows(ROWS[:8])
    assert p.scroll_v == 3
    p.set_rows(ROWS[:2])
    assert p.scroll_v == 0
    p.set_rows(ROWS)
    assert p.scroll_v == 0  # growing keeps the position


def test_panel_set_rows_keeps_scroll():
    p = Panel(ROWS, 5)
    p.scroll(7)
    p.set_rows([r + "!" for r in ROWS])
    assert p.scroll_v == 7


def test_panel_set_height():
    p = Panel(ROWS, 5)
    p.end()
    p.set_height(10)
    assert p.scroll_v == 10
    assert len(p.visible()) == 10
    p.set_height(30)
    assert p.scroll_v == 0
    p.set_height(-4)
    assert p.height == 0


def test_panel_height_zero():
    p = Panel(ROWS)
    assert p.height == 0
    assert p.visible() == []
    assert p.max_scroll == 20
    p.page(1)  # at least one row
    assert p.scroll_v == 1
    p.page(-1)
    assert p.scroll_v == 0
    p.end()
    assert p.scroll_v == 20


def test_panel_empty():
    p = Panel()
    assert p.rows == [] and p.visible() == [] and p.max_scroll == 0
    p.scroll(3)
    assert p.scroll_v == 0


# --------------------------------------------------------------------------- FunctionBar

ITEMS = [("F1", "Help  ", "help"), ("F2", "Login ", "login"), ("F5", "Refresh", "refresh"),
         ("F9", "Raw ", "raw"), ("F10", "Quit", "quit")]


def test_function_bar_hit_at_every_boundary():
    bar = FunctionBar(ITEMS)
    x = 0
    for key, text, action in ITEMS:
        w = len(key) + len(text)
        assert bar.hit(x) == action           # first column of the item
        assert bar.hit(x + len(key)) == action  # first column of its text
        assert bar.hit(x + w - 1) == action     # last column
        x += w
    assert bar.hit(x) is None
    assert bar.hit(x + 50) is None
    assert bar.hit(-1) is None


def test_function_bar_hit_every_column():
    bar = FunctionBar(ITEMS)
    expected = []
    for key, text, action in ITEMS:
        expected += [action] * (len(key) + len(text))
    for x, action in enumerate(expected):
        assert bar.hit(x) == action


@pytest.mark.parametrize("width", [1, 2, 5, 10, 30, 39, 40, 41, 80, 200])
def test_function_bar_render_width(width):
    bar = FunctionBar(ITEMS)
    plain = bar.render(width, color=False)
    assert len(plain) == width
    assert "\x1b" not in plain
    colored = bar.render(width)
    assert visible_len(colored) == width
    assert re.sub(r"\x1b\[[0-9;]*m", "", colored) == plain


def test_function_bar_render_content():
    bar = FunctionBar(ITEMS)
    total = sum(len(k) + len(t) for k, t, _ in ITEMS)
    plain = bar.render(total + 5, color=False)
    assert plain == "F1Help  F2Login F5RefreshF9Raw F10Quit     "
    colored = bar.render(total + 5)
    assert colored.startswith("F1\x1b[30;46mHelp  \x1b[0mF2\x1b[30;46mLogin \x1b[0m")
    assert colored.endswith("\x1b[30;46m     \x1b[0m")  # padded with the highlight, like htop


def test_function_bar_truncated():
    bar = FunctionBar(ITEMS)
    assert bar.render(5, color=False) == "F1Hel"
    colored = bar.render(5)
    assert colored == "F1\x1b[30;46mHel\x1b[0m"
    assert bar.render(1, color=False) == "F"
    assert bar.render(0) == ""


# --------------------------------------------------------------------------- visible_len / fit

def test_visible_len():
    assert visible_len("") == 0
    assert visible_len("abc") == 3
    assert visible_len("\x1b[1;31mred\x1b[0m!") == 4
    assert visible_len("\x1b[2J\x1b[3;1Hx\x1b[K") == 1


def test_fit_pads():
    assert fit("ab", 5) == "ab   "
    assert fit("", 3) == "   "
    assert fit("abc", 3) == "abc"
    assert fit("abc", 0) == ""


def test_fit_truncates_plain():
    assert fit("abcdef", 4) == "abcd"


def test_fit_keeps_escapes_and_resets_when_cut_inside_color():
    s = "ab\x1b[31mcdef\x1b[0mgh"
    out = fit(s, 4)
    assert out == "ab\x1b[31mcd\x1b[0m"
    assert visible_len(out) == 4


def test_fit_closed_color_not_reset_twice():
    s = "\x1b[31mab\x1b[0mcdef"
    assert fit(s, 3) == "\x1b[31mab\x1b[0mc"
    assert fit("\x1b[31mab\x1b[0m", 2) == "\x1b[31mab\x1b[0m"


def test_fit_pads_after_closing_open_color():
    out = fit("\x1b[32mok", 5)
    assert out == "\x1b[32mok\x1b[0m   "
    assert visible_len(out) == 5


# --------------------------------------------------------------------------- Screen

POS = re.compile(r"\x1b\[(\d+);1H")


class Sink:
    def __init__(self):
        self.chunks = []

    def __call__(self, s):
        self.chunks.append(s)

    def take(self) -> str:
        out = "".join(self.chunks)
        self.chunks.clear()
        return out


def rows_written(out: str) -> list[int]:
    return [int(m) for m in POS.findall(out)]


def test_screen_first_draw_full():
    sink = Sink()
    s = Screen(sink)
    s.draw(["a", "b", "c"], 10, 4)
    out = sink.take()
    assert "\x1b[2J" in out
    assert rows_written(out) == [1, 2, 3, 4]
    assert "\x1b[1;1Ha         " in out
    assert "\x1b[4;1H          " in out  # missing rows are blank


def test_screen_identical_draw_writes_nothing():
    sink = Sink()
    s = Screen(sink)
    s.draw(["a", "b"], 10, 3)
    sink.take()
    s.draw(["a", "b"], 10, 3)
    assert sink.take() == ""


def test_screen_rewrites_only_changed_rows():
    sink = Sink()
    s = Screen(sink)
    s.draw(["a", "b", "c", "d"], 10, 4)
    sink.take()
    s.draw(["a", "B", "c", "D"], 10, 4)
    out = sink.take()
    assert "\x1b[2J" not in out
    assert rows_written(out) == [2, 4]
    assert "\x1b[2;1HB         " in out


def test_screen_extra_lines_ignored_and_fit_applied():
    sink = Sink()
    s = Screen(sink)
    s.draw(["x" * 30, "b", "c", "d", "e"], 8, 2)
    out = sink.take()
    assert rows_written(out) == [1, 2]
    assert "x" * 9 not in out
    assert "\x1b[1;1H" + "x" * 8 in out


def test_screen_size_change_forces_full():
    sink = Sink()
    s = Screen(sink)
    s.draw(["a", "b"], 10, 2)
    sink.take()
    s.draw(["a", "b"], 12, 2)
    out = sink.take()
    assert "\x1b[2J" in out and rows_written(out) == [1, 2]
    s.draw(["a", "b"], 12, 3)
    out = sink.take()
    assert "\x1b[2J" in out and rows_written(out) == [1, 2, 3]


def test_screen_invalidate_and_force():
    sink = Sink()
    s = Screen(sink)
    s.draw(["a"], 5, 2)
    sink.take()
    s.invalidate()
    s.draw(["a"], 5, 2)
    out = sink.take()
    assert "\x1b[2J" in out and rows_written(out) == [1, 2]
    s.draw(["a"], 5, 2, force=True)
    out = sink.take()
    assert "\x1b[2J" in out and rows_written(out) == [1, 2]
    s.draw(["a"], 5, 2)
    assert sink.take() == ""


# --------------------------------------------------------------------------- Terminal

pytestmark_posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")


def attrs(fd: int) -> list:
    """termios attributes minus PENDIN, a status bit the kernel may set by itself on a mode change."""
    a = termios.tcgetattr(fd)
    a[3] &= ~getattr(termios, "PENDIN", 0)
    return a


def drain(fd: int, wait: float = 0.5) -> bytes:
    """Read everything the terminal wrote to the pty master."""
    import select
    out = b""
    deadline = time.monotonic() + wait
    while True:
        r, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()) if not out else 0.02)
        if not r:
            return out
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            return out
        if not chunk:
            return out
        out += chunk


@pytest.fixture
def pty_pair():
    import pty
    master, slave = pty.openpty()
    out = os.fdopen(os.dup(slave), "w", encoding="utf-8")
    yield master, slave, out
    out.close()
    os.close(master)
    os.close(slave)


ENTER = b"\x1b[?1049h\x1b[?25l"
MOUSE_ON = b"\x1b[?1000h\x1b[?1006h"
MOUSE_OFF = b"\x1b[?1006l\x1b[?1000l"
LEAVE = b"\x1b[?25h\x1b[?1049l"


@pytestmark_posix
def test_terminal_enter_exit_sequences_and_termios(pty_pair):
    master, slave, out = pty_pair
    import fcntl
    import struct
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    before = attrs(slave)
    with tui.Terminal(stdin_fd=slave, stdout=out) as term:
        entered = drain(master)
        assert entered == ENTER + MOUSE_ON
        during = termios.tcgetattr(slave)
        assert not during[3] & termios.ECHO
        assert not during[3] & termios.ICANON
        assert during[3] & termios.ISIG  # Ctrl-C still raises KeyboardInterrupt
        assert term.size() == (100, 30)
    left = drain(master)
    assert left.endswith(MOUSE_OFF + LEAVE)
    assert left.index(MOUSE_OFF) < left.index(b"\x1b[?25h") < left.index(b"\x1b[?1049l")
    assert attrs(slave) == before


@pytestmark_posix
def test_terminal_without_mouse(pty_pair):
    master, slave, out = pty_pair
    with tui.Terminal(stdin_fd=slave, stdout=out, mouse=False):
        entered = drain(master)
    left = drain(master)
    assert entered == ENTER
    assert b"?1000" not in entered + left and b"?1006" not in entered + left
    assert left.endswith(LEAVE)


@pytestmark_posix
def test_terminal_restore_idempotent(pty_pair):
    master, slave, out = pty_pair
    before = attrs(slave)
    term = tui.Terminal(stdin_fd=slave, stdout=out)
    term.restore()  # before enter: no-op
    assert drain(master, 0.05) == b""
    with term:
        drain(master)
        term.restore()
        first = drain(master)
        term.restore()
        assert drain(master, 0.05) == b""
    assert drain(master, 0.05) == b""
    assert first.endswith(MOUSE_OFF + LEAVE)
    assert attrs(slave) == before


@pytestmark_posix
def test_terminal_restores_on_exception(pty_pair):
    master, slave, out = pty_pair
    before = attrs(slave)
    with pytest.raises(RuntimeError):
        with tui.Terminal(stdin_fd=slave, stdout=out):
            drain(master)
            raise RuntimeError("boom")
    assert drain(master).endswith(LEAVE)
    assert attrs(slave) == before


@pytestmark_posix
def test_terminal_read(pty_pair):
    master, slave, out = pty_pair
    with tui.Terminal(stdin_fd=slave, stdout=out) as term:
        drain(master)
        t0 = time.monotonic()
        assert term.read(0.05) == b""
        assert time.monotonic() - t0 >= 0.04
        sent = b"q\x1b[<64;3;4M"
        os.write(master, sent)
        data = b""
        deadline = time.monotonic() + 1
        while len(data) < len(sent) and time.monotonic() < deadline:
            data += term.read(0.2)
        assert data == sent
        assert Decoder().feed(data) == [Key("q"), Mouse("wheel_up", 2, 3)]


@pytestmark_posix
def test_terminal_resized_flag_and_wakeup(pty_pair):
    master, slave, out = pty_pair
    with tui.Terminal(stdin_fd=slave, stdout=out) as term:
        assert term.resized is False
        os.kill(os.getpid(), signal.SIGWINCH)
        t0 = time.monotonic()
        assert term.read(2.0) == b""  # the resize ends the wait early
        assert time.monotonic() - t0 < 1.0
        assert term.resized is True


@pytestmark_posix
def test_terminal_signal_handlers_restored(pty_pair):
    master, slave, out = pty_pair

    def winch(*a):
        pass

    def term_handler(*a):
        pass

    old_winch = signal.signal(signal.SIGWINCH, winch)
    old_term = signal.signal(signal.SIGTERM, term_handler)
    try:
        with tui.Terminal(stdin_fd=slave, stdout=out):
            assert signal.getsignal(signal.SIGWINCH) is not winch
            assert signal.getsignal(signal.SIGTERM) is not term_handler
        assert signal.getsignal(signal.SIGWINCH) is winch
        assert signal.getsignal(signal.SIGTERM) is term_handler
    finally:
        signal.signal(signal.SIGWINCH, old_winch)
        signal.signal(signal.SIGTERM, old_term)


@pytestmark_posix
def test_terminal_sigterm_restores_then_exits_143(pty_pair):
    master, slave, out = pty_pair
    before = attrs(slave)
    old_term = signal.getsignal(signal.SIGTERM)
    with pytest.raises(SystemExit) as exc:
        with tui.Terminal(stdin_fd=slave, stdout=out):
            drain(master)
            handler = signal.getsignal(signal.SIGTERM)
            handler(signal.SIGTERM, None)
    assert exc.value.code == 143
    assert drain(master).endswith(MOUSE_OFF + LEAVE)
    assert attrs(slave) == before
    assert signal.getsignal(signal.SIGTERM) == old_term


def test_terminal_size_fallback():
    class NoTty:
        def fileno(self):
            raise OSError("no fd")

        def write(self, s):
            pass

        def flush(self):
            pass

    r, w = os.pipe()
    try:
        assert tui.Terminal(stdin_fd=r, stdout=NoTty()).size() == (80, 24)
    finally:
        os.close(r)
        os.close(w)


def test_module_has_no_curses():
    assert "curses" not in tui.__dict__
