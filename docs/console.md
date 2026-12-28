# Console

`python -m claude_usage` signs you in, then opens a full-screen live view in the style of htop. The web dashboard runs beside it. Use `--once` to print usage once and exit instead.

## Web dashboard beside the console

- The [dashboard](dashboard.md) is on `http://127.0.0.1:8765` while the console runs. The address is in the header. No browser is opened for you.
- One sign-in and one usage request per update serve both, so they show the same numbers and alerts.
- Quitting the console stops the dashboard.
- With `pace`, the local logs are read only once you open the page. The data folder is always left alone until then. The first page takes a few seconds to fill in.
- If the port is taken, the next free one is used (8766, 8767, …). The header shows the real address. Two consoles can run at the same time, each with its own dashboard.
- If the port can't be used at all, the console works without the dashboard and shows `Web: off` and why.
- `--no-web` or `CLAUDE_USAGE_WEB=0` runs the console alone. `serve` runs the dashboard alone.

## Layouts

There are three layouts. `F2` or `l`, or a click on `F2Layout`, moves to the next one: **htop → compact → line → htop**. Pick the starting layout with `--layout` or `CLAUDE_USAGE_LAYOUT`. A layout you switch to lasts only while the program runs.

### htop (default)

The header is organized like htop's. Bar meters (usage windows) are in the left half, and text meters (account and session) are in the right half, with cyan labels and bold values. Below 96 columns, the text meters move under the bars, and two short ones share a row when they fit.

```
 5-hour [|||||||||||||||||||||||||||||| 71.0% 2h09m] Account: Alex Tran a•••@example.com
 7-day  [|||||||||||||||||||||||||||||| 74.0% 2d16h] Plan: Max 20x · Example Co
 Fable  [|||||||||                      21.0% 2d16h] Alert: 5-hour ~23:20 + 7-day ~Wed 10:30
                                                     Extra usage: $12.40 of $50.00 (25%)
                                                     Sign-in: 29d0h left · token refresh 51m00s
                                                     Updates: 27 ok · 1 failed · next 4m56s
                                                     Web: http://127.0.0.1:8765
                                                     Uptime: 2h13m
 TIME     5-HOUR  7-DAY  FABLE  EVENT
 22:16:39   71.0   74.0   21.0  ok
 22:11:39   68.0   74.0   21.0  ok
 22:06:39      -      -      -  refused · retry 15s
 22:01:39   66.0   73.0   21.0  ok
 21:56:39   64.0   73.0   21.0  ok
F1Help  F2LayoutF5UpdateF9Clear F10Quit
```

