# claude_usage (package)

| Module | Role |
|---|---|
| `__main__.py` | The CLI: prints the sign-in link, reads the code (3 tries), then runs the console, or prints once with `--once` / `--raw` |
| `config.py` | Constants and environment-variable overrides. The hosts are unofficial, so all of them can be overridden |
| `oauth.py` | PKCE sign-in: short or long link, code exchange, token refresh, `relogin_at` rules |
| `usage.py` | `GET /api/oauth/usage` (refreshes and retries once on a 401) and `summarize()` |
| `console.py` | The live view, or one line per update when there is no terminal |
| `store.py` | The in-memory secret store. Nothing is written to disk |

Details are in [../docs](../docs).
