"""A small terminal UI engine modelled on htop, using raw ANSI escapes (no curses).

Why not curses: Python's curses on macOS links ncurses 6.0 built with mouse
version 1, which has no BUTTON5_PRESSED, so the mouse wheel can scroll up but
never down. We speak to the terminal directly instead and parse xterm SGR mouse
reports ourselves. Stdlib only; the POSIX parts (termios, tty) are imported
lazily inside :class:`Terminal`, so this module imports on any platform.

How the pieces map to htop (https://github.com/htop-dev/htop):

- ``Terminal``    -> CRT.c ``CRT_init`` / ``CRT_done``. htop calls
  ``mousemask(BUTTON1_RELEASED | BUTTON3_RELEASED | BUTTON4_PRESSED |
  BUTTON5_PRESSED)``; we enable the same reports with ``ESC[?1000h`` (button
  press/release tracking) and ``ESC[?1006h`` (SGR encoding). ``CRT_done`` is
  mirrored by :meth:`Terminal.restore`, which runs on every exit path: the
  ``with`` block, SIGTERM and ``atexit``.
- ``Decoder``     -> the ``getch()`` + ``KEY_MOUSE`` handling in
  ScreenManager.c. Like htop, a click fires on button RELEASE, the wheel fires
  on PRESS (buttons 4 and 5).
- ``Panel``       -> Panel.c. Scrolling clamps ``scrollV`` to
  ``[0, size - h]`` (``Panel_onKey`` / ``Panel_draw``).
- ``FunctionBar`` -> FunctionBar.c. ``hit()`` is
  ``FunctionBar_synthesizeEvent``: walk the bar adding each key label and
  function label width until the click column is passed.
- ``Screen``      -> ScreenManager.c ``redraw`` / ``force_redraw``: only rows
  that changed since the last frame are rewritten; a resize or a forced redraw
  clears the screen and repaints every row.

SGR mouse protocol (xterm ``?1006``): the terminal sends
``ESC [ < b ; x ; y M`` for a press and ``ESC [ < b ; x ; y m`` for a release.
``x`` and ``y`` are 1-based (we convert to 0-based). In ``b``, the low two bits
are the button (0 left, 1 middle, 2 right), ``+32`` means motion and ``+64``
means wheel (low bits 0 = wheel up, 1 = wheel down). Modifier bits (4, 8, 16)
are ignored.

Text assumptions: input is UTF-8; widths count code points, so East Asian wide
characters and emoji are counted as one column.
"""
from __future__ import annotations

import atexit
import os
import re
import select
import signal
import sys
from dataclasses import dataclass, field

ESC = "\x1b"
RESET = "\x1b[0m"
BAR_HIGHLIGHT = "\x1b[30;46m"  # black on cyan, htop's FUNCTION_BAR colour

# CSI: ESC [ params(0x30-0x3f)* intermediates(0x20-0x2f)* final(0x40-0x7e)
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_MAX_SEQ = 64  # an "escape sequence" longer than this is junk: drop it


# --------------------------------------------------------------------------- events

@dataclass(frozen=True)
class Key:
    """A key press. ``name`` is a lower-cased printable char or a key name such as "up" or "f10".

    ``text`` is the character as typed ("A" for the key "a"), "" for other keys.
    """
    name: str
    text: str = field(default="", compare=False)


@dataclass(frozen=True)
class Mouse:
    """A mouse event: "click", "right_click", "wheel_up" or "wheel_down" at 0-based (x, y)."""
    kind: str
    x: int
    y: int


# Final bytes of CSI / SS3 sequences without a numeric code.
_LETTER_KEYS = {
    "A": "up", "B": "down", "C": "right", "D": "left",
    "H": "home", "F": "end",
    "P": "f1", "Q": "f2", "R": "f3", "S": "f4",
}
# ESC [ n ~
_TILDE_KEYS = {
    1: "home", 7: "home", 4: "end", 8: "end",
    5: "pgup", 6: "pgdn",
    11: "f1", 12: "f2", 13: "f3", 14: "f4", 15: "f5",
    17: "f6", 18: "f7", 19: "f8", 20: "f9", 21: "f10", 23: "f11", 24: "f12",
}
# Linux console: ESC [ [ A .. E
_LINUX_F = {"A": "f1", "B": "f2", "C": "f3", "D": "f4", "E": "f5"}
_CONTROL_KEYS = {"\r": "enter", "\n": "enter", "\t": "tab", "\x7f": "backspace", "\x08": "backspace"}