| Part | Meaning |
|---|---|
| Bar meters (left) | One row per window: a bar of % used, the % used, and the countdown to its reset. Green, then yellow at 70%, red at 90%. `Fable` is the Fable weekly limit, hidden when the server reports none. Add other models with `CLAUDE_MODEL_LIMITS` |
| `Account:` | Display name (or full name) and email, masked as `a•••@example.com` unless `--show-email`. `…` while loading, `unavailable` if the profile can't be read |
| `Plan:` | Plan (e.g. `Max 20x`, or Max/Pro/Team/Enterprise from the organization type) · organization name |
| `Alert:` | Only when a limit is likely to be reached early, see [below](#early-limit-alerts) |
| `Extra usage:` | Overage spend this billing period, e.g. `$12.40 of $50.00 (25%)`. Shown only when extra usage is turned on |
| `Sign-in:` | Time left until you must sign in again (red under 3 days) · when the access token is next refreshed |
| `Updates:` | Successful and failed updates so far · `next …`, or `updating…`, `retry …: reason`, `rate limited, next …` |
| `Web:` | The dashboard's address, or `off` and why. Left out with `--no-web` |
| `Uptime:` | How long this session has run, like htop's Uptime |
| History panel | One row per update or event, newest first: errors, retries, rate limits. It uses the rows left over below the meters. **The mouse wheel scrolls it** (3 rows per notch), and so do ↑ ↓, PgUp PgDn and Home End. It keeps the last 288 rows (24 h at 5 min) in memory only, never on disk |
| Function bar | `F1` help, `F2` layout, `F5` update, `F9` clear history, `F10` quit. Each label can be clicked |

### compact

```
Alex Tran · Max 20x · Example Co
5-hour ███████████░░░░░  71% │  2h09m  Tue 00:26 │ limit ~23:20
7-day  ████████████░░░░  74% │  2d16h  Thu 15:00 │ limit ~Wed 10:30
Fable  ███░░░░░░░░░░░░░  21% │  2d16h  Thu 15:00
22:16 · ↻4m56s · login 29d0h · r q l · 127.0.0.1:8765
```

A first line with name · plan · organization (no email; left out when the profile is unknown), then one line per window: the bar, % used, the countdown and the reset time (a date when it is more than 6 days away). The footer has the last update, the next update (`!retry …`, `rate limited …` or `updating…` when that applies), the sign-in time left, the keys, and the dashboard's address (or `off` and why).

### line

```
5h 71% 2h09m !23:20 │ 7d 74% 2d16h !Wed10:30 │ Fable 21% 2d16h │ ↻4m56s
```

A single status-bar line. `login …` is added only when less than 3 days are left.

## Early-limit alerts

The console stays quiet unless a limit is **likely to be reached well before it resets**. Then one red alert appears.

| Layout | One limit | Several |
|---|---|---|
| htop | `Alert: 7-day limit likely ~Wed 10:30, 1d4h early` | `Alert: 5-hour ~23:20 + 7-day ~Wed 10:30` |
| compact | `limit ~Wed 10:30` at the end of that window's line | the same on each line |
| line | `!Wed10:30` after that window | the same after each window |

- **Rules:** 100% must be expected at least 15 minutes before a 5-hour reset, or 3 hours before a weekly reset. Two updates in a row, at least 2 minutes apart, must agree, and two must disagree before an alert goes away. It ends at once when the limit is reached or a new window starts.
- **Update interval:** the 5-hour pace needs two readings within 65 minutes, so it stays silent with an `--interval` longer than that.
- **No estimate, no alert.** `F1` shows the method in use and why a window has no estimate yet.
- **`--once`** has a single reading, so it covers the weekly limits only.

Choose the method with `--method` or `CLAUDE_USAGE_METHOD`:

| Method | How it estimates | Reads local logs |
|---|---|---|
| `pace` (default) | You keep going as fast as now. 5-hour: the last 30 minutes, and only if that would use 1.5 times what is left. Weekly: the average since the window started | no (*) |
| `routine` | Your average for the same hours over the past 4 weeks | yes |
| `odds` | How many similar past windows used enough from this point to reach 100%. Weekly: the past 8 weeks, alert from 50%. 5-hour: the 20 most similar past windows, alert from 70% | yes |
| `all` | Runs all three. At least two must agree | yes |

(*) Opening the [dashboard](dashboard.md) page reads the logs for its report. The `pace` alerts still don't use them.

- **Expect false alerts with `pace`.** In a rough test on one user's logs, 3 to 5 in 10 were false. `odds` had the fewest, but stayed silent more often before a real hit.
- **Log methods count this computer only.** They turn tokens into % using what this computer's logs show for the current window. If much of the window's use came from another device or claude.ai, they can alert too early.
- **What is read from the logs:** token counts, model, time, session id and folder name from `~/.claude/projects` (or `$CLAUDE_CONFIG_DIR/projects`). Never message text. Nothing is written to disk.
- Claude Code deletes old logs after `cleanupPeriodDays` (30 by default). `routine` and `odds` need at least 4 weeks, so raise that setting to use them.

## Bad networks

- **Each request** has a short timeout: 5 s to connect and 15 s to read (30 s for sign-in and refresh). Transient failures are retried twice with backoff: a refused or reset connection, a timeout, a reply cut off mid-way, and 5xx. A 503's `Retry-After` is honoured.
- **When an update still fails**, the previous numbers stay on screen and the console tries again sooner than usual: after 15 s, then 30 s, 60 s, and so on up to the update interval. One success brings the normal schedule back.
- **Manual updates** (`F5`, `r`, or a click on `F5Update`) work at most once every 3 seconds. Extra presses do nothing. Scheduled updates and retries are not affected.
- **Rate limit (HTTP 429):** the tool sends no quick retries. Like Claude Code, it doesn't ask again until the server's `Retry-After` has passed, or for 5 minutes if there is none, capped at 1 hour. The status reads `Rate limited · next …`, and `F5`/`r` does nothing until then.
- **Updates run in a background thread**, so the countdown keeps ticking and the keys, mouse and `q` keep working even while a request is stuck. Failures also appear as rows in the history panel.
- **If the refresh reply is lost** after the server has already rotated the refresh token, the old token stops working. The console shows `refresh failed … invalid_grant`, and you need to restart and sign in again. No client can avoid this.
- The settings are in [configuration.md](configuration.md).

## When there is no countdown

| Shown | Meaning |
|---|---|
| `idle` | The 5-hour window hasn't started: the server sends no reset time until your next message starts a new window. In `--once` and log lines it reads `resets not started` |
| no 5-hour row | The server sent no 5-hour window: the plan has no 5-hour limit (e.g. verified Ultra accounts). Checked with made-up replies only |
| `–` | Another window (7-day, Fable…) without a reset time. In `--once` and log lines it reads `resets unknown` |
| `?` | The server sent a reset time in a format the tool can't read. `--once --raw` shows the raw value |

## Keys and mouse

| Key | Mouse | Action |
|---|---|---|
| `F2` `l` | click `F2Layout` | Next layout: htop → compact → line |
| `F5` `r` | click `F5Update` | Update now, at most once every 3 seconds (not during a rate-limit hold) |
| `F1` `?` | click `F1Help` | Help. Any key closes it |
| `F9` | click `F9Clear` | Clear the history (htop layout) |
| `F10` `q` Ctrl-C | click `F10Quit` | Quit |
| ↑ ↓ | wheel | Scroll the history 1 row, or 3 rows per wheel notch (htop layout) |
| PgUp PgDn, Home End | | Scroll a page; newest or oldest (htop layout) |

- **Mouse capture:** in the htop layout the mouse is captured with xterm's SGR mouse mode, so a plain drag doesn't select text. Shift-drag still does in most terminals. In compact and line the mouse has nothing to do, so capture is turned off and normal selection works. Use `--no-mouse` or `CLAUDE_USAGE_MOUSE=0` to never capture it.
- **macOS notes:** if the wheel does nothing in Terminal.app, turn on View → Allow Mouse Reporting. On a laptop keyboard the F-keys usually need `Fn`; the letter keys `l`, `r`, `?` and `q` do the same jobs. `F9` (clear) has no letter key.
- **Error messages** are cleaned into one short line (no line breaks or escape codes), so a server's HTML error page can't break the screen.
- **Full screen:** the console uses the terminal's alternate screen. When it exits by `q`, Ctrl-C, SIGTERM or an error, the terminal is put back as it was: mouse off, cursor shown, the previous screen back.

## How it is built (after htop)

The design follows [htop](https://github.com/htop-dev/htop)'s TUI. It is written with the standard library rather than curses: this Python links macOS's ncurses 6.0, which has no wheel-down event (`BUTTON5_PRESSED`).

| htop | Here |
|---|---|
| `CRT.c` `mousemask(BUTTON1_RELEASED \| BUTTON3_RELEASED \| BUTTON4_PRESSED \| BUTTON5_PRESSED)`, `mouseinterval(0)` | `tui.Decoder` reads SGR mouse reports: left release is a click, buttons 64 and 65 are the wheel |
| `CRT.c` `halfdelay()` | A 0.25 s `select()` tick; updates run in a background thread |
| `Panel.c` `PANEL_SCROLL(±CRT_scrollWheelVAmount)` and the `scrollV` clamp | `tui.Panel.scroll()`, kept within `0 … rows − height`; 3 rows per notch (`CLAUDE_USAGE_WHEEL_ROWS`) |
| `FunctionBar_synthesizeEvent` | `tui.FunctionBar.hit()` walks the label widths to find the clicked key |
| `ScreenManager.c` `redraw` / `force_redraw` | `tui.Screen` rewrites only the rows that changed, with a full redraw after a resize or layout switch |
| `CRT_done` | `tui.Terminal` restores the terminal on every exit path |

The code is in `claude_usage/tui.py` (terminal engine) and `claude_usage/views.py` (layouts, history, keys).

## Options

- `--once`: print usage once and exit. With `--raw`: print the full JSON response.
- `--method pace|routine|odds|all`: how [early-limit alerts](#early-limit-alerts) are estimated. The default is `pace`, or `CLAUDE_USAGE_METHOD`.
- `--interval N`: seconds between updates. The default is 300, or `CLAUDE_USAGE_INTERVAL`.
- `--layout htop|compact|line`: the starting layout. The default is `htop`, or `CLAUDE_USAGE_LAYOUT`.
- `--no-web`: don't run the web dashboard beside the console (or `CLAUDE_USAGE_WEB=0`).
- `--port N`: the dashboard's port. The default is 8765, or `CLAUDE_USAGE_PORT`.
- `--data-dir FOLDER`, `--machine NAME`: for the dashboard, see [machines.md](machines.md).
- `--no-mouse`: don't capture the mouse.
- `--show-email`: show the full email in the header instead of `a•••@example.com`.
- `NO_COLOR=1`: turn colours off.

## Without a terminal

When stdin or stdout is not a terminal, the tool prints one line per update, reads no keys and runs no dashboard. The sign-in code is read from stdin first:

```
2026-12-06 12:30:01 5-hour 24.0% used (resets 2026-12-06T15:00:00Z) | 7-day 91.0% used (resets …) | login again by Tue 05 Jan 2027 12:46 (in 29d 23h)
```

Tokens are in memory only. If the program stops, or the refresh token expires, the next run starts with a new sign-in.

## Account info and privacy

- **Where it comes from:** the profile is read from `GET /api/oauth/profile` with the same `user:profile` token as usage. No new permission is needed.
- **When it's read:** once right after the first usage update, then every 24 h, like Claude Code.
- **If the read fails:** only the header shows `Account: unavailable`, and it is retried after 15 min, 30 min, and so on up to 24 h. Usage keeps updating.
- **Where it's kept:** the name, email and organization are held in memory only.
- **Where it's shown:** only in the full-screen view. The dashboard shows the plan name only.
  - The no-terminal log line and `--once` include the plan name only (`plan Max 20x`), because those outputs often end up in log files on disk.
  - The email is masked unless `--show-email` (or `CLAUDE_USAGE_SHOW_EMAIL=1`) is set.
- **Error text:** profile errors never include the server's response body.

