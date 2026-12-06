# Tests

## Run
- `source .venv/bin/activate`
- `pip install -r requirements-dev.txt && pytest`
- Takes about 12 s (215 tests); `pytest -q tests/test_unit_oauth.py` runs one file.

## Rules
- Tests never touch the network. Unit tests mock `requests.post` / `requests.get`; integration tests use a fake server on `127.0.0.1` (port 0).
- An autouse fixture in `conftest.py` blocks any socket connect that is not loopback.
- Tests never write secrets to disk. `store.clear()` runs before and after each test.
- Config is changed by patching attributes on `claude_usage.config` in-process; subprocess tests use `CLAUDE_*` env vars.

## Layout (flat)
- `conftest.py`: store reset, network guard, `default_config`, mock response helpers.
- `fake_server.py`: fake `POST /v1/oauth/token` (code + refresh grants, PKCE check, token rotation) and `GET /api/oauth/usage` (Bearer check, optional first 401, queued `usage_faults` such as 503/429 with `Retry-After`). Logs every request.
- `test_unit_oauth.py`: short link (scope bitmask, extra scopes, fallbacks), `start_login`, `finish_login` (state rules, errors), `_to_tokens` re-login rules, `refresh`, `get_valid_tokens`.
- `test_unit_usage.py`: usage headers, 401 -> refresh -> retry, errors, `summarize`.
- `test_unit_console.py`: `_fmt_span`, `relogin_text`, `render`, plain (non-TTY) loop.
- `test_unit_net.py`: retry on each transient error (refused, timeouts, cut-off body), give-up after all attempts, backoff doubling, 429/5xx retried, 4xx not, `Retry-After` honoured and capped, split connect/read timeouts.
- `test_unit_poller.py`: console schedule with a fake clock: backoff 15/30/60… up to the interval, last numbers kept, recovery resets backoff, an hour-long outage, background worker never raises.
- `test_unit_store.py`: copies on save/load, delete, clear.
- `test_unit_main.py`: login retries (`MAX_CODE_ATTEMPTS`, network errors included), `main()` modes and exit codes.
- `test_unit_no_disk.py`: full login + usage + refresh with all file writes made to fail; no `.tokens` dir.
- `test_integration_inprocess.py`: real HTTP to the fake server; PKCE enforced; refresh rotation; no `user:inference`.
- `test_integration_cli.py`: `python -m claude_usage --once` / `--once --raw` as a subprocess; bad code 3x -> exit 1; empty stdin -> exit 1; no new files in cwd or repo; no secrets in output.

## Fault injection
- `fault_proxy.py`: `FaultProxy(host, port, seed=0)`, a stdlib TCP proxy on `127.0.0.1` (port 0) to put in front of `FakeServer`. Faults apply per connection: `plan(*modes)` queue first, then `drop_rate`/`drop_mode` (seeded RNG), then `default`.
  - Modes: `pass`, `reset` (RST), `close` (FIN, no reply), `hang`, `slow` (`chunk`, `delay`), `truncate` (`nbytes` or `fraction`), `reset_after_request` (server processes it, client gets RST), `delay` (`delay`). Params as `("slow", {"chunk": 8})`.
  - `down()` refuses new connections; `up()` listens again on the same port. `connections` and `log` record what happened.
- `test_fault_proxy.py`: self-tests for every mode with `requests` + `FakeServer` (about 2.5 s).
- `test_integration_network.py`: the real package through `FaultProxy` (timeouts 0.4 s, 3 attempts):
  - **Single faults are hidden by a retry:** reset, close, hang, truncate, a reply lost after the server got the request, and two drops in a row.
  - **Poor wifi:** slow drip and high latency within the timeout succeed. Latency beyond the timeout is retried.
  - **Faults that don't clear:** they end in a clean, time-bounded error. `console._fetch` never raises.
  - **Outages:** refused connections, an outage followed by reconnect (with the console backoff), and a flapping link.
  - **Packet loss:** 30% random loss (seeded) is almost fully hidden, and mixed resets, hangs and truncations are handled.
  - **Overloaded server:** 429 and 5xx are retried, `Retry-After` is waited out, and an overload that doesn't clear is an error. A DNS failure is a clean error.
  - **Refresh during an outage:** tokens are kept and recover afterwards. A lost refresh reply gives a clear "refresh failed: invalid_grant" error, because the server already rotated the token and a new sign-in is needed.
  - **Sign-in:** it survives one dropped connection. With the server down it ends in a clean error.
  - **Real processes:** the CLI exits 1 without a traceback when the server is down and succeeds over a lossy link. In a real pty, the console quits on `q` within 1.5 s while a request hangs.

