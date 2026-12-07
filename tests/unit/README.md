# Unit tests

One module at a time, with `requests` mocked through `net.requests`. Run with `pytest tests/unit`.

| File | Covers |
|---|---|
| `test_oauth.py` | Short link (scope bitmask, extra scopes, fallbacks), `start_login`, `finish_login` (state rules, errors), `_to_tokens` re-login rules, refresh, `get_valid_tokens`, errors that never echo secrets, `user:inference` refused |
| `test_usage.py` | Usage headers, 401 then refresh then retry, errors, `summarize`, 429 raises `RateLimited` with the right hold (Retry-After, default 5 min, cap 1 h) and no retry |
| `test_model_limits.py` | Fable and other per-model weekly rows from `limits[]`: added after the plan windows, `percent_precise` preferred, epoch or ISO `resets_at`, malformed rows skipped, name matching (case, start of name only), the `CLAUDE_MODEL_LIMITS` list, `*` and empty, duplicates |
| `test_net.py` | Retry on each transient error, giving up, doubling backoff, 5xx retried, 4xx and 429 not, `Retry-After` honoured and capped, split connect/read timeouts |
| `test_poller.py` | Console schedule with a fake clock: backoff 15/30/60 s… up to the interval, last numbers kept, recovery, an hour-long outage, rate-limit hold (even `r` waits), background worker never raises |
| `test_console.py` | `_fmt_span`, `relogin_text`, the no-terminal loop (including the Fable part), fetch error wrapping |
| `test_views.py` | The three layouts at many sizes (never wider or taller than the terminal), htop meters and bars, the history panel and scrolling, status states, colours, help, the F2 cycle order, keys, wheel and function-bar clicks to actions |
| `test_main.py` | Code retries, `main()` modes and exit codes |
| `test_store.py` | Copies on save/load, delete, clear |
| `test_no_disk.py` | Full sign-in, fetch and refresh with every file write made to fail |
| `test_tui.py` | Terminal engine: key/F-key/SGR mouse decoding (every split point), `Panel` scroll clamp, `FunctionBar` hit/render, `fit`/`visible_len`, diff `Screen`, `Terminal` enter/restore on a pty (SIGWINCH, SIGTERM, handlers put back) |
