"""Constants for the Claude OAuth flow (unofficial; mirrors Claude Code's public client)."""
import os
from pathlib import Path

CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
# Claude Code 2.1.337 uses claude.com/cai/...; the older host was https://claude.ai/oauth/authorize
AUTH_URL = os.environ.get("CLAUDE_AUTHORIZE_URL", "https://claude.com/cai/oauth/authorize")
TOKEN_URL = os.environ.get("CLAUDE_TOKEN_URL", "https://platform.claude.com/v1/oauth/token")
REDIRECT_URI = os.environ.get("CLAUDE_REDIRECT_URI", "https://platform.claude.com/oauth/code/callback")
USAGE_URL = os.environ.get("CLAUDE_USAGE_URL", "https://api.anthropic.com/api/oauth/usage")

# Usage-only: no user:inference, so the token cannot call the model.
SCOPES = os.environ.get("CLAUDE_SCOPES", "user:profile")

DATA_DIR = Path(os.environ.get("CLAUDE_USAGE_DIR", Path(__file__).resolve().parent.parent / ".tokens"))
TOKENS_FILE = DATA_DIR / "tokens.json"
PENDING_FILE = DATA_DIR / "pending.json"

REFRESH_MARGIN_S = 300  # refresh 5 min before expiry
POLL_INTERVAL_S = int(os.environ.get("CLAUDE_USAGE_INTERVAL", "300"))  # console update period
