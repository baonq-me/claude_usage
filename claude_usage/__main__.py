"""CLI: python -m claude_usage [console|login|login-url|exchange|usage|refresh|logout]"""
import argparse
import json
import sys

from . import config, console, oauth, store, usage


def main() -> int:
    p = argparse.ArgumentParser(prog="claude_usage")
    sub = p.add_subparsers(dest="cmd")
    interval = argparse.ArgumentParser(add_help=False)
    interval.add_argument("--interval", type=int, default=config.POLL_INTERVAL_S,
                          help=f"seconds between updates (default {config.POLL_INTERVAL_S})")
    no_console = argparse.ArgumentParser(add_help=False)
    no_console.add_argument("--no-console", action="store_true", help="exit after login")
    sub.add_parser("console", parents=[interval], help="live usage view (default command)")
    sub.add_parser("login", parents=[interval, no_console],
                   help="interactive: print URL, prompt for CODE#STATE, then open the console")
    sub.add_parser("login-url", help="step 1: print login URL (saves PKCE state)")
    ex = sub.add_parser("exchange", parents=[interval, no_console],
                        help="step 2: exchange pasted CODE#STATE, then open the console")
    ex.add_argument("code")
    u = sub.add_parser("usage", help="show usage left")
    u.add_argument("--raw", action="store_true", help="print full JSON response")
    sub.add_parser("refresh", help="force token refresh")
    sub.add_parser("logout", help="delete stored tokens")
    a = p.parse_args()
    if a.cmd is None:
        a = p.parse_args(["console"])

    try:
        if a.cmd in ("login", "login-url"):
            print(oauth.start_login())
            if a.cmd == "login":
                t = oauth.finish_login(input("\nPaste CODE#STATE: "))
                print(f"Logged in. Granted scope: {t.get('scope')}")
        elif a.cmd == "exchange":
            t = oauth.finish_login(a.code)
            print(f"Logged in. Granted scope: {t.get('scope')}")
        elif a.cmd == "console":
            return console.run(a.interval)
        elif a.cmd == "usage":
            raw = usage.fetch_raw()
            if a.raw:
                print(json.dumps(raw, indent=2))
            else:
                for name, w in usage.summarize(raw).items():
                    print(f"{name:10} used {w['used']:5.1f}%  left {w['left']:5.1f}%  resets {w['resets_at']}")
        elif a.cmd == "refresh":
            t = oauth.get_valid_tokens(force_refresh=True)
            print(f"Refreshed. Expires at {t['expires_at']:.0f}")
        elif a.cmd == "logout":
            store.delete(config.TOKENS_FILE)
            store.delete(config.PENDING_FILE)
            print("Tokens deleted.")
    except oauth.AuthError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.cmd in ("login", "exchange") and not a.no_console:
        return console.run(a.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
