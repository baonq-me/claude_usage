# claude_usage

A small command-line tool that shows how much of your Claude subscription limit is left, for both the 5-hour and the 7-day windows.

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
3. The live console opens:

   ```
   Claude usage

     5-hour  ███████░░░░░░░░░░░░░░░░░░░░░░░  24.0% used   76.0% left
             resets Sun 06 Dec 22:00 (in 9h 29m)

     7-day   ███████████████████████████░░░  91.0% used    9.0% left
             resets Thu 10 Dec 15:00 (in 4d 2h)

     login again by Tue 05 Jan 2027 12:46 (in 29d 23h)
     updated 12:30:05 · next update in 4m 58s
     [r] update now   [q] quit
   ```

   - It updates every 5 minutes. Press `r` to update now and `q` to quit.
   - "login again by" shows when the sign-in expires. After that, restart the program.
   - On a bad network it keeps the last numbers on screen and retries by itself, and keys keep working.

| Option | What it does |
|---|---|
| `--once` | Print usage once and exit |
| `--once --raw` | Print the full JSON response |
| `--interval N` | Seconds between console updates (default 300) |

Without a terminal, it reads the code from stdin and prints one line per update.

## Develop

```bash
pip install -r requirements-dev.txt
pytest   # 215 tests, about 12 s, no internet (bad networks are simulated locally)
```

## Docs

- [Console](docs/console.md): what the screen shows, keys, output without a terminal
- [Sign-in and tokens](docs/oauth.md): the sign-in flow, why the client ID is fixed, scope, short link format, in-memory tokens, when you must log in again
- [Configuration](docs/configuration.md): environment variables
- [Tests](tests/README.md): what is covered and how
- [Changelog](changelog/): one file per day
