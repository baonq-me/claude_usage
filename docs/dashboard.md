# Web dashboard

`python -m claude_usage serve` signs you in, then opens `http://127.0.0.1:8765`. `Ctrl-C` in the terminal stops it.

| Option | What it does |
|---|---|
| `--port N` | Use another port (also `CLAUDE_USAGE_PORT`) |
| `--no-browser` | Only print the address |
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

## Where the numbers come from

| Part | Source |
|---|---|
| Live limits, plan | The usage and profile endpoints, as in the console |
| Weekly report, `routine` and `odds` estimates | Claude Code's logs on this computer (`~/.claude/projects`) |

- **The report covers Claude Code on this computer and on machines you [import](machines.md).** claude.ai use is not in the logs.
- **Past weeks show tokens, not % of the limit**, because past % isn't recorded anywhere.
- Each reply is counted once, even when the logs hold it several times.
- Claude Code deletes old logs after `cleanupPeriodDays` (30 by default). Raise it in Claude Code's settings to keep 8 or 12 weeks.
- The first read can take several seconds. Later ones read only what is new.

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
- There is no password: other user accounts or programs on the same computer can open the page while it runs.
- The page never shows your name, email or tokens. Project names are folder names, never full paths, and a home folder is shown as `home`.
- When an update fails, the page shows only the error and HTTP status, not the server's reply.
- From the logs it takes token counts, model, time, session id and folder name, never message text. Nothing is written to disk except the CSV files you download, export or import.
