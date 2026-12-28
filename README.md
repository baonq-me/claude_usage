# claude_usage

A small command-line tool that shows how much of your Claude subscription limit is left: the 5-hour and 7-day windows, plus the Fable weekly limit, each with its reset time.

## Why

- Claude plans limit use per 5-hour and per 7-day window. Hitting a limit mid-task is annoying, and the numbers are buried in the app.
- This tool shows them live in a terminal. It demonstrates how usage can be read, as groundwork for a small desk display.
- It is read-only and leaves nothing behind:
  - It asks only for `user:profile`, never `user:inference`, so its token can read usage but cannot run prompts.
  - Tokens stay in memory and are never written to disk. Every run starts with a new sign-in.

> ⚠️ Unofficial. It reuses Claude Code's public sign-in client and an undocumented usage endpoint. Use it only to read your own usage.

## Install

```bash
git clone https://github.com/baonq-me/claude_usage.git && cd claude_usage
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Use

```bash
python -m claude_usage
```

1. Open the short sign-in link it prints (`https://claude.ai/oauth/authorize?E…`) and sign in.
2. Paste the code the page shows at the `Code:` prompt. A wrong code can be retried twice.
3. The live console opens, laid out like htop:

   ```
    5-hour [|||||||||||                   24.0% 6h59m] Account: Alex Tran a•••@example.com
    7-day  [|||||||||||||||||||||||||||||| 91.0% 2d16h] Plan: Max 20x · Example Co
    Fable  [||||||||||||||||              40.0% 4d10h] Extra usage: $12.40 of $50.00 (25%)
                                                       Sign-in: 28d23h left · token refresh 51m
                                                       Updates: 27 ok · 1 failed · next 4m56s
                                                       Uptime: 2h13m
    TIME     5-HOUR  7-DAY  FABLE  EVENT
    22:16:39   24.0   91.0   40.0  ok
    22:06:39      -      -      -  refused · retry 15s
   F1Help  F2LayoutF5UpdateF9Clear F10Quit
   ```

   - Like htop's header: usage bars on the left, and on the right who is signed in, the plan, extra-usage spend, sign-in time left, update counts and uptime. Below 96 columns the right side moves under the bars.
   - The email is masked unless you pass `--show-email`. Your name and email appear only on this screen, never in `--once` or log output.
   - Meters show each window's use and the countdown to its reset. The Fable row appears only when your plan reports a Fable weekly limit.
   - The history below them scrolls with the **mouse wheel**. The function keys can be pressed or clicked.
   - A red **Alert** row appears only when a limit is likely to be reached well before it resets, e.g. `Alert: 5-hour ~23:20 + 7-day ~Wed 10:30`. See [how it is estimated](docs/console.md#early-limit-alerts).
   - `F2` (or `l`) cycles the layout: htop → compact (4 lines) → line (1 line).
   - It updates every 5 minutes. On a bad network it keeps the last numbers and retries by itself.

| Option | What it does |
|---|---|
| `--once` | Print usage once and exit |
| `--once --raw` | Print the full JSON response |
| `--interval N` | Seconds between console updates (default 300) |
| `--layout htop\|compact\|line` | Starting layout (default `htop`) |
| `--method pace\|routine\|odds\|all` | How early-limit alerts are estimated (default `pace`). The others also read token counts from Claude Code's local logs |
| `--no-mouse` | Don't capture the mouse (normal text selection) |
| `--show-email` | Show the full account email in the header (masked by default) |

### Web dashboard

```bash
python -m claude_usage serve
```

- Signs in the same way, then opens `http://127.0.0.1:8765`. Only this computer can reach it.
- Shows the live limits, the early-limit alert, what each estimation method says, and the last 8 full weeks by model and project, with CSV downloads.
- The weekly report comes from the token counts in Claude Code's local logs, never message text. More in [the dashboard docs](docs/dashboard.md).

### Several machines

- On each other machine, `python -m claude_usage export --machine laptop` writes its token counts to `~/.claude_usage`. No sign-in needed.
- Copy the file into `~/.claude_usage` on your main machine, use **Import** in the dashboard, or let all machines share one synced folder with `--data-dir`.
- Every reply counts once, however often it is imported. More in [the docs](docs/machines.md).

Without a terminal, it reads the code from stdin and prints one line per update.

## Develop

```bash
pip install -r requirements-dev.txt
pytest   # unit/, integration/ and network/, no internet; counts in tests/README.md
```

## Docs

- [Anthropic APIs used](docs/anthropic-apis.md): every endpoint this tool calls, and what is known about it
- [Console](docs/console.md): the three layouts, keys and mouse, how it follows htop, output without a terminal
- [Web dashboard](docs/dashboard.md): what it shows, where the numbers come from, CSV files, security
- [Several machines](docs/machines.md): export, import and how double counting is avoided
- [Sign-in and tokens](docs/oauth.md): the sign-in flow, why the client ID is fixed, scope, short link format, in-memory tokens, when you must log in again
- [Configuration](docs/configuration.md): environment variables
- [Tests](tests/README.md): what is covered and how
- [Changelog](changelog/): one file per day
