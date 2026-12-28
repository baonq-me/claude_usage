"""Interactive console: shows usage and updates it every POLL_INTERVAL_S.

With a terminal it is a full-screen, htop-style TUI (see views.py for the screen and
tui.py for the terminal engine): F2/s opens Setup, F5/r updates, F10/q quits, the
mouse wheel scrolls the history, the function bar can be clicked.
Without a terminal (e.g. run as a service), it prints one summary line per update.

Bad networks: a failed update keeps the last good numbers on screen and is retried
sooner (CONSOLE_RETRY_MIN_S, doubling, up to the interval). Updates run in a
background thread, so the screen and keys stay responsive while a request waits.
"""
import dataclasses
import datetime as dt
import os
import sys
import threading
import time

import requests

from . import __version__, alerts, config, oauth, profile, settings, setup_screen, shapes, store, tui, updates, usage, views

LABELS = {"five_hour": "5-hour", "seven_day": "7-day"}


def _fetch() -> tuple:
    """(data, None, None, extra) on success, (None, error) on failure, (None, error, hold_s) when rate limited."""
    try:
        raw = usage.fetch_raw()
        return usage.summarize(raw), None, None, usage.extra_usage(raw)
    except usage.RateLimited as e:
        return None, str(e), e.hold_s
    except (oauth.AuthError, requests.RequestException, ValueError) as e:
        return None, str(e)


def retry_delay(failures: int, interval: float, base: float | None = None) -> float:
    """Wait before the next try after `failures` failed updates in a row: base, 2x, 4x, ... <= interval."""
    base = config.CONSOLE_RETRY_MIN_S if base is None else base
    if failures <= 0:
        return interval
    return min(interval, base * 2 ** (failures - 1))


class Poller:
    """Update state and schedule, independent of the screen (so it can be tested with a fake clock)."""

    def __init__(self, interval: float, fetch=None, clock=time.time):
        self.interval = interval
        self.fetch = fetch or (lambda: _fetch())
        self.clock = clock
        self.summary: dict | None = None
        self.error: str | None = None
        self.last_ok: float | None = None
        self.failures = 0
        self.next_at = 0.0
        self.manual_at: float | None = None  # when the user last asked for an update
        self.held_until: float | None = None  # set after a 429: no request before this
        self.extra: dict | None = None  # latest extra_usage (overage spend), if the server reports it
        self.ok_count = 0
        self.fail_count = 0

    def due(self) -> bool:
        return self.clock() >= self.next_at

    def apply(self, new: dict | None, error: str | None, hold_s: float | None = None,
              extra: dict | None = None) -> None:
        now = self.clock()
        self.held_until = None
        if new is not None:
            self.summary, self.last_ok, self.error, self.failures = new, now, None, 0
            self.extra = extra
            self.ok_count += 1
        else:  # keep the last good numbers; try again sooner
            self.error, self.failures = views.clean_message(error) or "update failed", self.failures + 1
            self.fail_count += 1
        self.next_at = now + retry_delay(self.failures, self.interval)
        if hold_s:  # rate limited: wait exactly as long as the server asked, no fast retries
            self.next_at = self.held_until = now + hold_s

    def poll(self) -> None:
        self.apply(*self.fetch())

    def set_interval(self, interval: float) -> None:
        """A shorter interval counts from the last update; a retry or a hold keeps its time."""
        self.interval = interval
        if self.failures == 0 and self.held_until is None and self.last_ok is not None:
            self.next_at = self.last_ok + interval

    def update_now(self) -> None:
        """Update at once, unless a rate-limit hold is still running or the user asked a moment ago."""
        now = self.clock()
        if self.held_until is not None and now < self.held_until:
            return
        if self.manual_at is not None and 0 <= now - self.manual_at < config.MANUAL_REFRESH_S:
            return
        self.manual_at, self.next_at = now, 0.0


