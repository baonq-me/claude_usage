# Versions, updates and releases

## Installing

- **From a release:** download the `.whl` file from the [releases page](https://github.com/baonq-me/claude_usage/releases), then `pip install <file>` in a virtual environment, or `pipx install <file>`. Start it with `claude_usage`.
- **From a git clone:** as in the main README. Update it with `git pull`: the tool never changes a clone.
- `claude_usage --version` prints the version.

## Updates

Both options are **off** until you turn them on in Setup (`F2`, page Updates). While they are off, GitHub is contacted only by **Check now** and the `update` command.

| Option | What it does |
|---|---|
| Tell me about new versions | Looks once a day. The console then shows `New version: 1.1.0` |
| Install updates automatically | Also installs, at the next start in a terminal and before the sign-in, so you sign in only once |

- **By hand:** `claude_usage update` shows what is new and asks first. `--yes` skips the question.
- **Never while it runs:** a running console or dashboard keeps its version.
- **Not automatic** for `--once`, `export` and output without a terminal.
- **Without network** the program starts normally after a few seconds and tries again an hour later. If GitHub answers but the download hangs, it gives up after about 15 seconds.
- **pip's settings:** proxy and package index settings are used. If pip is set up to install into another folder, nothing is installed.

## What is checked before anything changes

- Only final versions newer than yours, from this repository's releases, over HTTPS.
- The file's SHA-256 must be the one GitHub lists, and its name and version must match.
- The file of your present version is fetched first, so it can be put back.
- The new version must start. If it doesn't, the old one is put back and that version isn't tried again by itself. After any other problem it tries again an hour or a day later.

**Not covered:** the checksum finds damaged or swapped files, but it comes from GitHub too. Someone who takes over the GitHub account could publish a bad version. That is why automatic updates are off by default. If a new version needs another Python package, pip gets it from PyPI as usual.

## What GitHub sees

- Two public addresses: `api.github.com/repos/baonq-me/claude_usage/releases/…` and the file's download address.
- Your IP address, as with any download, and the name `claude_usage`. An update also asks for the file of your present version, so GitHub can see which version you have. No account, token or usage.
- What was found is kept in `~/.claude_usage/update.json`.

## Making a release

1. Set `__version__` in `claude_usage/__init__.py`, finish the day's changelog and merge to `main`.
2. `git tag v1.2.3 && git push origin v1.2.3`

`.github/workflows/test-and-release.yml` then checks that the commit is on `main`, runs all tests on Python 3.10 to 3.14, builds the package, checks that tag, code and package have the same version, and publishes the release with the newest changelog as its notes. If anything fails, nothing is published.