_INCOMPLETE = object()  # parser result: need more bytes


def _utf8_len(lead: int) -> int:
    """Expected length of a UTF-8 sequence from its lead byte; 0 if not a valid lead byte."""
    if lead < 0x80:
        return 1
    if 0xC2 <= lead <= 0xDF:
        return 2
    if 0xE0 <= lead <= 0xEF:
        return 3
    if 0xF0 <= lead <= 0xF4:
        return 4
    return 0


class Decoder:
    """Incremental decoder of terminal input bytes into Key/Mouse events.

    Bytes may arrive in any chunking: an escape sequence split across ``feed()``
    calls decodes exactly as if it came whole. A lone ESC stays buffered until more
    bytes arrive or the caller calls :meth:`flush` after a short quiet period.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    @property
    def pending(self) -> bool:
        return bool(self._buf)

    def feed(self, data: bytes) -> list:
        self._buf += data
        events: list = []
        while self._buf:
            result = self._parse_one(self._buf)
            if result is _INCOMPLETE:
                break
            consumed, event = result
            del self._buf[:consumed]
            if event is not None:
                events.append(event)
        return events

    def flush(self) -> list:
        """Resolve what is buffered after a pause: a lone ESC is the Esc key, anything else is dropped."""
        events = [Key("esc")] if bytes(self._buf) == b"\x1b" else []
        self._buf.clear()
        return events

    # One step of the parser: (bytes consumed, event or None) or _INCOMPLETE.
    def _parse_one(self, buf: bytearray):
        b = buf[0]
        if b == 0x1B:
            return self._parse_escape(buf)
        if b < 0x20 or b == 0x7F:
            name = _CONTROL_KEYS.get(chr(b))
            return 1, (Key(name) if name else None)
        n = _utf8_len(b)
        if n == 0:
            return 1, None  # stray continuation byte or invalid lead byte
        if len(buf) < n:
            # Wait for the rest, unless a byte already here can't continue the char.
            if any(c & 0xC0 != 0x80 for c in buf[1:]):
                return 1, None
            return _INCOMPLETE
        try:
            ch = bytes(buf[:n]).decode("utf-8")
        except UnicodeDecodeError:
            return 1, None
        low = ch.lower()
        return n, Key(low if len(low) == 1 else ch, ch)

    def _parse_escape(self, buf: bytearray):
        if len(buf) < 2:
            return _INCOMPLETE
        intro = buf[1]
        if intro == ord("["):
            return self._parse_csi(buf)
        if intro == ord("O"):
            return self._parse_ss3(buf)
        # ESC followed by anything else (Alt+key, or Esc then a key): Esc, then the rest.
        return 1, Key("esc")

    def _parse_ss3(self, buf: bytearray):
        # ESC O [digits;]* final   (the digits are a modifier some terminals add)
        i = 2
        while i < len(buf) and i < _MAX_SEQ:
            c = buf[i]
            if 0x30 <= c <= 0x3F:
                i += 1
                continue
            if 0x40 <= c <= 0x7E:
                final = chr(c)
                if final == "M":
                    return i + 1, Key("enter")  # keypad Enter
                name = _LETTER_KEYS.get(final)
                return i + 1, (Key(name) if name else None)
            return i, None  # malformed: drop the prefix, re-parse from this byte
        if i >= _MAX_SEQ:
            return i, None
        return _INCOMPLETE

    def _parse_csi(self, buf: bytearray):
        i = 2
        while i < len(buf) and i < _MAX_SEQ:
            c = buf[i]
            if 0x20 <= c <= 0x3F:  # parameter or intermediate byte
                i += 1
                continue
            if 0x40 <= c <= 0x7E:
                return self._csi_final(buf, i)
            return i, None  # malformed (e.g. ESC inside): drop the prefix
        if i >= _MAX_SEQ:
            return i, None
        return _INCOMPLETE

    def _csi_final(self, buf: bytearray, i: int):
        params = bytes(buf[2:i]).decode("ascii", "replace")
        final = chr(buf[i])
        end = i + 1
        if params.startswith("<") and final in "Mm":
            return end, _sgr_mouse(params[1:], final)
        if not params and final == "[":
            # Linux console F1-F5: ESC [ [ A..E
            if len(buf) < end + 1:
                return _INCOMPLETE
            name = _LINUX_F.get(chr(buf[end]))
            return end + 1, (Key(name) if name else None)
        if not params and final == "M":
            # Legacy X10 mouse report: ESC [ M cb cx cy (if the terminal ignores ?1006).
            if len(buf) < end + 3:
                return _INCOMPLETE
            cb, cx, cy = buf[end] - 32, buf[end + 1] - 33, buf[end + 2] - 33
            return end + 3, _x10_mouse(cb, cx, cy)
        if final == "~":
            first = params.split(";", 1)[0]
            name = _TILDE_KEYS.get(int(first)) if first.isdigit() else None
            return end, (Key(name) if name else None)
        if final in _LETTER_KEYS and all(ch.isdigit() or ch == ";" for ch in params):
            return end, Key(_LETTER_KEYS[final])
        return end, None  # unknown CSI: swallowed


def _sgr_mouse(params: str, final: str):
    parts = params.split(";")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    b, x, y = (int(p) for p in parts)
    x, y = max(0, x - 1), max(0, y - 1)
    low = b & 3
    if b & 64:  # wheel: reacts on press, like htop's BUTTON4/5_PRESSED
        if final == "M" and low in (0, 1):
            return Mouse("wheel_up" if low == 0 else "wheel_down", x, y)
        return None
    if b & 32:  # motion
        return None
    if final == "m":  # release, like htop's BUTTON1/3_RELEASED
        if low == 0:
            return Mouse("click", x, y)
        if low == 2:
            return Mouse("right_click", x, y)
    return None


def _x10_mouse(cb: int, x: int, y: int):
    x, y = max(0, x), max(0, y)
    if cb & 64:
        low = cb & 3
        if low in (0, 1):
            return Mouse("wheel_up" if low == 0 else "wheel_down", x, y)
        return None
    if cb & 32:
        return None
    if cb & 3 == 3:  # X10 release does not say which button: treat it as a left click
        return Mouse("click", x, y)
    return None


# --------------------------------------------------------------------------- text helpers

def visible_len(s: str) -> int:
    """Length of ``s`` in columns, ignoring ANSI CSI escape sequences (one column per code point)."""
    return len(_CSI_RE.sub("", s))


def _is_reset(seq: str) -> bool:
    return seq in ("\x1b[0m", "\x1b[m")


def fit(s: str, width: int) -> str:
    """Cut ``s`` to ``width`` visible columns and pad it with spaces to exactly ``width``.

    Escape sequences are kept whole. If a colour is still open at the cut (an SGR
    after the last reset), ``ESC[0m`` is appended so it does not leak into the padding
    or the next row.
    """
    if width <= 0:
        return ""
    out: list[str] = []
    cols = 0
    open_style = False
    pos = 0
    n = len(s)
    while pos < n and cols < width:
        if s[pos] == ESC:
            m = _CSI_RE.match(s, pos)
            if m:
                seq = m.group(0)
                out.append(seq)
                if seq.endswith("m"):
                    open_style = not _is_reset(seq)
                pos = m.end()
                continue
        out.append(s[pos])
        cols += 1
        pos += 1
    # Keep escapes that sit right at the cut (e.g. a trailing reset) but no more text.
    while pos < n and s[pos] == ESC:
        m = _CSI_RE.match(s, pos)
        if not m:
            break
        seq = m.group(0)
        out.append(seq)
        if seq.endswith("m"):
            open_style = not _is_reset(seq)
        pos = m.end()
    if open_style:
        out.append(RESET)
    if cols < width:
        out.append(" " * (width - cols))
    return "".join(out)


# --------------------------------------------------------------------------- panel

class Panel:
    """Scrollable list of rows, like htop's Panel. Only scrolls; no selection."""

    def __init__(self, rows: list[str] | None = None, height: int = 0):
        self.rows: list[str] = list(rows) if rows else []
        self.height: int = max(0, int(height))
        self.scroll_v: int = 0

    @property
    def max_scroll(self) -> int:
        return max(0, len(self.rows) - self.height)

    def _clamp(self) -> None:
        # Panel.c: scrollV = CLAMP(scrollV, 0, MAXIMUM(0, size - h))
        self.scroll_v = min(max(0, self.scroll_v), self.max_scroll)

    def set_rows(self, rows: list[str]) -> None:
        self.rows = list(rows)
        self._clamp()

    def set_height(self, height: int) -> None:
        self.height = max(0, int(height))
        self._clamp()

    def scroll(self, delta: int) -> None:
        self.scroll_v += int(delta)
        self._clamp()

    def page(self, direction: int) -> None:
        step = max(1, self.height)
        self.scroll(step if direction > 0 else -step if direction < 0 else 0)

    def home(self) -> None:
        self.scroll_v = 0

    def end(self) -> None:
        self.scroll_v = self.max_scroll

    def visible(self) -> list[str]:
        return self.rows[self.scroll_v:self.scroll_v + self.height]


# --------------------------------------------------------------------------- function bar

class FunctionBar:
    """htop-style bottom bar: key label (plain) followed by a function label (highlighted)."""

    def __init__(self, items: list[tuple[str, str, str]]):
        self.items = [(str(k), str(t), str(a)) for k, t, a in items]

    def render(self, width: int, color: bool = True) -> str:
        if width <= 0:
            return ""
        parts: list[str] = []
        cols = 0
        for key, text, _ in self.items:
            if cols >= width:
                break
            k = key[:width - cols]
            parts.append(k)
            cols += len(k)
            t = text[:width - cols]
            if t:
                parts.append(f"{BAR_HIGHLIGHT}{t}{RESET}" if color else t)
                cols += len(t)
        if cols < width:
            pad = " " * (width - cols)
            parts.append(f"{BAR_HIGHLIGHT}{pad}{RESET}" if color else pad)
        return "".join(parts)

    def hit(self, x: int) -> str | None:
        """Action under 0-based column ``x`` (FunctionBar_synthesizeEvent); None past the last item."""
        if x < 0:
            return None
        pos = 0
        for key, text, action in self.items:
            pos += len(key) + len(text)
            if x < pos:
                return action
        return None


# --------------------------------------------------------------------------- screen

class Screen:
    """Diff renderer: remembers the last frame and rewrites only rows that changed."""

    def __init__(self, write):
        self._write = write
        self._last: list[str] | None = None
        self._size: tuple[int, int] | None = None

    def invalidate(self) -> None:
        self._last = None

    def draw(self, lines: list[str], width: int, height: int, force: bool = False) -> None:
        width, height = max(0, int(width)), max(0, int(height))
        frame = [fit(lines[r] if r < len(lines) else "", width) for r in range(height)]
        full = force or self._last is None or self._size != (width, height)
        out: list[str] = []
        if full:
            out.append("\x1b[0m\x1b[2J")
        for r, row in enumerate(frame):
            if full or row != self._last[r]:
                out.append(f"\x1b[{r + 1};1H{row}")
        self._last = frame
        self._size = (width, height)
        if out:
            self._write("".join(out))


# --------------------------------------------------------------------------- terminal

_ENTER_SEQ = "\x1b[?1049h\x1b[?25l"
_MOUSE_ON = "\x1b[?1000h\x1b[?1006h"
_MOUSE_OFF = "\x1b[?1006l\x1b[?1000l"
_LEAVE_SEQ = "\x1b[?25h\x1b[?1049l"


class Terminal:
    """Raw full-screen terminal session (htop CRT_init / CRT_done). Context manager. POSIX only.

    Restore runs on ``__exit__``, on SIGTERM (then ``SystemExit(143)``) and at
    interpreter exit; it is idempotent. Ctrl-C still raises KeyboardInterrupt
    (ISIG stays on), which unwinds through ``__exit__``.
    """

    def __init__(self, stdin_fd: int | None = None, stdout=None, mouse: bool = True):
        self._stdin_fd = stdin_fd
        self._stdout = stdout
        self.mouse = mouse
        self.resized: bool = False
        self.eof: bool = False  # set when stdin is closed (read() would return b"" at once)
        self._active = False
        self._saved_attrs = None
        self._old_handlers: dict = {}
        self._wake_r: int | None = None
        self._wake_w: int | None = None

    # -- helpers
    @property
    def fd(self) -> int:
        return self._stdin_fd if self._stdin_fd is not None else sys.stdin.fileno()

    @property
    def out(self):
        return self._stdout if self._stdout is not None else sys.stdout

    def write(self, s: str) -> None:
        out = self.out
        out.write(s)
        out.flush()

    def set_mouse(self, on: bool) -> None:
        self.mouse = on
        self.write(_MOUSE_ON if on else _MOUSE_OFF)

    def _on_winch(self, signum, frame) -> None:
        self.resized = True
        if self._wake_w is not None:
            try:
                os.write(self._wake_w, b"\0")  # wake a read() blocked in select()
            except OSError:
                pass

    def _on_term(self, signum, frame) -> None:
        self.restore()
        raise SystemExit(128 + signal.SIGTERM)

    # -- lifecycle
    def __enter__(self) -> "Terminal":
        import termios
        import tty

        fd = self.fd
        self._saved_attrs = termios.tcgetattr(fd)
        self._active = True
        atexit.register(self.restore)
        try:
            tty.setcbreak(fd, termios.TCSANOW)  # no echo, no line buffering; ISIG kept so Ctrl-C works
            attrs = termios.tcgetattr(fd)
            attrs[0] &= ~termios.IXON  # let Ctrl-S / Ctrl-Q through instead of freezing output
            termios.tcsetattr(fd, termios.TCSANOW, attrs)

            self._wake_r, self._wake_w = os.pipe()
            os.set_blocking(self._wake_r, False)
            os.set_blocking(self._wake_w, False)
            for sig, handler in ((signal.SIGWINCH, self._on_winch), (signal.SIGTERM, self._on_term)):
                try:
                    self._old_handlers[sig] = signal.signal(sig, handler)
                except ValueError:  # not the main thread: no signal handlers
                    pass

            self.write(_ENTER_SEQ + (_MOUSE_ON if self.mouse else ""))
        except BaseException:
            self.restore()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.restore()

    def restore(self) -> None:
        """Undo everything ``__enter__`` did (htop CRT_done). Safe to call any number of times."""
        if not self._active:
            return
        self._active = False
        try:
            atexit.unregister(self.restore)
        except Exception:
            pass
        try:
            self.write("\x1b[0m" + (_MOUSE_OFF if self.mouse else "") + _LEAVE_SEQ)
        except Exception:
            pass
        try:
            import termios
            termios.tcsetattr(self.fd, termios.TCSANOW, self._saved_attrs)
        except Exception:
            pass
        for sig, old in self._old_handlers.items():
            try:
                signal.signal(sig, old if old is not None else signal.SIG_DFL)
            except Exception:
                pass
        self._old_handlers = {}
        for pfd in (self._wake_r, self._wake_w):
            if pfd is not None:
                try:
                    os.close(pfd)
                except OSError:
                    pass
        self._wake_r = self._wake_w = None

    # -- I/O
    def size(self) -> tuple[int, int]:
        """(columns, rows) of the terminal, (80, 24) if it can't be found."""
        fds = []
        try:
            fds.append(self.out.fileno())
        except Exception:
            pass
        try:
            fds.append(self.fd)
        except Exception:
            pass
        for fd in fds:
            try:
                cols, rows = os.get_terminal_size(fd)
            except (OSError, ValueError):
                continue
            if cols > 0 and rows > 0:
                return cols, rows
        return 80, 24

    def read(self, timeout: float) -> bytes:
        """Wait up to ``timeout`` seconds for input; return what is available or b"".

        A SIGWINCH ends the wait early (``resized`` is then True). Returns b"" and
        sets ``eof`` if stdin is closed.
        """
        fd = self.fd
        watch = [fd] + ([self._wake_r] if self._wake_r is not None else [])
        try:
            ready, _, _ = select.select(watch, [], [], max(0.0, timeout))
        except (OSError, ValueError):
            return b""
        if self._wake_r is not None and self._wake_r in ready:
            try:
                while os.read(self._wake_r, 64):
                    pass
            except OSError:
                pass
        if fd in ready:
            try:
                data = os.read(fd, 4096)
            except OSError:
                data = b""
            if not data:
                self.eof = True
            return data
        return b""
