# claude_usage

A small command-line tool that shows how much of your Claude subscription limit is left, for both the 5-hour and the 7-day windows.

## Why

- Claude plans limit use per 5-hour and per 7-day window. Hitting a limit mid-task is annoying, and the numbers are buried in the app.
- This tool shows them live in a terminal and is meant to drive a small desk display.
- It asks for read-only access to your profile (`user:profile`) and never for model access, so its token can read usage but cannot run prompts.

> ⚠️ Unofficial. It reuses Claude Code's public sign-in client and an undocumented usage endpoint. Use it only to read your own usage.

## Install

```bash
git clone https://github.com/baonq-me/claude_usage.git && cd claude_usage
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Use

1. Sign in once:

   ```bash
   python -m claude_usage login
   ```

   Open the printed link, sign in, copy the code the page shows and paste it at the prompt. The live console opens afterwards.

2. Later, open the console any time:

   ```bash
   python -m claude_usage
   ```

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

   It updates every 5 minutes. Press `r` to update now and `q` to quit. The "login again by" line says when you must run `login` again.

Other commands:

| Command | What it does |
|---|---|
| `usage` / `usage --raw` | Print usage once, as a summary or as raw JSON |
| `login-url`, then `exchange 'CODE#STATE'` | Sign in in two steps, e.g. when the code is typed in later |
| `refresh` | Renew the access token now |
| `logout` | Delete the saved tokens |

## Docs

- [Console](docs/console.md): what the screen shows, keys, running without a terminal
- [Sign-in and tokens](docs/oauth.md): the sign-in flow, short link format, scope, token storage, when you must log in again
- [Configuration](docs/configuration.md): environment variables
- [Changelog](changelog/)
