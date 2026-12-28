"""CLI: python -m claude_usage [--once [--raw]] [--interval N] [--layout htop|compact|line] [--no-mouse]
     [--method pace|routine|odds|all]
     python -m claude_usage serve [--port N] [--no-browser] [--interval N] [--method ...]

Each run signs in from scratch: tokens are kept in memory only, so they are gone
when the program exits.
"""
import argparse
import json
import sys
import threading
import time
import webbrowser

import requests

from . import alerts, config, console, oauth, profile, shapes, usage, views, web

MAX_CODE_ATTEMPTS = 3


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
    """The web dashboard. The port is taken before the sign-in, so a busy one fails at once."""
    try:
        server = web.Server(a.port, web.Dashboard(a.interval, a.method))
    except (OSError, OverflowError) as e:
        print(f"error: can't use port {a.port}: {e}. Choose another with --port", file=sys.stderr)
        return 1
    try:
        login()
        print(f"Dashboard: {server.url} (this computer only). Ctrl-C stops it.", flush=True)
        if not a.no_browser:
            # in a thread: a text browser runs until it is closed, and needs the server to answer
            threading.Thread(target=webbrowser.open, args=(server.url,), daemon=True).start()
        web.serve(server)
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="claude_usage",
        description="Sign in, then show Claude subscription usage. Tokens stay in memory only.")
    p.add_argument("command", nargs="?", choices=["serve"],
                   help="serve: show a web dashboard on this computer only, instead of the live console")
    p.add_argument("--once", action="store_true", help="print usage once and exit instead of the live console")
    p.add_argument("--raw", action="store_true", help="with --once: print the full JSON response")
    p.add_argument("--interval", type=int, default=config.POLL_INTERVAL_S,
                   help=f"seconds between console updates (default {config.POLL_INTERVAL_S})")
    p.add_argument("--layout", choices=views.LAYOUTS, default=config.LAYOUT,
                   help="starting console layout; F2 or l cycles htop -> compact -> line (default %(default)s)")
    p.add_argument("--show-email", action="store_true", default=config.SHOW_EMAIL,
                   help="show the full account email in the console header (masked by default)")
    p.add_argument("--no-mouse", action="store_true", default=not config.MOUSE,
                   help="don't capture the mouse (keeps normal text selection; the wheel won't scroll)")
    p.add_argument("--method", choices=shapes.METHOD_CHOICES, default=config.METHOD,
                   help="how early-limit alerts are estimated: pace uses live readings only; routine, odds and "
                        "all (two must agree) also read token counts from Claude Code's local logs (default %(default)s)")
    p.add_argument("--port", type=int, default=config.PORT, help="with serve: local port (default %(default)s)")
    p.add_argument("--no-browser", action="store_true", help="with serve: don't open the page in a browser")
    a = p.parse_args(argv)
    if a.command and a.once:
        p.error("serve and --once can't be used together")
    if a.method not in shapes.METHOD_CHOICES:  # likewise a bad CLAUDE_USAGE_METHOD
        p.error(f"invalid method {a.method!r} (choose from {', '.join(shapes.METHOD_CHOICES)})")
    if a.layout not in views.LAYOUTS:  # a bad CLAUDE_USAGE_LAYOUT default isn't checked by argparse
        p.error(f"invalid layout {a.layout!r} (choose from {', '.join(views.LAYOUTS)})")

    try:
        if a.command == "serve":
            return _serve(a)
        login()
        if not a.once:
            return console.run(a.interval, layout=a.layout, mouse=not a.no_mouse, show_email=a.show_email, method=a.method)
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
    except (oauth.AuthError, requests.RequestException, ValueError) as e:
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