def _fetch_profile() -> tuple:
    """(summary, None) on success, (None, error) on failure, (None, error, hold_s) when rate limited."""
    try:
        return profile.summarize(profile.fetch_raw()), None
    except usage.RateLimited as e:
        return None, str(e), e.hold_s
    except Exception as e:  # noqa: BLE001 - the profile is optional; nothing about it may stop the console
        return None, f"{type(e).__name__}: {e}" if not isinstance(e, (oauth.AuthError, requests.RequestException)) else str(e)


class ProfilePoller:
    """When to (re)read the account profile: after the first usage update, then every 24 h like
    Claude Code. A failure only marks the account as unavailable and is retried gently
    (15 min, doubling, up to 24 h); it never blocks usage updates."""

    RETRY_MIN_S = 900.0

    def __init__(self, fetch=None, clock=time.time, refresh_s: float | None = None):
        self.fetch = fetch or (lambda: _fetch_profile())
        self.clock = clock
        self.refresh_s = config.PROFILE_REFRESH_S if refresh_s is None else refresh_s
        self.summary: dict | None = None
        self.error: str | None = None
        self.failures = 0
        self.next_at: float | None = None  # None until armed by the first usage update

    def arm(self) -> None:
        if self.next_at is None:
            self.next_at = self.clock()

    def due(self) -> bool:
        return self.next_at is not None and self.clock() >= self.next_at

    def apply(self, summary: dict | None, error: str | None, hold_s: float | None = None) -> None:
        now = self.clock()
        if summary is not None:
            self.summary, self.error, self.failures = summary, None, 0
            self.next_at = now + self.refresh_s
            return
        self.error, self.failures = views.clean_message(error) or "profile unavailable", self.failures + 1
        wait = min(self.refresh_s, self.RETRY_MIN_S * 2 ** (self.failures - 1))
        self.next_at = now + max(wait, hold_s or 0)

    def poll(self) -> None:
        self.apply(*self.fetch())


def _label(key: str, w: dict) -> str:
    return w.get("label") or LABELS.get(key, key)


