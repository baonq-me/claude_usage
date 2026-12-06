# Tests

## Run
- `source .venv/bin/activate`
- `pip install -r requirements-dev.txt && pytest`
- Takes about 5 s; `pytest -q tests/test_unit_oauth.py` runs one file.

## Rules
- Tests never touch the network. Unit tests mock `requests.post` / `requests.get`; integration tests use a fake server on `127.0.0.1` (port 0).
- An autouse fixture in `conftest.py` blocks any socket connect that is not loopback.
- Tests never write secrets to disk. `store.clear()` runs before and after each test.
- Config is changed by patching attributes on `claude_usage.config` in-process; subprocess tests use `CLAUDE_*` env vars.

## Layout (flat)
- `conftest.py`: store reset, network guard, `default_config`, mock response helpers.
- `fake_server.py`: fake `POST /v1/oauth/token` (code + refresh grants, PKCE check, token rotation) and `GET /api/oauth/usage` (Bearer check, optional first 401). Logs every request.
- `test_unit_oauth.py`: short link (scope bitmask, extra scopes, fallbacks), `start_login`, `finish_login` (state rules, errors), `_to_tokens` re-login rules, `refresh`, `get_valid_tokens`.
- `test_unit_usage.py`: usage headers, 401 -> refresh -> retry, errors, `summarize`.
- `test_unit_console.py`: `_fmt_span`, `relogin_text`, `render`, plain (non-TTY) loop.
- `test_unit_store.py`: copies on save/load, delete, clear.
- `test_unit_main.py`: login retries (`MAX_CODE_ATTEMPTS`, network errors included), `main()` modes and exit codes.
- `test_unit_no_disk.py`: full login + usage + refresh with all file writes made to fail; no `.tokens` dir.
- `test_integration_inprocess.py`: real HTTP to the fake server; PKCE enforced; refresh rotation; no `user:inference`.
- `test_integration_cli.py`: `python -m claude_usage --once` / `--once --raw` as a subprocess; bad code 3x -> exit 1; empty stdin -> exit 1; no new files in cwd or repo; no secrets in output.
