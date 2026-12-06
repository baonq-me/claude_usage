# CLAUDE.md

## Project
- A Python CLI and library that reads Claude subscription usage (5-hour and 7-day windows) through an OAuth PKCE flow. It will drive a display device.
- Package: `claude_usage/`
  - `config.py`: constants and environment variable overrides
  - `oauth.py`: login URL, code exchange, token refresh
  - `usage.py`: fetches and summarizes usage
  - `store.py`: JSON token store with 0600 permissions
  - `console.py`: live usage view (default command), shows when login is needed again
  - `__main__.py`: the CLI

## Rules
- Use Python with the venv in `.venv` (`source .venv/bin/activate`). Add dependencies to `requirements.txt`.
- Scope is usage-only. Never add the `user:inference` scope, and never call model or inference endpoints.
- Never commit tokens. `.tokens/` is git-ignored. Don't print access or refresh tokens in logs.
- Refresh tokens can rotate, so save new tokens right after every refresh.
- The endpoints are unofficial. Keep hosts and scopes overridable through environment variables, not hard-coded at call sites.
- Commit messages must not mention Claude.
- Documentation goes in `docs/` as Markdown. Keep `README.md` short: what this is, why it exists, how to use it.
- Changelog: one file per day in `changelog/YYYY-MM-DD.md`. Add each change under that day's Added/Changed/Fixed sections.
- Commit as `baonq-me <quocbao747@gmail.com>`. Message format: `module: what changed`.

## Run
```bash
source .venv/bin/activate
python -m claude_usage login     # one-time
python -m claude_usage usage
```
