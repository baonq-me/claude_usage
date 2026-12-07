# claude_usage (package)

| Module | Role |
|---|---|
| `__main__.py` | The CLI: prints the sign-in link, reads the code (3 tries), then runs the console, or prints once with `--once` / `--raw` |
| `config.py` | Constants and environment-variable overrides. The hosts are unofficial, so all of them can be overridden |
| `oauth.py` | PKCE sign-in: short or long link, code exchange, token refresh, `relogin_at` rules |
| `net.py` | HTTP with short timeouts and retry/backoff for transient failures: refused, reset, timeout, cut-off reply, 5xx. 429 is passed to the caller, never retried |
| `usage.py` | `GET /api/oauth/usage` (refreshes and retries once on a 401, raises `RateLimited` with a hold on a 429). `summarize()` returns the 5-hour and 7-day windows plus per-model weekly limits such as `fable_7d` from `limits[]` |
| `console.py` | The update loop: `Poller` (schedule, backoff, rate-limit hold) and a background fetch thread. It drives the full-screen TUI, or prints one line per update without a terminal |
| `views.py` | Pure layouts (htop, compact, line) as `(state, width, height) → lines`, the in-memory `History`, the F2 cycle, and mapping keys and mouse to actions |
| `store.py` | The in-memory secret store. Nothing is written to disk |
| `tui.py` | Stdlib terminal UI engine after htop, no curses: raw ANSI output, SGR mouse and key `Decoder`, scrolling `Panel`, clickable `FunctionBar`, diff `Screen`, `Terminal` session that always restores the terminal |

Details are in [../docs](../docs).
