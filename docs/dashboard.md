# Web dashboard

The dashboard is on `http://127.0.0.1:8765`, for this computer only. There are two ways to run it:

| Command | What runs | Browser | Stop it |
|---|---|---|---|
| `python -m claude_usage` | The [console](console.md) and the dashboard | Open the address yourself | Quit the console |
| `python -m claude_usage serve` | Only the dashboard | Opened for you | `Ctrl-C` |

- Beside the console, both share one sign-in and one usage request per update, so the numbers and alerts are the same.
- If the port is taken, the next free one is used (8766, 8767, …). The console header, or `serve`, shows the real address.
- Without a terminal, only `serve` runs the dashboard.

| Option | What it does |
|---|---|
| `--port N` | The port to try first (also `CLAUDE_USAGE_PORT`) |
| `--no-web` | Run the console without the dashboard (also `CLAUDE_USAGE_WEB=0`) |
| `--no-browser` | With `serve`: only print the address |
| `--interval N` | Seconds between usage updates (default 300) |
| `--data-dir FOLDER`, `--machine NAME` | See [machines.md](machines.md) |
| `--method …` | The method that drives the alert, see [console.md](console.md#early-limit-alerts) |

## What it shows

- **Alert banner**, only when a limit is likely to be reached well before it resets.
- **Live limits:** 5-hour, 7-day and Fable, each with its reset time. A limit your plan doesn't have is left out.
- **Estimates:** what each of the three methods says now. The active one is marked.
- **Weekly report:** the last 4, 8 or 12 full weeks (Monday to Sunday, local time), with model and project filters. The unfinished week is left out.
- **Machines:** each machine's share and how fresh its numbers are, a Machine filter, and the import form. See [machines.md](machines.md).
- The page reloads itself every minute (every 3 seconds while it waits for the first numbers) and works with JavaScript off.
- Reloading the page never asks the usage service. It shows the latest update.

## Where the numbers come from

| Part | Source |
|---|---|
| Live limits, plan | The usage and profile endpoints, as in the console |
| Weekly report, `routine` and `odds` estimates | Claude Code's logs on this computer (`~/.claude/projects`) |

- **The report covers Claude Code on this computer and on machines you [import](machines.md).** claude.ai use is not in the logs.
- **Past weeks show tokens, not % of the limit**, because past % isn't recorded anywhere.
- Each reply is counted once, even when the logs hold it several times.
- Claude Code deletes old logs after `cleanupPeriodDays` (30 by default). Raise it in Claude Code's settings to keep 8 or 12 weeks.
- Beside the console, the logs and the data folder are read only once you open the page. The log methods (`routine`, `odds`, `all`) read the logs from the start.
- The first read can take several seconds, and the page fills in when it is done. Later ones read only what is new.

## CSV files

The buttons above the weekly table use the filters in effect.

| File | One row per |
|---|---|
| `weekly.csv` | week |
| `daily.csv` | day |
| `replies.csv` | reply: time, model, project folder, session id, tokens, reply id, machine |

## Privacy and security

- The server listens on `127.0.0.1` only, so other computers can't reach it.
- It refuses requests whose `Host` isn't `127.0.0.1` or `localhost`, forbids framing and sends no CORS headers, so other websites can't read it.
- Importing is the only request that changes something. It needs a code from the page and must come from the page itself, so other websites can't trigger it.
- There is no password: other user accounts or programs on the same computer can open the page while it runs. Use `--no-web` if you don't want that.
- The page never shows your name, email or tokens. Project names are folder names, never full paths, and a home folder is shown as `home`.
- When an update fails, the page shows only the error and HTTP status, not the server's reply.
- From the logs it takes token counts, model, time, session id and folder name, never message text. Nothing is written to disk except the CSV files you download, export or import.
