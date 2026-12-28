"""CLI: python -m claude_usage [--once [--raw]] [--interval N] [--no-mouse]
     [--method pace|routine|odds|all] [--no-web] [--port N]
     python -m claude_usage serve [--port N] [--no-browser] [--interval N] [--method ...]
                                    [--data-dir FOLDER] [--machine NAME]
     python -m claude_usage export [--data-dir FOLDER] [--machine NAME] [--weeks N]

Each run signs in from scratch: tokens are kept in memory only, so they are gone
when the program exits.
"""
import argparse
import json
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

import requests

from . import __version__, alerts, config, console, imports, oauth, profile, settings, shapes, updates, usage, views, web

MAX_CODE_ATTEMPTS = 3
NOTES_SHOWN = 30  # lines of release notes in the terminal


def login(read=input, out=print) -> dict:
    """Print the sign-in link, read CODE#STATE, exchange it. Retries a bad code."""
    out("Open this link, sign in, then paste the code shown on the page:\n")
    out(oauth.start_login() + "\n")
    for attempt in range(1, MAX_CODE_ATTEMPTS + 1):
        try:
            tokens = oauth.finish_login(read("Code: "))
        except (oauth.AuthError, requests.RequestException, ValueError) as e:
            if attempt == MAX_CODE_ATTEMPTS:
                raise
            out(f"error: {e}\nTry again.")
            continue
        out(f"Signed in. Granted scope: {tokens.get('scope')}\n")
        return tokens
    raise oauth.AuthError("sign-in failed")


def _plan() -> str | None:
    """The account's plan name, or None. A failed profile read never fails --once."""
    try:
        return profile.summarize(profile.fetch_raw()).get("plan")
    except (oauth.AuthError, requests.RequestException, ValueError):
        return None


def _serve(a) -> int:
    """The web dashboard. The port is taken before the sign-in, so an unusable one fails at once."""
    try:
        server = web.open_server(a.port, web.Dashboard(a.interval, a.method, folder=imports.Folder(a.data_dir, a.machine)))
    except (OSError, OverflowError) as e:
        print(f"error: can't use port {a.port}: {e}. Choose another with --port", file=sys.stderr)
        return 1
    try:
        login()
        if a.port and server.server_address[1] != a.port:
            print(f"Port {a.port} is in use, so another one was picked.")
        print(f"Dashboard: {server.url} (this computer only). Ctrl-C stops it.", flush=True)
        if not a.no_browser:
            # in a thread: a text browser runs until it is closed, and needs the server to answer
            threading.Thread(target=webbrowser.open, args=(server.url,), daemon=True).start()
        web.serve(server)
    finally:
        server.server_close()
    return 0


def _console(a) -> int:
    """The live console, with the web dashboard beside it. A busy port moves it to the next free one."""
    options = dict(mouse=a.mouse, show_email=a.show_email, method=a.method, set_by=a.set_by, saved=_in_use(a))
    if not a.web or not (sys.stdin.isatty() and sys.stdout.isatty()):
        login()
        return console.run(a.interval, **options)
    folder = imports.Folder(a.data_dir, imports.machine_name(a.machine))
    try:
        server = web.open_server(a.port, web.Dashboard(a.interval, a.method, lazy=True, folder=folder))
    except (OSError, OverflowError):
        login()
        return console.run(a.interval, **options, web=f"off · can't use port {a.port}")
    with web.beside_console(server):
        login()
        return console.run(a.interval, **options, board=server.dashboard, web=server.url)


def _in_use(a) -> dict[str, object]:
    """The settings of this run in the form the Setup screen edits. A value it couldn't save becomes the default."""
    home, folder = str(Path.home()), str(a.data_dir)
    if folder == home or folder.startswith(home + os.sep):
        folder = "~" + folder[len(home):]
    found = {"interval": a.interval, "mouse": a.mouse, "show_email": a.show_email, "method": a.method, "web": a.web,
             "port": a.port, "data_dir": folder, "machine": a.machine or "",
             "update_check": config.UPDATE_CHECK or config.UPDATE_AUTO, "update_auto": config.UPDATE_AUTO}
    for name, value in found.items():
        try:
            found[name] = settings.clean(name, value)
        except ValueError:
            found[name] = settings.FIELDS[name].default
    return found


def _update(a) -> int:
    """Install the newest release, after asking."""
    info = updates.check(time.time())
    if info.error:
        print(f"error: can't look for a new version: {info.error}", file=sys.stderr)
        return 1
    if not info.newer:
        print(f"{info.current} is the newest version.")
        return 0
    print(f"{info.latest} is available, this is {info.current}." + (" What's new:" if info.notes else ""))
    for line in info.notes[:NOTES_SHOWN]:
        print(f"  {line}")
    if len(info.notes) > NOTES_SHOWN:
        print(f"  … {len(info.notes) - NOTES_SHOWN} more lines")
    if info.kind != "package":
        print("This is a git clone: update it with `git pull`." if info.kind == "git" else
              "This kind of install can't update itself. See the README for how to install the new version.")
        return 0
    if not a.yes:
        if not sys.stdin.isatty():
            print("Run it again with --yes to install.")
            return 0
        if input("Install it? [y/N] ").strip().lower() not in ("y", "yes"):
            return 0
    updates.install(info, time.time())
    return 0


def _export(a) -> int:
    """Write this computer's token counts to a file that another machine's dashboard can read."""
    path, count = imports.export(a.data_dir, a.machine, a.weeks)
    print(f"Wrote {path}: {count:,} replies as {a.machine!r}")
    return 0


