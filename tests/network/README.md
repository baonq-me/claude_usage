# Network tests

Bad networks, simulated on loopback. `support/fault_proxy.py` sits between the package and the fake server and breaks connections the way a poor link does from an HTTP client's point of view. Run with `pytest tests/network`.

- **Timeouts:** connect and read timeouts are 0.4 s, with 3 attempts.
- **What "packet loss" means here:** what a client sees from it (resets, hangs, cut-off replies), not real dropped IP packets.

| File | Covers |
|---|---|
| `test_fault_proxy.py` | Self-tests for every proxy mode |
| `test_bad_network.py` | See below |

`test_bad_network.py` covers:

- **Single faults, hidden by a retry:** reset, close, hang, truncate, a reply lost after the server got the request, and two drops in a row.
- **Poor wifi:** a slow drip and high latency within the timeout succeed, and latency past the timeout is retried.
- **Faults that persist:** they end in a clean, time-bounded error, and `console._fetch` never raises.
- **Outages:** refused connections, outage then reconnect (with the console backoff), a flapping link, and a real running process (no-terminal mode) that survives an outage and recovers.
- **Packet loss:** 30% seeded random loss is almost fully hidden, and mixed resets, hangs and truncations are handled.
- **Overloaded server:** 5xx is retried, `Retry-After` is waited out, and an overload that never clears is an error.
- **Rate limit (429):** one request, then no new request until the hold ends, even if `r` is pressed.
- **DNS failure:** a clean error.
- **Token refresh:** during an outage the tokens are kept and recover afterwards. A lost refresh reply gives a clear "refresh failed: invalid_grant" error, because the server already rotated the token.
- **Sign-in:** it survives one dropped connection, and with the server down it ends in a clean error.
- **CLI:** exits 1 without a traceback when the server is down, and succeeds over a lossy link.
- **Console:** in a real pty it quits on `q` within 1.5 s while a request hangs.
