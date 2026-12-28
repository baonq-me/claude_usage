# CLAUDE.md

## Project
- A Python CLI and library that reads Claude subscription usage (5-hour and 7-day windows) through an OAuth PKCE flow. It will drive a display device.
- Package: `claude_usage/`
  - `config.py`: constants and environment variable overrides
  - `oauth.py`: login URL, code exchange, token refresh
  - `net.py`: HTTP with timeouts and retry/backoff on transient network failures
  - `profile.py`: account profile (name, email, plan, org) from `/api/oauth/profile`; email masking
  - `usage.py`: fetches and summarizes usage (5-hour, 7-day, and per-model weekly limits such as Fable from `limits[]`)
  - `store.py`: in-memory secret store (never writes to disk)
  - `console.py`: update loop (Poller, background fetch) driving the live view; one line per update without a terminal
  - `alerts.py`: joins readings, method and logs into the alerts shown by the console and the web page
  - `forecast.py`: early-limit estimates (pace, routine, odds, all) and steady alerts; pure
  - `history_logs.py`: read-only, incremental reader of Claude Code's local logs (token counts only)
  - `report.py`: weekly totals, filters and CSV exports from the logs; pure
  - `imports.py`: the data folder `~/.claude_usage`: `export`, reading other machines' files, saving uploads
  - `merge.py`: parses exported CSV files and combines machines without counting a reply twice; pure
  - `settings.py`: saved settings (`~/.claude_usage/settings.json`); flag, then environment variable, then saved, then default
  - `setup_screen.py`: the Setup screen (F2), pure
  - `updates.py`: opt-in updates from GitHub releases: check, verify, install, put back
  - `shapes.py`: plain data classes shared by the forecast, log reader, console and web page
  - `views.py`: the htop-style screen (pure), in-memory history, key and mouse actions
  - `web.py`: the local dashboard server, beside the console (one poller for both) or alone with `serve` (127.0.0.1; pages and CSV files, plus the protected import form)
  - `web_page.py`: the dashboard page (HTML and SVG as a string), works without JavaScript; pure
  - `tui.py`: stdlib terminal engine after htop (no curses): key and SGR mouse decoder, scroll panel, function bar, diff screen, terminal restore
  - `__main__.py`: the CLI (sign in, then console or `--once`)

## Rules
- Use Python with the venv in `.venv` (`source .venv/bin/activate`). Add dependencies to `requirements.txt`.
- Scope is usage-only. Never add the `user:inference` scope, and never call model or inference endpoints.
- Secrets (tokens, PKCE verifier) live in memory only. Never write them to disk, files, caches or logs. This project is a demonstration of reading usage.
- Claude Code's local logs (`~/.claude/projects/**/*.jsonl`) may be read, read-only, for the `routine`, `odds` and `all` forecast methods and for the `serve` dashboard. Take only token counts, model, time, session id and the project's folder name. Never read out, keep or show message text. Nothing from the logs is written to disk, except CSVs the user downloads, writes with `export`, or imports (kept in the data folder, `~/.claude_usage` by default). Those hold token counts, never message text, a name or an email. `pace` and the console must not read them on their own: with `pace`, the dashboard that runs beside the console reads them only once its page is opened (`Dashboard.wake`).
- The dashboard server binds to 127.0.0.1 only, checks the `Host` header, and never shows an account name or email. A request that changes something must also check `Origin` and the page's token.
- Count every reply once, by `reply_id`. Imported replies never feed the limit estimates: they are older than the live %.
- Personal data (account name, email, organization) is shown only in the full-screen console, never in `--once` or no-terminal output, and the email is masked unless `--show-email`.
- After adding or removing tests, run `python -m tests.counts --write` so the count tables in the test READMEs stay current (`tests/unit/test_counts.py` fails otherwise). Give every test file a module docstring: a short first line, then a `Checks:` paragraph.
- Tests never touch the network. Use mocks, the fake local server, or `tests/support/fault_proxy.py` for bad-network cases.
- All HTTP goes through `net.py`, never `requests` directly, so timeouts and retries apply everywhere.
- Refresh tokens can rotate, so replace the stored record right after every refresh.
- Updates stay opt-in: with both options off, contact GitHub only when the user asks (Check now, `update`). Install only after every check in `docs/updates.md`, never into a git clone, and never while the program runs. Send GitHub nothing personal.
- A release is a pushed tag `vX.Y.Z` that equals `__version__`. Publish one only when the user asks for it.
- The endpoints are unofficial. Keep hosts and scopes overridable through environment variables, not hard-coded at call sites.
- `docs/anthropic-apis.md` records every Anthropic endpoint the repo calls. Update it in the same change whenever a call is added, removed or changed, including its "checked live" table.
- Commit messages must not mention Claude.
- Every folder has a `README.md`, except `.github`: GitHub would show it instead of the main one. Documentation goes in `docs/` as Markdown. Keep `README.md` short: what this is, why it exists, how to use it.
- Changelog: one file per day in `changelog/YYYY-MM-DD.md`. Add each change under that day's Added/Changed/Fixed sections.
- Commit as `baonq-me <quocbao747@gmail.com>`. Message format: `module: what changed`.
- Work on a branch for every change, never directly on `main`:
  1. Branch from an up-to-date `main`, named `<module>/<short-description>` (e.g. `console/account-header`).
  2. Make and commit the change there (code, tests, docs and the changelog together).
  3. Test and verify on the branch: the full `pytest` suite must pass, plus a manual check where it applies (e.g. render the screen, run the CLI).
  4. Merge into `main` only after that, with `git merge --no-ff <branch>` and message `merge: <branch>`, then delete the branch.
  5. When the work is done, commit everything and push `main` to `origin`. No need to ask first.

## Run
```bash
source .venv/bin/activate
python -m claude_usage            # sign in, then live console with the web dashboard beside it (--no-web: console only)
python -m claude_usage --once     # sign in, print once
python -m claude_usage export     # write this computer's token counts for another machine's dashboard
python -m claude_usage serve      # sign in, then only the web dashboard on 127.0.0.1:8765
pip install -r requirements-dev.txt && pytest   # tests
python -m tests.counts --write                  # refresh the test-count tables
```
