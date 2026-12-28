# Configuration

These environment variables change the defaults. The endpoints are unofficial, so every host can be overridden.

| Variable | Default | Notes |
|---|---|---|
| `CLAUDE_SCOPES` | `user:profile` | The only scope needed. Don't add others |
| `CLAUDE_MODEL_LIMITS` | `Fable` | Per-model weekly limits to show. A comma list of model names, matched case-insensitively at the start of the name (`Fable` also matches "Fable 5"). `*` shows all of them, empty shows none |
| `CLAUDE_FULL_SIGN_IN_LINK` | unset | `1` prints the long sign-in link instead of the short one |
| `CLAUDE_AI_ORIGIN` | `https://claude.ai` | Host of the short sign-in link |
| `CLAUDE_AUTHORIZE_URL` | `https://claude.com/cai/oauth/authorize` | Long-link login page. Older: `https://claude.ai/oauth/authorize`. Overriding it turns off the short link |
| `CLAUDE_TOKEN_URL` | `https://platform.claude.com/v1/oauth/token` | Older: `https://console.anthropic.com/v1/oauth/token` |
| `CLAUDE_REDIRECT_URI` | `https://platform.claude.com/oauth/code/callback` | Must match the token host. Overriding it turns off the short link |
| `CLAUDE_PROFILE_URL` | `https://api.anthropic.com/api/oauth/profile` | Account profile (name, email, plan, organization), read after the first update and every 24 h |
| `CLAUDE_USAGE_URL` | `https://api.anthropic.com/api/oauth/usage` | Usage endpoint |
| `CLAUDE_USAGE_INTERVAL` | `300` | Seconds between console updates |
| `CLAUDE_CONNECT_TIMEOUT` | `5` | Seconds to wait for a connection |
| `CLAUDE_READ_TIMEOUT` | `15` | Seconds to wait for data from the server |
| `CLAUDE_HTTP_RETRIES` | `2` | Extra attempts after a transient failure: refused, reset, timeout, cut-off reply or 5xx. `0` turns retries off. 429 is never retried (see below) |
| `CLAUDE_RETRY_BACKOFF` | `0.5` | Wait before the first retry, doubling after that (0.5, 1, 2…). A server's `Retry-After` is used instead when present, capped at 30 s |
| `CLAUDE_TOKEN_READ_TIMEOUT` | `30` | Read timeout for sign-in and refresh requests. It is longer because a lost refresh reply forces a new sign-in |
| `CLAUDE_CONSOLE_RETRY` | `15` | After a failed console update, wait this long before trying again, doubling up to the update interval |
| `CLAUDE_USAGE_MOUSE` | `1` | `0` leaves the mouse alone (normal text selection, no wheel scrolling or clicks). Same as `--no-mouse` |
| `CLAUDE_USAGE_WHEEL_ROWS` | `3` | History rows scrolled per mouse-wheel notch. htop uses 10, but this panel is shorter |
| `CLAUDE_USAGE_SHOW_EMAIL` | `0` | `1` shows the full email in the console header instead of `a•••@example.com`. Same as `--show-email` |
| `CLAUDE_USAGE_METHOD` | `pace` | How early-limit alerts are estimated: `pace`, `routine`, `odds` or `all`. Same as `--method`. See [console.md](console.md#early-limit-alerts) |
| `CLAUDE_USAGE_WEB` | `1` | `0` runs the console without the web dashboard beside it. Same as `--no-web`. `serve` ignores it |
| `CLAUDE_USAGE_PORT` | `8765` | Port of the web dashboard, beside the console or with `serve`. Same as `--port`. The address is always `127.0.0.1` |
| `CLAUDE_USAGE_DATA_DIR` | `~/.claude_usage` | Folder for the exports of all machines. The dashboard reads it, `export` and the Import button write to it. Same as `--data-dir`. See [machines.md](machines.md) |
| `CLAUDE_USAGE_MACHINE` | `machine-` and a short code | This computer's name in exports. Same as `--machine` |
| `CLAUDE_USAGE_UPDATE_CHECK` | `0` | `1` looks for a new version once a day. See [updates.md](updates.md) |
| `CLAUDE_USAGE_AUTO_UPDATE` | `0` | `1` also installs it at the next start |
| `CLAUDE_USAGE_RELEASES_URL` | this repository's releases | Where new versions are looked for |
| `CLAUDE_USAGE_SETTINGS` | `~/.claude_usage/settings.json` | The saved settings |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude Code's own setting. Its local logs are read from `projects/` in this folder. With `pace`, the console reads them only once the dashboard page is opened |
| `NO_COLOR` | unset | Any value turns console colours off |

There is no setting for where tokens are stored, because they are never stored. They live in memory only.

Rate limit (HTTP 429) from the usage endpoint is not retried. Like Claude Code, the tool doesn't ask again for the server's `Retry-After` seconds, or for 5 minutes if there is none, capped at 1 hour.

## Saved settings

- Setup (`F2` in the console) saves to `~/.claude_usage/settings.json`, readable by you only. It never holds tokens, a name or an email address.
- What wins: command-line flag, then environment variable, then saved setting, then default. Setup shows when a flag or variable overrides an option.
- A damaged file or value is ignored, and the program says so at the start.
