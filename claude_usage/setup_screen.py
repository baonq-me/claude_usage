"""The Setup screen (F2) after htop's: categories on the left, options on the right.

`Setup.render` gives the rows and `Setup.handle` takes one key or mouse event and answers with
an action for the owner (console.py). Pure: no files, no network, no clock. The owner applies
live changes, saves `changed` and runs the check for a new version.
"""
import datetime as dt
import re
import textwrap
from dataclasses import dataclass

from . import settings, tui, views
from .shapes import UpdateInfo

CATEGORIES = ("Display", "Alerts", "Dashboard", "Updates")
PAGES = {"Display": ("interval", "mouse", "show_email"), "Alerts": ("method",),
         "Dashboard": ("web", "port", "data_dir", "machine"), "Updates": ("update_check", "update_auto")}
LABELS = {"interval": "Update every", "mouse": "Mouse", "show_email": "Show full email", "method": "Method",
          "web": "Run the web dashboard", "port": "Port", "data_dir": "Data folder", "machine": "Machine name",
          "update_check": "Tell me about new versions", "update_auto": "Install updates automatically"}
METHODS = {"pace": "you keep going as fast as now", "routine": "your usual week, from local logs",
           "odds": "similar past windows, from local logs", "all": "two of the three must agree"}
INTERVALS = (60, 120, 300, 600, 900, 1800, 3600)
CHECK, NOTES = "check", "notes"     # the two buttons on the Updates page

LEFT = 16           # width of the category pane
TWO_PANES = 52      # below this width only the pane in use is shown
METERS = 72         # below this width there are no meters
BODY = 8            # rows of the longest page; the meters need this much room below them
EDIT_MAX = 2000

_MOVE, _PANE, _CHANGE = ("↑↓", "Move  ", "down"), ("←→", "Pane  ", "tab"), ("Space", "Change", " ")
_SAVE, _CANCEL = ("F10", "Save  ", "f10"), ("Esc", "Cancel", "esc")
# Each action is a key name. The first bar that fits is used.
_BARS = [[_MOVE, _PANE, _CHANGE, _SAVE, _CANCEL], [_CHANGE, _SAVE, _CANCEL], [_SAVE, _CANCEL]]
_EDIT_BARS = [[("Enter", "Accept", "enter"), ("Esc", "Leave ", "esc"), _SAVE],
              [("Enter", "OK ", "enter"), ("Esc", "Leave ", "esc")]]
_NOTES_BARS = [[("↑↓", "Scroll", "down"), _SAVE, ("Esc", "Back  ", "esc")], [_SAVE, ("Esc", "Back  ", "esc")]]

_SGR = re.compile(r"(\x1b\[[0-9;]*m)")


@dataclass(frozen=True)
class Part:
    text: str
    style: str = ""             # "", "dim", "bold", "cyan", "yellow", "red" or "on"
    act: int = 0                # a click here: 1 activates or steps forward, -1 steps back
    key: str | None = None      # a button: only this part is selected, not the whole row


@dataclass(frozen=True)
class Row:
    parts: tuple[Part, ...] = ()
    key: str | None = None      # the option on this row


def _plain(text: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in text)


def _safe(text: object, limit: int = views.MESSAGE_MAX) -> str:
    """One line without escape, control or invisible formatting characters."""
    return _plain(views.clean_message(text, limit))


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 1] + "…" if width > 0 else ""


def _safe_styled(line: str, st: views.Style) -> str:
    """A line made by views.py: its colours stay, nothing else that is not text does."""
    return "".join(_plain(p) if i % 2 == 0 else p if st.on else "" for i, p in enumerate(_SGR.split(line)))


def _paint(st: views.Style, style: str, text: str) -> str:
    return st.level(0, text) if style == "on" else getattr(st, style)(text) if style else text


def _reverse(st: views.Style, text: str) -> str:
    return f"\x1b[7m{text}{tui.RESET}" if st.on and text else text


