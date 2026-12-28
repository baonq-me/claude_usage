# claude_usage (package)

| Module | Role |
|---|---|
| `__main__.py` | The CLI: prints the sign-in link, reads the code (3 tries), then runs the console, or prints once with `--once` / `--raw` |
| `config.py` | Constants and environment-variable overrides. The hosts are unofficial, so all of them can be overridden |
| `oauth.py` | PKCE sign-in: short or long link, code exchange, token refresh, `relogin_at` rules |
| `net.py` | HTTP with short timeouts and retry/backoff for transient failures: refused, reset, timeout, cut-off reply, 5xx. 429 is passed to the caller, never retried |
| `usage.py` | `GET /api/oauth/usage` (refreshes and retries once on a 401, raises `RateLimited` with a hold on a 429). `summarize()` returns the 5-hour and 7-day windows plus per-model weekly limits such as `fable_7d` from `limits[]`. `extra_usage()` returns pay-as-you-go credits in major units (minor-unit exponent per currency) |
| `profile.py` | `GET /api/oauth/profile` (same scope, refresh and 429 handling as usage; errors never include the body). `summarize()` returns name, email, plan, tier and org, each a cleaned string or None; `mask_email()` hides the email for display |
| `console.py` | The update loop: `Poller` (schedule, backoff, rate-limit hold) and a background fetch thread. It drives the full-screen TUI, or prints one line per update without a terminal |
| `views.py` | Pure layouts (htop, compact, line) as `(state, width, height) → lines`. The htop header has bar meters on the left and text meters (Account, Plan, Extra usage, Sign-in, Updates, Uptime) on the right, stacked below 96 columns. Also the in-memory `History`, the F2 cycle, and mapping keys and mouse to actions |
| `alerts.py` | `Forecaster`: feeds each update to the chosen forecast method and keeps the alerts. `LogFeed`: refreshes the local logs in a background thread |
| `forecast.py` | Pure maths: will a window likely reach 100% well before its reset? Methods `pace`, `routine`, `odds` and `all`, plus `Samples` (live readings), `Volume` (token sums) and `AlertTracker` (two checks in a row) |
| `history_logs.py` | Reads token counts, model, time, session and folder name from Claude Code's local logs, read-only and incrementally. Never message text |
| `report.py` | Weekly totals, filters and CSV text from those replies. Pure |
| `imports.py` | The data folder (`~/.claude_usage`): `export` writes this computer's replies, `Folder` reads other machines' files and keeps uploaded ones |
| `merge.py` | Reads an exported CSV back and combines machines, each reply once. Pure |
| `shapes.py` | Plain data classes shared by the forecast, log reader, console and web page. No I/O |
| `web.py` | `serve`: a standard-library server on 127.0.0.1. `Dashboard` updates usage, logs and estimates in one background thread; requests render the page or a CSV. Checks the `Host` header; the import form also needs the page's token and `Origin` |
| `web_page.py` | The dashboard page as one HTML string: charts are SVG drawn here, every value is escaped, nothing external. Pure |
| `store.py` | The in-memory secret store. Nothing is written to disk |
| `tui.py` | Stdlib terminal UI engine after htop, no curses: raw ANSI output, SGR mouse and key `Decoder`, scrolling `Panel`, clickable `FunctionBar`, diff `Screen`, `Terminal` session that always restores the terminal |

Details are in [../docs](../docs).
