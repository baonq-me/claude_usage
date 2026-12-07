# Test support

These are helpers shared by the test groups. They contain no tests.

## `fake_server.py`

`FakeServer` runs on `127.0.0.1`, port 0.

- **`POST /v1/oauth/token`:**
  - The code grant checks PKCE when `challenge` is set and rejects codes in `bad_codes`.
  - The refresh grant rotates both tokens and returns `refresh_token_expires_in`.
- **`GET /api/oauth/usage`:**
  - Checks the Bearer token.
  - `fail_first_usage` answers the first call with 401.
  - `usage_faults` queues answers such as `[(503, {}), (429, {"Retry-After": "60"})]`.
  - The default response includes a `limits[]` array with a Fable weekly row (`resets_at` in Unix seconds) and an Opus row, which the default settings hide.
  - The default response includes `extra_usage` (enabled, $12.40 used of a $50.00 monthly limit, in cents).
- **`GET /api/oauth/profile`:**
  - Checks the Bearer token; `profile_url` gives the address.
  - `profile` is the response (Alex Tran, alex@example.com, Example Co, plan "Max 20x").
  - `profile_faults` queues answers like `usage_faults`, e.g. `[(401, {})]` to force a refresh.
- **`requests`:** logs every request.

## `fault_proxy.py`

`FaultProxy(host, port, seed=0)` is a TCP proxy on `127.0.0.1` that breaks connections on purpose.

- **Choosing the fault for each new connection:**
  1. The next entry queued with `plan(*modes)`.
  2. Otherwise, a seeded random `drop_rate`, which applies `drop_mode`.
  3. Otherwise, `default`.
- **Modes:**
  - `pass`
  - `reset` (RST)
  - `close` (FIN, no reply)
  - `hang`
  - `slow` (`chunk`, `delay`)
  - `truncate` (`nbytes` or `fraction`)
  - `reset_after_request`: the server processes the request, the client gets an RST
  - `delay` (`delay`)
- **Mode parameters:** pass them as a tuple, e.g. `("slow", {"chunk": 8})`.
- **Outages:** `down()` refuses new connections, and `up()` listens on the same port again.
- **Records:** `connections` and `log` show what happened.

## `mocks.py`

- **`fake_response(status, body, text)`:** a stand-in for `requests.Response`.
- **`token_body(...)`:** a token-endpoint JSON body.