def _first(at: int, rows: int, room: int) -> int:
    """The first row to show so that row `at` is visible."""
    return max(0, min(at - room + 1, rows - room))


def _when(at: float | None, now: float) -> str:
    if at is None:
        return "never"
    try:
        then, today = dt.datetime.fromtimestamp(at), dt.datetime.fromtimestamp(now)
        return f"today {then:%H:%M}" if then.date() == today.date() else f"{then:%Y-%m-%d %H:%M}"
    except (OverflowError, OSError, ValueError):
        return "unknown"


class Setup:
    """The state of the open Setup screen."""

    def __init__(self, values: dict[str, object], set_by: dict[str, str], start: str = "Display"):
        self.values: dict[str, object] = {}
        for name, field in settings.FIELDS.items():
            try:
                self.values[name] = settings.clean(name, values.get(name, field.default))
            except (ValueError, TypeError):
                self.values[name] = field.default
        self.message = ""
        self._start = dict(self.values)
        self._set_by = dict(set_by)
        self._category = start if start in CATEGORIES else CATEGORIES[0]
        self._item = PAGES[self._category][0]
        self._in_options = True
        self._edit: str | None = None       # the text being typed
        self._bad = ""                      # why it was refused
        self._notes = False                 # showing the release notes
        self._scroll = self._scroll_max = 0
        self._page = 1                      # visible rows of the notes
        self._size: tuple[int, int] | None = None       # of the last frame; its clickable areas:
        self._hits: list[tuple[int, int, int, str, str, int]] = []  # y, from x, to x, kind, name, act
        self._bar = tui.FunctionBar([])

    @property
    def changed(self) -> dict[str, object]:
        """The settings that differ from the start: what to save."""
        return {name: v for name, v in self.values.items() if v != self._start[name]}

    # --- input ----------------------------------------------------------------------------------

    def handle(self, event, info: UpdateInfo, width: int, height: int) -> str | None:
        """Take one tui.Key or tui.Mouse. Returns None, "changed", "save", "cancel" or "check"."""
        self.message = ""
        self._sync(info)
        if self._size != (width, height):   # not drawn at this size yet
            self._compose([], info, width, height, views.Style(False), False, 0.0)
        if isinstance(event, tui.Mouse):
            return self._mouse(event, info, height)
        if isinstance(event, tui.Key):
            return self._key(event.name, info)
        return None

    def _items(self, info: UpdateInfo) -> list[str]:
        items = list(PAGES[self._category])
        if self._category == "Updates":
            items += [CHECK] + ([NOTES] if info.newer and info.notes else [])
        return items

    def _sync(self, info: UpdateInfo) -> None:
        """`info` can change between calls: keep the selection on something that is there."""
        items = self._items(info)
        if self._item not in items:
            self._item = items[0]
        if NOTES not in items:
            self._notes = False

    def _key(self, name: str, info: UpdateInfo) -> str | None:
        if self._edit is not None:
            return self._edit_key(name)
        if name == "f10":
            return "save"
        if name in ("esc", "q"):
            if not self._notes:
                return "cancel"
            self._notes = False
        elif self._notes:
            step = {"up": -1, "down": 1, "pgup": -self._page, "pgdn": self._page,
                    "home": -self._scroll_max, "end": self._scroll_max}.get(name, 0)
            self._scroll = min(max(0, self._scroll + step), self._scroll_max)
            if name in ("left", "tab"):
                self._notes = self._in_options = False
        elif name in ("left", "right", "tab"):
            self._in_options = name == "right" or name == "tab" and not self._in_options
        elif name in ("up", "down", "home", "end"):
            self._move(name, info)
        elif name in (" ", "enter"):
            if self._in_options:
                return self._activate(self._item, info)
            self._in_options = True
        elif name in ("+", "-") and self._in_options:
            return self._step(self._item, 1 if name == "+" else -1)
        return None

    def _move(self, name: str, info: UpdateInfo) -> None:
        names = self._items(info) if self._in_options else list(CATEGORIES)
        at = names.index(self._item if self._in_options else self._category)
        at = {"up": max(0, at - 1), "down": min(len(names) - 1, at + 1), "home": 0, "end": len(names) - 1}[name]
        if self._in_options:
            self._item = names[at]
        else:
            self._open(names[at])

    def _open(self, category: str) -> None:
        if category != self._category:
            self._category, self._item = category, PAGES[category][0]
        self._notes = False

    def _edit_key(self, name: str) -> str | None:
        number = settings.FIELDS[self._item].kind == "int"
        if name == "esc":
            self._edit = None
        elif name in ("enter", "f10"):
            done = self._accept()
            return "save" if name == "f10" and self._edit is None else done
        elif name == "backspace":
            self._edit, self._bad = self._edit[:-1], ""
        elif len(name) == 1 and name.isprintable() and (not number or name in "0123456789"):
            self._edit, self._bad = (self._edit + name)[:EDIT_MAX], ""
        return None

    def _accept(self) -> str | None:
        """Take over the typed text, or keep the editor open and say why not."""
        try:
            value = settings.clean(self._item, self._edit)
        except ValueError as e:
            self._bad = str(e)
            return None
        self._edit = None
        return self._put(self._item, value)

    def _put(self, name: str, value: object) -> str | None:
        if self.values[name] == value:
            return None
        self.values[name] = value
        return "changed"

    def _activate(self, item: str, info: UpdateInfo) -> str | None:
        if item == CHECK:
            return "check"
        if item == NOTES:
            self._notes, self._scroll = True, 0
        elif item == "interval" and self.values[item] >= INTERVALS[-1]:
            return self._put(item, INTERVALS[0])        # Space only goes forward, so it starts over
        elif item in ("interval", "method"):
            return self._step(item, 1)
        elif settings.FIELDS[item].kind != "bool":
            self._edit, self._bad = str(self.values[item]), ""
        elif item != "update_auto" or info.kind == "package":
            on = not self.values[item]
            if item == "update_auto" and on:
                self.values["update_check"] = True
            if item == "update_check" and not on:
                self.values["update_auto"] = False
            return self._put(item, on)
        return None

    def _step(self, item: str, by: int) -> str | None:
        """One step up or down. Numbers stop at their ends, choices go round."""
        now = self.values.get(item)
        if item == "method":
            choices = settings.FIELDS[item].choices
            return self._put(item, choices[(choices.index(now) + by) % len(choices)])
        if item == "interval":
            near = [n for n in INTERVALS if (n > now if by > 0 else n < now)]
            return self._put(item, near[0 if by > 0 else -1]) if near else None
        if item == "port":
            field = settings.FIELDS[item]
            return self._put(item, min(max(field.low, now + by), field.high))
        return None

    def _mouse(self, event: tui.Mouse, info: UpdateInfo, height: int) -> str | None:
        if event.kind in ("wheel_up", "wheel_down"):
            return None if self._edit is not None else self._key("up" if event.kind == "wheel_up" else "down", info)
        if event.kind != "click":
            return None
        if event.y == height - 1:
            key = self._bar.hit(event.x)
            return self._key(key, info) if key else None
        hit = next((h for h in self._hits if h[0] == event.y and h[1] <= event.x < h[2]), None)
        if hit is None:
            return None
        kind, name, act = hit[3:]
        done = None
        if self._edit is not None:      # a click elsewhere accepts the text first, and then only selects
            if kind == "option" and name == self._item:
                return None
            done, act = self._accept(), 0
            if self._edit is not None:
                return None
        if kind == "back":
            self._in_options = self._notes = False
        elif kind == "category":
            self._in_options = False
            self._open(name)
        elif name in self._items(info):
            self._in_options, self._item = True, name
            if act:
                return self._step(name, -1) if act < 0 else self._activate(name, info)
        return done

    # --- rows of the options pane ---------------------------------------------------------------

    def _rows(self, info: UpdateInfo, width: int, checking: bool, now: float) -> list[Row]:
        rows = [self._option(name, info, width) for name in PAGES[self._category]]
        if self._category == "Alerts":
            rows += [Row()] + [Row((Part(f"{m:<10}{why}", "dim"),)) for m, why in METHODS.items()]
        if self._category == "Updates":
            latest = _safe(info.latest, 40)
            news = Part(f"   {latest} available", "yellow") if info.newer else Part("   up to date" if latest else "", "dim")
            last = "checking…" if checking else _when(info.checked_at, now)
            failed = f"   failed: {_safe(info.error)}" if info.error and not checking else ""
            rows += [Row(), Row((Part("Version       "), Part(_safe(info.current, 40), "bold"), news)),
                     Row((Part(f"Last checked  {last}"), Part(failed, "red")))]
            if info.kind == "git":
                rows.append(Row((Part("Update with   "), Part("git pull", "bold"))))
            buttons = [Part("[ Check now ]", act=1, key=CHECK)]
            if NOTES in self._items(info):
                buttons += [Part("   "), Part("[ What's new ]", act=1, key=NOTES)]
            rows += [Row(), Row(tuple(buttons))]
        return rows

    def _option(self, name: str, info: UpdateInfo, width: int) -> Row:
        value, label = self.values[name], LABELS[name]
        by = self._set_by.get(name)
        tail = Part(f"   set by {_safe(by, 60)} for this run", "dim") if by else Part("")
        if name == "update_auto" and info.kind != "package":
            return Row((Part(f"[-] {label}   {self._not_available(info)}", "dim"),), name)
        if settings.FIELDS[name].kind == "bool":
            return Row((Part("[x]", "on", 1) if value else Part("[ ]", act=1), Part(f" {label}"), tail), name)
        head = Part(f"{label:<16}" if width >= 30 else f"{label} ")
        if self._edit is not None and name == self._item:
            if width < 36:
                head = Part("")
            room = max(1, width - len(head.text) - 1)   # one column for the cursor
            text = self._edit if len(self._edit) <= room else "…" + self._edit[len(self._edit) - room + 1:]
            return Row((head, Part(text + "_", "bold", 1)), name)
        if name in ("interval", "method"):
            text = f" {value} s " if name == "interval" else f" {value} "
            return Row((head, Part("<", "cyan", -1), Part(text, "bold", 1), Part(">", "cyan", 1), tail), name)
        return Row((head, Part(_plain(str(value)) or "automatic", "bold", 1), tail), name)

    @staticmethod
    def _not_available(info: UpdateInfo) -> str:
        return "not available in a git clone" if info.kind == "git" else "not available for this kind of install"

    # --- the note line --------------------------------------------------------------------------

    def _note(self, info: UpdateInfo, width: int) -> str:
        """The longest wording that fits."""
        forms = self._note_forms(info)
        return next((f for f in forms if len(f) <= width), _cut(forms[-1], width))

    def _note_forms(self, info: UpdateInfo) -> list[str]:
        if self.message:
            return [_safe(self.message)]
        if self._edit is not None:
            keys = "Enter accepts, Esc leaves it as it was."
            text = settings.FIELDS[self._item].kind == "text"
            return [f"{LABELS[self._item]} {self._bad}", self._bad] if self._bad else [f"{keys} Letters are typed as small letters."] * text + [keys]
        if self._notes:
            return ["Esc goes back."]
        github = ["GitHub is contacted only while one of the two boxes is on, or by Check now.",
                  "GitHub: only while a box is on, or by Check now."]
        if not self._in_options:
            return github if self._category == "Updates" else ["Tab or → goes to the options."]
        name = self._item
        if name == CHECK and info.error:
            return [f"The last check failed: {_safe(info.error)}"]
        if name in (CHECK, NOTES):
            return github if name == CHECK else ["Shows the release notes."]
        start = "Applies at the next start."
        if name == "update_auto" and info.kind != "package":
            why = self._not_available(info).capitalize() + "."
            forms = [f"{why} A git clone is never changed by the tool."] * (info.kind == "git") + [why]
        elif name == "update_auto" and self.values[name] and info.newer:
            forms = [f"{_safe(info.latest, 40)} installs at the next start."]
            forms.insert(0, f"{forms[0]} Nothing changes while the console runs.")
        elif name == "update_auto":
            forms = ["Installs at the next start, before the sign-in.", "Installs at the next start."]
        elif name == "update_check":
            forms = [f"Checks once a day. {github[0]}"] + github
        elif name == "show_email":
            forms = ["The email is shown only on this screen. Applies at once.", "The email is shown only on this screen."]
        elif name == "method" and self.values[name] != "pace":
            forms = [f"{start} Also reads token counts from Claude Code's local logs.",
                     f"{start} Also reads local token logs.", "Also reads local token counts."]
        elif name == "method":
            forms = [f"{start} The others also read token counts from Claude Code's local logs.", start]
        elif settings.FIELDS[name].live:
            forms = ["Applies at once. F10 keeps it for next time, Esc undoes it.", "Applies at once."]
        else:
            forms = [f"{start} Enter edits it."] * (name != "web") + [start]
        by = self._set_by.get(name)
        if by:
            by = f"set by {_safe(by, 60)} for this run"
            forms = [f"{by}. {f}" for f in forms] + [by]
        return forms

    # --- drawing --------------------------------------------------------------------------------

    def render(self, state: views.State, info: UpdateInfo, width: int, height: int,
               st: views.Style, checking: bool = False) -> list[str]:
        """Exactly `height` rows of at most `width` columns."""
        self._sync(info)
        top = self._meters(state, width, st) if width >= METERS else []
        if height - len(top) - 3 < BODY:        # header, note and function bar
            top = []
        return self._compose(top, info, width, height, st, checking, state.now)

    @staticmethod
    def _meters(state: views.State, width: int, st: views.Style) -> list[str]:
        left = width // 2
        bars = views.bar_meters(state, left, st)
        texts = [f"{st.cyan(label + ':')} {value}" for label, value in views.text_meters(state, st)
                 if label in ("Plan", "Updates")]
        rows = max(len(bars), len(texts))
        bars, texts = bars + [""] * (rows - len(bars)), texts + [""] * (rows - len(texts))
        return [tui.fit(_safe_styled(b, st), left) + "  " + tui.fit(_safe_styled(t, st), width - left - 2).rstrip()
                for b, t in zip(bars, texts)] + [""]

    def _compose(self, top: list[str], info: UpdateInfo, width: int, height: int, st: views.Style,
                 checking: bool, now: float) -> list[str]:
        """The frame below the meters. Remembers what is where, for the mouse."""
        self._size, self._hits = (width, height), []
        if width <= 0 or height <= 0:
            return [""] * max(0, height)
        bars = _EDIT_BARS if self._edit is not None else _NOTES_BARS if self._notes else _BARS
        fits = [b for b in bars if sum(len(k) + len(t) for k, t, _ in b) <= width]
        self._bar = tui.FunctionBar(fits[0] if fits else bars[-1])
        # Little height: the selected option comes first, then the header, then the note. A problem
        # replaces the header.
        urgent = bool(self.message or self._edit is not None and self._bad)
        has_note = height >= (3 if urgent else 4)
        has_header = height >= (4 if urgent else 3)
        room = max(0, height - len(top) - has_note - has_header - 1)
        two = width >= TWO_PANES
        x = LEFT + 1 if two else 0
        lines = list(top)
        if has_header:
            if not two:
                self._hits.append((len(lines), 0, width, "back", "", 0))
            lines.append(self._header(info, width, st, two))
        y = len(lines)
        left = self._categories(y, LEFT if two else width, room, st) if two or not self._in_options else [""] * room
        right = self._options(y, x, width - x, room, info, st, checking, now) if two or self._in_options else [""] * room
        lines += [f"{a} {b}" if two else a or b for a, b in zip(left, right)]
        if has_note:
            note = _cut(" " + self._note(info, width - 1), width)
            lines.append(st.red(note) if urgent else st.dim(note))
        return lines + [self._bar.render(width, st.on)]

    def _header(self, info: UpdateInfo, width: int, st: views.Style, two: bool) -> str:
        title = f"What's new in {_safe(info.latest, 40)}" if self._notes else self._category
        if two:
            room = width - LEFT - 1
            return st.header(" Setup".ljust(LEFT)) + " " + st.header(_cut(f" {title}", room).ljust(room))
        return st.header(_cut(f" Setup · {title}" if self._in_options else " Setup", width).ljust(width))

    def _categories(self, y: int, width: int, room: int, st: views.Style) -> list[str]:
        out = [" " * width] * room
        first = _first(CATEGORIES.index(self._category), len(CATEGORIES), room)
        for i, name in enumerate(CATEGORIES[first:first + room]):
            on = name == self._category
            text = _cut((" " if st.on or not on else ">") + name, width).ljust(width)
            out[i] = _reverse(st, text) if on else text
            self._hits.append((y + i, 0, width, "category", name, 0))
        return out

    def _options(self, y: int, x: int, width: int, room: int, info: UpdateInfo, st: views.Style,
                 checking: bool, now: float) -> list[str]:
        if self._notes:
            return self._notes_rows(info, width, room)
        rows = self._rows(info, width - 1, checking, now)
        at = next(i for i, r in enumerate(rows) if self._item in (r.key, *(p.key for p in r.parts)))
        first = _first(at, len(rows), room)
        shown = [self._draw(r, y + i, x, width, st) for i, r in enumerate(rows[first:first + room])]
        return shown + [""] * (room - len(shown))

    def _draw(self, row: Row, y: int, x: int, width: int, st: views.Style) -> str:
        """One row of the options pane; notes its clickable parts."""
        chosen = self._in_options and row.key == self._item
        parts = list(row.parts)
        if chosen and st.on:        # one colour for the whole row
            text = _cut(" " + "".join(p.text for p in parts), width).ljust(width)
        long = 1 + sum(len(p.text) for p in parts) > width
        out, col = ">" if chosen and not st.on else " ", 1
        for p in parts:
            part = p.text[:max(0, width - col)]
            if long and part and col + len(part) == width:
                part = part[:-1] + "…"
            name = p.key or row.key
            if name and part and p.act:
                self._hits.append((y, x + col, x + col + len(part), "option", name, p.act))
            if p.key and p.key == self._item and self._in_options:
                out += _reverse(st, part)
                if not st.on:
                    out = out[:len(out) - len(part) - 1] + ">" + part
            else:
                out += _paint(st, p.style, part)
            col += len(part)
        if row.key:                 # the rest of the row only selects
            self._hits.append((y, x, x + width, "option", row.key, 0))
        return _reverse(st, text) if chosen and st.on else out

    def _notes_rows(self, info: UpdateInfo, width: int, room: int) -> list[str]:
        rows = []
        for line in info.notes[:1000]:
            line = str(line)
            indent = " " * min(8, len(line) - len(line.lstrip(" ")), max(0, width - 12))
            rows += textwrap.wrap(_safe(line, EDIT_MAX), max(1, width - 1), initial_indent=indent,
                                  subsequent_indent=indent) or [""]
        self._page = max(1, room)
        self._scroll_max = max(0, len(rows) - self._page)
        self._scroll = min(self._scroll, self._scroll_max)
        shown = [" " + r for r in rows[self._scroll:self._scroll + room]]
        return shown + [""] * (room - len(shown))
