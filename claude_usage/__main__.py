"""CLI: python -m claude_usage {login,login-url,exchange,usage,refresh,logout}"""
import argparse
import json
import sys

from . import config, oauth, store, usage


def main() -> int:
    p = argparse.ArgumentParser(prog="claude_usage")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="interactive: print URL, prompt for CODE#STATE")
    sub.add_parser("login-url", help="step 1: print login URL (saves PKCE state)")
    ex = sub.add_parser("exchange", help="step 2: exchange pasted CODE#STATE")
    ex.add_argument("code")
    u = sub.add_parser("usage", help="show usage left")
    u.add_argument("--raw", action="store_true", help="print full JSON response")
    sub.add_parser("refresh", help="force token refresh")
    sub.add_parser("logout", help="delete stored tokens")
    a = p.parse_args()

    try:
        if a.cmd in ("login", "login-url"):
            print(oauth.start_login())
            if a.cmd == "login":
                t = oauth.finish_login(input("\nPaste CODE#STATE: "))
                print(f"Logged in. Granted scope: {t.get('scope')}")
        elif a.cmd == "exchange":
            t = oauth.finish_login(a.code)
            print(f"Logged in. Granted scope: {t.get('scope')}")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
