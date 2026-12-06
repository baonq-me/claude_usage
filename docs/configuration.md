# Configuration

All settings are environment variables. The endpoints are unofficial, so every host can be overridden.

| Variable | Default | Notes |
|---|---|---|
| `CLAUDE_SCOPES` | `user:profile` | The only scope needed. Don't add others |
| `CLAUDE_FULL_SIGN_IN_LINK` | unset | `1` prints the long sign-in link instead of the short one |
| `CLAUDE_AI_ORIGIN` | `https://claude.ai` | Host of the short sign-in link |
| `CLAUDE_AUTHORIZE_URL` | `https://claude.com/cai/oauth/authorize` | Long-link login page. Older: `https://claude.ai/oauth/authorize`. Overriding it turns off the short link |
| `CLAUDE_TOKEN_URL` | `https://platform.claude.com/v1/oauth/token` | Older: `https://console.anthropic.com/v1/oauth/token` |
| `CLAUDE_REDIRECT_URI` | `https://platform.claude.com/oauth/code/callback` | Must match the token host. Overriding it turns off the short link |
| `CLAUDE_USAGE_URL` | `https://api.anthropic.com/api/oauth/usage` | Usage endpoint |
| `CLAUDE_USAGE_INTERVAL` | `300` | Seconds between console updates |
| `NO_COLOR` | unset | Any value turns console colours off |

There is no setting for where tokens are stored, because they are never stored. They live in memory only.
