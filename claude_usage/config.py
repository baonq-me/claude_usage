"""Constants for the Claude OAuth flow (unofficial; mirrors Claude Code's public client)."""
import os
from pathlib import Path

CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
# Claude Code 2.1.337 uses claude.com/cai/...; the older host was https://claude.ai/oauth/authorize
AUTH_URL = os.environ.get("CLAUDE_AUTHORIZE_URL", "https://claude.com/cai/oauth/authorize")
TOKEN_URL = os.environ.get("CLAUDE_TOKEN_URL", "https://platform.claude.com/v1/oauth/token")
REDIRECT_URI = os.environ.get("CLAUDE_REDIRECT_URI", "https://platform.claude.com/oauth/code/callback")
USAGE_URL = os.environ.get("CLAUDE_USAGE_URL", "https://api.anthropic.com/api/oauth/usage")
# Account profile (name, email, plan, organization). Same user:profile scope as usage; Claude Code
# refreshes it at most every 24 h, and so do we.
PROFILE_URL = os.environ.get("CLAUDE_PROFILE_URL", "https://api.anthropic.com/api/oauth/profile")
PROFILE_REFRESH_S = 86400

# Short sign-in link (Claude Code 2.1.337): {CLAUDE_AI_ORIGIN}/oauth/authorize?<scope bits><code_challenge>.
# The server fills in the fixed params. Set CLAUDE_FULL_SIGN_IN_LINK=1 to print the long link instead.
CLAUDE_AI_ORIGIN = os.environ.get("CLAUDE_AI_ORIGIN", "https://claude.ai")
FULL_SIGN_IN_LINK = os.environ.get("CLAUDE_FULL_SIGN_IN_LINK", "") not in ("", "0", "false")
# Bit positions are fixed by the server: scope at index i sets bit (i + 1); bit 0 is the client index.
COMPACT_SCOPES = [
    "org:create_api_key", "user:profile", "user:inference", "user:sessions:claude_code",
    "user:mcp_servers", "user:file_upload", "user:plugins", "user:projects:read",
    "user:projects:write", "user:privacy_consents:write", "org:desktop_config",
]

# Usage-only. user:profile is the one scope the usage endpoint needs (Claude Code reads usage only
# when the token has it). No user:inference, so the token cannot call the model.
SCOPES = os.environ.get("CLAUDE_SCOPES", "user:profile")
# Per-model weekly limits to show, from the usage response's limits[] array (kind "weekly_scoped").
# Comma-separated model names, matched case-insensitively on the start of the name, like Claude
# Code's allowlist. "*" shows every model; an empty value shows none.
MODEL_LIMITS = [m.strip() for m in os.environ.get("CLAUDE_MODEL_LIMITS", "Fable").split(",") if m.strip()]
FORBIDDEN_SCOPES = {"user:inference"}  # usage-only: never ask for model access
if FORBIDDEN_SCOPES & set(SCOPES.split()):
    raise SystemExit(f"CLAUDE_SCOPES must not include {', '.join(sorted(FORBIDDEN_SCOPES))}")


REFRESH_MARGIN_S = 300  # refresh 5 min before expiry
DEFAULT_REFRESH_TTL_S = 30 * 86400  # assumed login lifetime when the server gives none (as Claude Code)
POLL_INTERVAL_S = int(os.environ.get("CLAUDE_USAGE_INTERVAL", "300"))  # console update period

# Console screen (htop-style TUI). LAYOUT is the starting layout; F2 / l cycles htop -> compact -> line.
LAYOUT = os.environ.get("CLAUDE_USAGE_LAYOUT", "htop").strip().lower() or "htop"
MOUSE = os.environ.get("CLAUDE_USAGE_MOUSE", "1").strip().lower() not in ("0", "false", "no", "off")
WHEEL_ROWS = max(1, int(os.environ.get("CLAUDE_USAGE_WHEEL_ROWS", "3")))  # history rows per wheel notch
# Early-limit alerts: how to judge whether a limit will be reached before it resets.
# pace (live readings only) | routine | odds | all (two must agree); all but pace read local logs.
METHOD = os.environ.get("CLAUDE_USAGE_METHOD", "pace").strip().lower() or "pace"
# Local web dashboard, beside the console or alone (`serve`). It always binds to 127.0.0.1; only the port can be changed.
PORT = int(os.environ.get("CLAUDE_USAGE_PORT", "8765"))
WEB = os.environ.get("CLAUDE_USAGE_WEB", "1").strip().lower() not in ("0", "false", "no", "off")  # dashboard beside the console
# Exports of other machines: the dashboard reads every *.csv here, `export` and the Import button write here.
DATA_DIR = Path(os.environ.get("CLAUDE_USAGE_DATA_DIR") or "~/.claude_usage").expanduser()
MACHINE = os.environ.get("CLAUDE_USAGE_MACHINE", "").strip() or None  # this computer's name in exports
SHOW_EMAIL = os.environ.get("CLAUDE_USAGE_SHOW_EMAIL", "0").strip().lower() in ("1", "true", "yes", "on")  # else masked

# Network resilience. Short timeouts keep a poor link from stalling the app; transient
# failures (connection errors, timeouts, broken responses, 5xx) are retried with backoff.
CONNECT_TIMEOUT_S = float(os.environ.get("CLAUDE_CONNECT_TIMEOUT", "5"))
READ_TIMEOUT_S = float(os.environ.get("CLAUDE_READ_TIMEOUT", "15"))
HTTP_RETRIES = int(os.environ.get("CLAUDE_HTTP_RETRIES", "2"))  # extra attempts after the first
RETRY_BACKOFF_S = float(os.environ.get("CLAUDE_RETRY_BACKOFF", "0.5"))  # 0.5, 1, 2, ...
RETRY_AFTER_MAX_S = 30.0  # cap on a server's Retry-After
# Token requests get a longer read timeout: a refresh reply lost to a timeout may leave the
# rotated refresh token unusable, which (tokens being memory-only) means a new sign-in.
TOKEN_READ_TIMEOUT_S = float(os.environ.get("CLAUDE_TOKEN_READ_TIMEOUT", "30"))
# HTTP 429 from the usage endpoint is not retried. Like Claude Code, don't ask again for
# Retry-After seconds, or 5 minutes without it, capped at 1 hour.
RATE_LIMIT_HOLD_S = 300.0
RATE_LIMIT_HOLD_MAX_S = 3600.0
MANUAL_REFRESH_S = 3.0  # F5, r or a click on Update: at most one update in this time
CONSOLE_RETRY_MIN_S = float(os.environ.get("CLAUDE_CONSOLE_RETRY", "15"))  # after a failed update: 15, 30, 60, ... up to the interval
