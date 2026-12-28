"""CLI: python -m claude_usage [--once [--raw]] [--interval N] [--layout htop|compact|line] [--no-mouse]
     [--method pace|routine|odds|all]

Each run signs in from scratch: tokens are kept in memory only, so they are gone
when the program exits.
"""
import argparse
import json
import sys
import time

import requests

from . import alerts, config, console, oauth, profile, shapes, usage, views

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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="claude_usage",
        description="Sign in, then show Claude subscription usage. Tokens stay in memory only.")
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
    a = p.parse_args(argv)
    if a.method not in shapes.METHOD_CHOICES:  # likewise a bad CLAUDE_USAGE_METHOD
        p.error(f"invalid method {a.method!r} (choose from {', '.join(shapes.METHOD_CHOICES)})")
    if a.layout not in views.LAYOUTS:  # a bad CLAUDE_USAGE_LAYOUT default isn't checked by argparse
        p.error(f"invalid layout {a.layout!r} (choose from {', '.join(views.LAYOUTS)})")

    try:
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
