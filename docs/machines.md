# Several machines

Claude Code's logs stay on the machine where it ran. This is how to see all your machines in one dashboard, with every reply counted once.

## How to

1. On each other machine: `python -m claude_usage export --machine laptop`. No sign-in is needed. It prints where the file is.
2. Bring the file to your main machine, then either:
   - put it in `~/.claude_usage`, or
   - open the dashboard (`http://127.0.0.1:8765` while `python -m claude_usage` runs) and use **Import** in the Machines card. Rows that aren't in `~/.claude_usage` yet are saved there, so they are still there after a restart, also when the logs they came from are gone.
3. Export again whenever you want newer numbers. Each machine has one file, `claude-usage_<name>.csv`. A new export extends it and never removes anything from it.

**Without copying files:** point every machine at the same synced folder, e.g. `--data-dir ~/Dropbox/claude-usage` or `CLAUDE_USAGE_DATA_DIR`. New files show up in a running dashboard within seconds.

| Option | For | What it does |
|---|---|---|
| `--data-dir FOLDER` (or `--out FOLDER`) | dashboard, `export` | Folder for the files of all machines (default `~/.claude_usage`) |
| `--machine NAME` | dashboard, `export` | This computer's name in exports. The default is `machine-` and a short code, because computer names often contain a person's name |
| `--weeks N` | `export` | Only the last N full weeks and the current one. The default is everything |

- Use the same `--machine` for the dashboard and `export` on one computer (or set `CLAUDE_USAGE_MACHINE`). Then its own old exports count as "this computer".
- An export also keeps your history: Claude Code deletes old logs, but the file keeps their replies.
- An export too large for one file is split into `.part2.csv` and so on. Copy them all.

## How double counting is avoided

- Every reply has a `reply_id`: a one-way code made from the message and request ids in the log. It is the same on every machine.
- Replies with the same id count once: the same file twice, overlapping exports, a synced or copied `~/.claude`, your own export coming back, or a file that already combines machines.
- If copies differ, the one with the most output tokens is used, because it is the finished reply.
- A reply found on two machines belongs to this computer, else to the first machine name from A to Z. The order of imports never matters.
- Sessions are counted by session id, across machines.

## Which files

| File | Can be imported |
|---|---|
| `claude-usage_….csv` from `export` | yes |
| `replies.csv` from the dashboard | yes, but it holds only the full weeks and the filters in effect |
| `weekly.csv`, `daily.csv` | no. They hold only totals, so nobody can tell which replies are already counted |
| `replies.csv` without a `reply_id` column | no. Export it again with this version |

- Up to 50 MB per file. Damaged rows are skipped and counted. A file that can't be read is named in the Machines card and tried again; the others still count.
- Files don't say which Claude account they came from. Import only machines that use the same account.

## What it doesn't change

- **Live limits** already cover your whole account.
- **Limit alerts** (`routine`, `odds`, `all`) use this computer's logs only. An imported file is always a little old, and mixing it with the live % would cause false alerts.

## What an export holds

Times, models, token counts, session ids, project folder names, reply ids and the machine name. Never message text, your name or your email. The files are readable by your user only.