def _fmt_span(seconds: float) -> str:
    s = max(0, int(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s"


def _login_status() -> dict | None:
    return store.load(store.TOKENS)


def relogin_text(tokens: dict | None, now: float) -> str | None:
    """'login again by …' line from the stored token record, or None if not logged in."""
    if not tokens:
        return None
    at = tokens.get("relogin_at")
    if not at:
        return "login again by: unknown"
    when = dt.datetime.fromtimestamp(at).astimezone()
    approx = " (estimated)" if tokens.get("relogin_estimated") else ""
    if at <= now:
        return f"login expired {when:%a %d %b %Y %H:%M}: restart to log in again"
    return f"login again by {when:%a %d %b %Y %H:%M} (in {_fmt_span(at - now)}){approx}"


def _run_plain(interval: int, method: str = "pace") -> None:
    """One log line per update. Logs often end up on disk, so the only account detail is the
    plan name: never the person's name or email."""
    poller = Poller(interval)
    prof = ProfilePoller()
    caster = alerts.Forecaster(method)
    while True:
        poller.poll()
        if poller.error is None:
            caster.update(poller.summary, time.time())
            caster.finish()
            prof.arm()
        if prof.due():
            prof.poll()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if poller.error:
            wait = _fmt_span(poller.next_at - time.time())
            print(f"{stamp} error: {poller.error} (retrying in {wait})", flush=True)
        else:
            parts = [f"{_label(k, w)}{' 7-day' if w.get('weekly') else ''} {w['used']:.1f}% used "
                     f"(resets {views.reset_label(k, w['resets_at'])})" for k, w in poller.summary.items()]
            relogin = relogin_text(_login_status(), time.time())
            plan = (prof.summary or {}).get("plan")
            alert = views.alert_text(views.State(summary=poller.summary, alerts=caster.alerts))
            extra = ([f"alert: {alert}"] if alert else []) + ([f"plan {plan}"] if plan else []) + ([relogin] if relogin else [])
            print(f"{stamp} " + " | ".join(parts + extra), flush=True)
        time.sleep(max(0.0, poller.next_at - time.time()))


class _Worker:
    """Runs one fetch in a daemon thread; never lets an exception kill the console."""

    def __init__(self, fetch):
        self.result: tuple[dict | None, str | None] | None = None
        self._thread = threading.Thread(target=self._run, args=(fetch,), daemon=True)
        self._thread.start()

    def _run(self, fetch):
        try:
            self.result = fetch()
        except Exception as e:  # noqa: BLE001 - shown on screen, console keeps running
            self.result = (None, f"{type(e).__name__}: {e}")

    def done(self) -> bool:
        return not self._thread.is_alive()


class Versions:
    """New versions of this tool: looked for once a day, only while the user wants that."""

    LOOK_EVERY_S = 60.0  # how often to see whether a check is due

    def __init__(self, clock=time.time):
        self.clock = clock
        self.info = shapes.UpdateInfo(__version__)
        self._worker: _Worker | None = None
        self._look_at: float | None = None

    @property
    def checking(self) -> bool:
        return self._worker is not None

    def start(self) -> None:
        """Check now, in the background."""
        if self._worker is None:
            self._worker = _Worker(lambda: (updates.check(self.clock()), None))

    def tick(self, wanted: bool) -> None:
        if self._worker is not None and self._worker.done():
            found, error = self._worker.result
            self.info = found or dataclasses.replace(self.info, error=views.clean_message(error, 60))
            self._worker = None
        if not wanted:
            self._look_at = None  # look at once when it is turned on again
        elif self._look_at is None or not 0 <= time.monotonic() - self._look_at < self.LOOK_EVERY_S:
            self._look_at = time.monotonic()
            if self._worker is None and updates.due(self.info, self.clock()):
                self.start()


def _state(poller: Poller, fetching: bool, tokens: dict | None, prof: "ProfilePoller | None" = None,
           started_at: float | None = None, show_email: bool = False,
           caster: "alerts.Forecaster | None" = None, web: str | None = None,
           version: shapes.UpdateInfo | None = None, update_auto: bool = False) -> views.State:
    return views.State(summary=poller.summary, error=poller.error, last_ok=poller.last_ok,
                       next_at=poller.next_at, fetching=fetching, failures=poller.failures,
                       held=poller.held_until is not None, tokens=tokens, now=time.time(),
                       profile=prof.summary if prof else None, profile_error=prof.error if prof else None,
                       extra=poller.extra, ok_count=poller.ok_count, fail_count=poller.fail_count,
                       started_at=started_at, show_email=show_email, web=web, version=version, update_auto=update_auto,
                       **(dict(alerts=caster.alerts, method=caster.method, reasons=caster.reasons) if caster else {}))


def run(interval: int, mouse: bool | None = None,
        show_email: bool | None = None, method: str | None = None, board=None, web: str | None = None,
        saved: dict | None = None, set_by: dict[str, str] | None = None) -> int:
    """Live view. With a terminal: full-screen htop-style TUI. Without: one log line per update.

    board: a web.Dashboard served at the same time. The console then updates the dashboard's own
    data, so both show the same numbers and there is one request per update. web: its address, or
    why it is off. saved and set_by: the settings in use and what overrides them, for the Setup
    screen; the live ones change while it runs.
    """
    method = method or config.METHOD
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        try:
            _run_plain(interval, method)
        except KeyboardInterrupt:
            pass
        return 0

    mouse = config.MOUSE if mouse is None else mouse
    show_email = config.SHOW_EMAIL if show_email is None else show_email
    started_at = time.time()
    prof = board.prof if board else ProfilePoller()
    prof_worker: _Worker | None = None
    st = views.Style(enabled="NO_COLOR" not in os.environ)
    poller = board.poller if board else Poller(interval)
    history = views.History()
    caster = board.caster if board else alerts.Forecaster(method)
    panel = tui.Panel()
    decoder = tui.Decoder()
    tokens = _login_status()
    worker: _Worker | None = None
    show_help = False
    values = {**{name: f.default for name, f in settings.FIELDS.items()}, "interval": interval, "mouse": mouse,
              "show_email": show_email, "method": method, **(saved or {})}
    setup: setup_screen.Setup | None = None
    versions = Versions()
    versions.info = updates.known(time.time())

    live: dict = {}  # what was running when Setup was opened; it may differ from what Setup can save

    def apply(changes: dict) -> None:
        """Settings that change while the console runs: what was running, plus these changes."""
        nonlocal show_email
        now_in_use = {**live, **changes}
        show_email = now_in_use["show_email"]
        if now_in_use["interval"] != poller.interval:
            poller.set_interval(now_in_use["interval"])
        if now_in_use["mouse"] != term.mouse:
            term.set_mouse(now_in_use["mouse"])

    try:
        with tui.Terminal(mouse=mouse) as term:
            screen = tui.Screen(term.write)
            while True:
                if worker is None and poller.due():
                    worker = _Worker(poller.fetch)
                if worker is not None and worker.done():
                    poller.apply(*worker.result)
                    if worker.result[0] is not None:
                        caster.update(poller.summary, time.time())
                    history.record(time.time(), worker.result[0], poller.error,
                                   held=poller.held_until is not None)
                    tokens = _login_status()  # a fetch may have refreshed (and replaced) tokens
                    worker = None
                    prof.arm()  # first profile read right after the first usage update
                caster.settle()
                in_use = setup.values if setup else values
                versions.tick(in_use["update_check"] or in_use["update_auto"])
                if prof_worker is None and prof.due():
                    prof_worker = _Worker(prof.fetch)
                if prof_worker is not None and prof_worker.done():
                    prof.apply(*prof_worker.result)
                    prof_worker = None
                if term.resized:
                    term.resized = False
                    screen.invalidate()
                width, height = term.size()
                state = _state(poller, worker is not None, tokens, prof, started_at, show_email, caster, web,
                               versions.info, in_use["update_auto"])
                frame = (setup.render(state, versions.info, width, height, st, versions.checking) if setup
                         else views.render(state, history, panel, width, height, st, show_help))
                screen.draw(frame, width, height)

                data = term.read(0.25)
                if term.eof:  # stdin closed (terminal gone): nothing more can be typed
                    return 0
                events = decoder.feed(data) if data else decoder.flush()
                for event in events:
                    if setup:
                        action = setup.handle(event, versions.info, width, height)
                        if action == "changed":
                            apply(setup.changed)
                        elif action == "check":
                            versions.start()
                        elif action == "save":
                            try:
                                changes = setup.changed
                                if changes.keys() & {"update_check", "update_auto"}:  # they depend on each other
                                    changes |= {k: setup.values[k] for k in ("update_check", "update_auto")}
                                if changes:
                                    settings.save(changes)
                            except (OSError, ValueError) as e:
                                setup.message = f"can't save the settings ({type(e).__name__})"
                                continue
                            values = dict(setup.values)
                        elif action == "cancel":
                            apply({})
                        if action in ("save", "cancel"):
                            setup = None
                            screen.invalidate()
                        continue
                    action = views.action_for(event, height)
                    if show_help and action != "quit":  # like htop: any key closes help
                        show_help = False
                        screen.invalidate()
                        continue
                    if action == "quit":
                        return 0  # a pending request is abandoned (daemon thread)
                    if action == "update" and worker is None:
                        poller.update_now()
                    elif action == "setup":
                        news = versions.info.newer
                        live = {"interval": poller.interval, "mouse": term.mouse, "show_email": show_email}
                        setup = setup_screen.Setup(dict(values), set_by or {}, start="Updates" if news else "Display")
                        screen.invalidate()
                    elif action == "help":
                        show_help = True
                    elif action == "clear":
                        history.clear()
                        panel.home()
                    elif action in ("wheel_up", "wheel_down"):
                        panel.scroll(config.WHEEL_ROWS * (-1 if action == "wheel_up" else 1))
                    elif action in ("scroll_up", "scroll_down"):
                        panel.scroll(-1 if action == "scroll_up" else 1)
                    elif action in ("page_up", "page_down"):
                        panel.page(-1 if action == "page_up" else 1)
                    elif action == "home":
                        panel.home()
                    elif action == "end":
                        panel.end()
    except KeyboardInterrupt:
        pass
    return 0
