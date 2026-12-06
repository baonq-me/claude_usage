# Console

`python -m claude_usage` signs you in, then opens a live view. Use `--once` to print usage once and exit instead.

## Screen

| Line | Meaning |
|---|---|
| `5-hour`, `7-day` bars | Percent of the window used. Yellow at 70% or more, red at 90% or more |
| `resets …` | When the window resets, in local time, with a countdown |
| `login again by …` | When the refresh token expires. After that, restart the program to sign in again. See [oauth.md](oauth.md#when-you-must-log-in-again). Red when less than 3 days are left |
| `updated … · next update in …` | Time of the last successful update and a countdown to the next one |
| `error: …` | The last update failed. The previous numbers stay on screen |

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