def _fill_settings(a) -> dict[str, str]:
    """Settings without a flag come from config. Returns what overrides the saved ones: name -> flag or variable."""
    set_by = {}
    for name, value in {"interval": config.POLL_INTERVAL_S, "mouse": config.MOUSE, "show_email": config.SHOW_EMAIL,
                        "method": config.METHOD, "web": config.WEB, "port": config.PORT,
                        "data_dir": config.DATA_DIR, "machine": config.MACHINE}.items():
        if getattr(a, name) is None:
            setattr(a, name, value)
        else:
            set_by[name] = "--" + name.replace("_", "-")
    for name, f in settings.FIELDS.items():
        if os.environ.get(f.env, "").strip():
            set_by.setdefault(name, f.env)
    return set_by


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="claude_usage",
        description="Sign in, then show Claude subscription usage. Tokens stay in memory only.")
    p.add_argument("command", nargs="?", choices=["serve", "export", "update"],
                   help="(none): live console, with the web dashboard beside it. serve: only the dashboard, opened in a browser. "
                        "export: write this computer's token counts to a file for another machine's dashboard (no sign-in). "
                        "update: install the newest release of this tool")
    p.add_argument("--yes", action="store_true", help="with update: don't ask before installing")
    p.add_argument("--version", action="version", version=__version__, help="print the version and exit")
    p.add_argument("--once", action="store_true", help="print usage once and exit instead of the live console")
    p.add_argument("--raw", action="store_true", help="with --once: print the full JSON response")
    p.add_argument("--interval", type=int,
                   help=f"seconds between console updates (default {config.POLL_INTERVAL_S})")
    p.add_argument("--show-email", action=argparse.BooleanOptionalAction, default=None,
                   help="show the full account email in the console header (masked by default)")
    p.add_argument("--mouse", action=argparse.BooleanOptionalAction, default=None,
                   help="capture the mouse; with --no-mouse text can be selected normally and the wheel doesn't scroll")
    p.add_argument("--method", choices=shapes.METHOD_CHOICES,
                   help="how early-limit alerts are estimated: pace uses live readings only; routine, odds and "
                        f"all (two must agree) also read token counts from Claude Code's local logs (default {config.METHOD})")
    p.add_argument("--port", type=int,
                   help=f"port of the web dashboard, on this computer only (default {config.PORT}); if it is taken, the next free one")
    p.add_argument("--web", action=argparse.BooleanOptionalAction, default=None,
                   help="with --no-web: only the live console, without the web dashboard beside it")
    p.add_argument("--no-browser", action="store_true", help="with serve: don't open the page in a browser")
    p.add_argument("--data-dir", "--out", type=lambda s: Path(s).expanduser(), metavar="FOLDER",
                   help="with the dashboard and export: folder for the files of all machines (default ~/.claude_usage)")
    p.add_argument("--machine", metavar="NAME",
                   help="with the dashboard and export: this computer's name in exports (default: machine- and a short code)")
    p.add_argument("--weeks", type=int, metavar="N",
                   help="with export: only the last N full weeks and this one (default: everything)")
    p.add_argument("--layout", nargs="?", const="", help=argparse.SUPPRESS)  # removed; only for a clear message
    a = p.parse_args(argv)
    if a.layout is not None:
        p.error("--layout was removed: the console has a single screen now")
    a.set_by = _fill_settings(a)
    if a.command and a.once:
        p.error(f"{a.command} and --once can't be used together")
    if a.weeks is not None and not 1 <= a.weeks <= 5000:
        p.error("--weeks must be at least 1")
    if a.command in ("serve", "export"):
        try:
            a.machine = imports.machine_name(a.machine)
        except ValueError as e:
            p.error(str(e))
    if a.method not in shapes.METHOD_CHOICES:  # likewise a bad CLAUDE_USAGE_METHOD
        p.error(f"invalid method {a.method!r} (choose from {', '.join(shapes.METHOD_CHOICES)})")

    if config.SETTINGS_PROBLEM:
        print(config.SETTINGS_PROBLEM, file=sys.stderr)
    try:
        if a.command == "update":
            return _update(a)
        in_terminal = sys.stdin.isatty() and sys.stdout.isatty()
        if updates.restarted() is None and config.UPDATE_AUTO and in_terminal and not a.once and a.command != "export":
            if updates.at_start(time.time(), True):  # before the sign-in, which the new version then asks for
                updates.restart(sys.argv[1:] if argv is None else argv)
        if a.command == "serve":
            return _serve(a)
        if a.command == "export":
            return _export(a)
        if not a.once:
            return _console(a)
        login()
        raw = usage.fetch_raw()
        if a.raw:
            print(json.dumps(raw, indent=2))
        else:
            summary, now = usage.summarize(raw), time.time()
            for name, w in summary.items():
                print(f"{name:10} used {w['used']:5.1f}%  left {w['left']:5.1f}%  resets {views.reset_label(name, w['resets_at'])}")
            alert = views.alert_text(views.State(summary=summary, now=now, alerts=alerts.once(a.method, summary, now)))
            if alert:
                print(f"{'alert':10} {alert}")
            plan = _plan()
            if plan:  # the plan only: --once output may be logged, so no name or email
                print(f"{'plan':10} {plan}")
    except (oauth.AuthError, requests.RequestException, ValueError, OSError, updates.UpdateError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except EOFError:
        print("\nerror: no sign-in code on stdin", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
