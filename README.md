# claude_usage

See how much of your Claude subscription limit is left, live in the terminal and in a local web dashboard.

![Sample console with the 5-hour, 7-day and Fable limits](docs/images/console.svg)

## Why

- Claude plans limit use per 5 hours and per 7 days. Hitting a limit mid-task is annoying, so this shows the numbers live and warns you early.
- **Read-only:** it asks only for `user:profile`, so it can read usage but can't run prompts.
- **Private:** sign-in tokens stay in memory and are never written to disk.

> ⚠️ Unofficial. It uses Claude Code's public sign-in client and an undocumented usage endpoint. Use it only to read your own usage.

## Install

Needs Python 3.10 or newer, on macOS or Linux.

```bash
python3 -m venv ~/claude_usage && source ~/claude_usage/bin/activate
pip install https://github.com/baonq-me/claude_usage/releases/download/v1.0.0/claude_usage-1.0.0-py3-none-any.whl
```

- **Newer versions:** see the [releases](https://github.com/baonq-me/claude_usage/releases), or run `python -m claude_usage update`. [Automatic updates](docs/updates.md) are off until you turn them on in Setup (`F2`).
- **From the source:** `git clone https://github.com/baonq-me/claude_usage.git`, then `pip install -r requirements.txt` in a virtual environment. Update with `git pull`.

## Use

| Command | What it does |
|---|---|
| `python -m claude_usage` | Live console, plus the web dashboard on `http://127.0.0.1:8765` |
| `python -m claude_usage --once` | Print usage once and exit |
| `python -m claude_usage serve` | Only the dashboard, opened in your browser |
| `python -m claude_usage export` | Save this machine's token counts for another machine's dashboard |
| `python -m claude_usage update` | Look for a new version and ask before installing it |

Open the link it prints, sign in, and paste the code back. `export` needs no sign-in. Add `--no-web` for the console alone.

```console
$ python -m claude_usage --once
five_hour  used  71.0%  left  29.0%  resets 2026-12-28T17:26:00Z
seven_day  used  74.0%  left  26.0%  resets 2026-12-31T08:00:00Z
fable_7d   used  21.0%  left  79.0%  resets 2026-12-31T08:00:00Z
alert      7-day limit likely ~Wed 10:33, 1d4h early
plan       Max 20x
```

## Dashboard

Runs beside the console, for this computer only: live limits, weekly tokens by model and project, [all your machines](docs/machines.md), and CSV downloads.

![Sample dashboard with limits, weekly tokens, machines and projects](docs/images/dashboard.svg)

<sub>Samples use made-up data. The dashboard picture is simplified.</sub>

## Docs

- **Use:** [console and options](docs/console.md) · [dashboard](docs/dashboard.md) · [several machines](docs/machines.md) · [configuration](docs/configuration.md) · [updates](docs/updates.md)
- **Inside:** [sign-in and tokens](docs/oauth.md) · [Anthropic APIs used](docs/anthropic-apis.md) · [tests](tests/README.md) · [changelog](changelog/)
- **Develop:** `pip install -r requirements-dev.txt && pytest`
