# claude_usage

Shows how much of your Claude subscription limit is left (5-hour and 7-day windows), for a small display device.

It handles the OAuth PKCE login itself: you open a login URL, copy the `CODE#STATE` string the callback page shows, and the tool exchanges it for tokens. It requests the `user:profile` scope only, without `user:inference`, so the token can read usage but cannot call the model.

> ⚠️ **Unofficial.** This reuses Claude Code's public OAuth client and an undocumented usage endpoint, and none of it has been tested against the live endpoints. Anthropic's terms say subscription OAuth tokens are meant for Claude Code and claude.ai only. Use it only for personal reading of your own usage.

## Setup

```bash
cd ~/Code/claude_usage
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

### 1. Log in (once)

Interactive:

```bash
python -m claude_usage login
# open the printed URL, log in, copy CODE#STATE from the page, paste it into the prompt
```

Two steps, for when the code arrives later (e.g. typed into the device):

```bash
python -m claude_usage login-url             # prints the URL and saves the PKCE verifier/state
python -m claude_usage exchange 'CODE#STATE'
```

### 2. Read usage

```bash
python -m claude_usage usage         # summary
python -m claude_usage usage --raw   # full JSON
```

Example output:

```
five_hour  used  23.0%  left  77.0%  resets 2026-12-06T15:00:00Z
seven_day  used  41.0%  left  59.0%  resets 2026-12-10T08:00:00Z
```

### Other commands

```bash
python -m claude_usage refresh   # force a token refresh
python -m claude_usage logout    # delete stored tokens
```

## Token storage

- Tokens are saved in `.tokens/tokens.json`, with mode 0600 and the folder at 0700. The folder is git-ignored.
- The access token is refreshed automatically 5 minutes before it expires.
- If a request returns 401, the tool refreshes once and retries.

## Configuration (environment variables)

| Variable | Default | Notes |
|---|---|---|
| `CLAUDE_SCOPES` | `user:profile` | Try `user:profile user:sessions:claude_code` if login or usage is rejected |
| `CLAUDE_TOKEN_URL` | `https://platform.claude.com/v1/oauth/token` | Older host: `https://console.anthropic.com/v1/oauth/token` |
| `CLAUDE_REDIRECT_URI` | `https://platform.claude.com/oauth/code/callback` | Must match the token host. Older: `https://console.anthropic.com/oauth/code/callback` |
| `CLAUDE_USAGE_DIR` | `./.tokens` | Where the token and pending-login files are stored |

## Endpoints

| Step | Request |
|---|---|
| Authorize | `https://claude.ai/oauth/authorize` (PKCE S256, `code=true`) |
| Token | `POST {TOKEN_URL}`. Code exchange sends JSON; refresh sends a form-encoded body |
| Usage | `GET https://api.anthropic.com/api/oauth/usage` with `Authorization: Bearer …` and `anthropic-beta: oauth-2025-04-20` |

The usage response has `five_hour` and `seven_day` objects. Each holds `utilization` (a percentage from 0 to 100) and `resets_at`. Either object can be `null`.
