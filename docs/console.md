# Console

`python -m claude_usage` signs you in, then opens a live view. Use `--once` to print usage once and exit instead.

## Screen

| Line | Meaning |
|---|---|
| `5-hour`, `7-day` bars | Percent of the window used. Yellow at 70% or more, red at 90% or more |
| `resets …` | When the window resets, in local time, with a countdown |
| `Fable` bar + `weekly resets …` | The Fable weekly limit and when it resets. Hidden when the server reports none. Other models can be added with `CLAUDE_MODEL_LIMITS` (see [configuration.md](configuration.md)) |
| `login again by …` | When the refresh token expires. After that, restart the program to sign in again. See [oauth.md](oauth.md#when-you-must-log-in-again). Red when less than 3 days are left |
| `updated … · next update in …` | Time of the last successful update and a countdown to the next one |
| `retrying in … (N failed in a row)` | Shown instead of `next update in` after failed updates |
| `rate limited, next try in …` | The server returned 429. No request is sent until then |
| `error: …` | The last update failed. The previous numbers stay on screen |

## Bad networks

- **Each request** has a short timeout: 5 s to connect and 15 s to read (30 s for sign-in and refresh). Transient failures are retried twice with backoff: a refused or reset connection, a timeout, a reply cut off mid-way, and 5xx. A 503's `Retry-After` is honoured.
- **When an update still fails**, the previous numbers stay on screen and the console tries again sooner than usual: after 15 s, then 30 s, 60 s, and so on up to the update interval. One success brings the normal schedule back.
- **Rate limit (HTTP 429):** the tool sends no quick retries. Like Claude Code, it doesn't ask again until the server's `Retry-After` has passed, or for 5 minutes if there is none, capped at 1 hour. The status reads `rate limited, next try in …`, and `r` does nothing until then.
- **Updates run in a background thread**, so the countdown keeps ticking and `q` quits at once even while a request is stuck.
- **If the refresh reply is lost** after the server has already rotated the refresh token, the old token stops working. The console shows `refresh failed … invalid_grant`, and you need to restart and sign in again. No client can avoid this.
- The settings are in [configuration.md](configuration.md).

## Keys

- `r`: update now
- `q` or Ctrl-C: quit

## Options

- `--interval N`: seconds between updates. The default is 300, or `CLAUDE_USAGE_INTERVAL` when set.
- `NO_COLOR=1`: turn colours off.

## Without a terminal

When stdin or stdout is not a terminal, the tool prints one line per update and reads no keys. The sign-in code is read from stdin first:

```
2026-12-06 12:30:01 5-hour 24.0% used (resets 2026-12-06T15:00:00Z) | 7-day 91.0% used (resets …) | login again by Tue 05 Jan 2027 12:46 (in 29d 23h)
```

Tokens are in memory only. If the program stops, or the refresh token expires, the next run starts with a new sign-in.
