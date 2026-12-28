"""The CLI as a subprocess against the fake server.

Checks: `python -m claude_usage --once` and `--once --raw` as a subprocess. `--once` shows
the `fable_7d` line, and `CLAUDE_MODEL_LIMITS` controls which model rows appear. A bad code
3 times or an empty stdin exits 1. No new files in the working folder or repo, and no
secrets in the output.
"""
import json
import os
import pathlib
import subprocess
import sys
import urllib.parse

import pytest

from ..support.fake_server import FakeServer, s256

REPO = pathlib.Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", ".venv", ".pytest_cache", "__pycache__"}


def _snapshot(root: pathlib.Path) -> set[str]:
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in dirnames + filenames:
            out.add(os.path.relpath(os.path.join(dirpath, name), root))
    return out


@pytest.fixture
def server():
    srv = FakeServer().start()
    yield srv
    srv.stop()


def _run(server, tmp_path, args, stdin, **extra_env):
    env = {k: v for k, v in os.environ.items()
           if (not k.startswith("CLAUDE_") or k == "CLAUDE_USAGE_SETTINGS") and k.lower() not in
           ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    env.update({
        "CLAUDE_TOKEN_URL": server.token_url,
        "CLAUDE_USAGE_URL": server.usage_url,
        "PYTHONPATH": str(REPO),
        "PYTHONDONTWRITEBYTECODE": "1",
        "NO_PROXY": "127.0.0.1,localhost",
        # Tripwire: any non-loopback HTTP(S) request goes to a dead local port and fails.
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
        **extra_env,
    })
    return subprocess.run([sys.executable, "-m", "claude_usage", *args], input=stdin, cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=20)


def _challenge(stdout: str) -> str:
    link = next(l for l in stdout.splitlines() if "/oauth/authorize?" in l).strip()
    assert link.startswith("https://claude.ai/oauth/authorize?E")
    return urllib.parse.urlsplit(link).query[1:44]


def test_once_end_to_end(server, tmp_path):
    before_repo = _snapshot(REPO)
    p = _run(server, tmp_path, ["--once"], "CODE#anything\n")
    assert p.returncode == 0, p.stderr
    assert "Signed in. Granted scope: user:profile" in p.stdout
    lines = p.stdout.splitlines()
    five = next(l for l in lines if l.startswith("five_hour"))
    seven = next(l for l in lines if l.startswith("seven_day"))
    assert "used  23.0%" in five and "left  77.0%" in five and "2099-01-01T05:00:00+00:00" in five
    assert "used  61.5%" in seven and "left  38.5%" in seven

    # PKCE checked after the fact: the verifier sent must hash to the printed challenge.
    exchange = next(r for r in server.requests if r["method"] == "POST")
    assert exchange["json"]["code"] == "CODE"
    assert s256(exchange["json"]["code_verifier"]) == _challenge(p.stdout)

    # Secrets never reach stdout/stderr, and nothing was written to disk.
    for secret in (server.access_token, server.refresh_token, exchange["json"]["code_verifier"]):
        assert secret not in p.stdout and secret not in p.stderr
    assert list(tmp_path.iterdir()) == []
    assert _snapshot(REPO) == before_repo


def test_once_raw_prints_json(server, tmp_path):
    p = _run(server, tmp_path, ["--once", "--raw"], "CODE#x\n")
    assert p.returncode == 0, p.stderr
    start = p.stdout.index("{")
    assert json.loads(p.stdout[start:]) == server.usage
    assert list(tmp_path.iterdir()) == []


def test_bad_code_three_times_exits_1(server, tmp_path):
    p = _run(server, tmp_path, ["--once"], "bad\nbad\nbad\n")
    assert p.returncode == 1
    assert p.stdout.count("Try again.") == 2
    assert "token exchange failed: HTTP 400" in p.stderr
    tokens = [r for r in server.requests if r["path"] == "/v1/oauth/token"]
    assert len(tokens) == 3
    assert not any(r["path"] == "/api/oauth/usage" for r in server.requests)
    assert list(tmp_path.iterdir()) == []


def test_eof_on_stdin(server, tmp_path):
    p = _run(server, tmp_path, ["--once"], "")
    assert p.returncode == 1
    assert "no sign-in code" in p.stderr
    assert server.requests == []


def test_once_shows_fable_weekly_limit(server, tmp_path):
    p = _run(server, tmp_path, ["--once"], "CODE#x\n")
    assert p.returncode == 0, p.stderr
    fable = next(l for l in p.stdout.splitlines() if l.startswith("fable_7d"))
    assert "used  40.5%" in fable and "left  59.5%" in fable and "2099-01-04T02:00:00Z" in fable
    assert "opus_7d" not in p.stdout  # hidden by the default CLAUDE_MODEL_LIMITS=Fable


def test_model_limits_setting_controls_rows(server, tmp_path):
    every = _run(server, tmp_path, ["--once"], "CODE#x\n", CLAUDE_MODEL_LIMITS="*")
    assert "fable_7d" in every.stdout and "opus_7d" in every.stdout
    none = _run(server, tmp_path, ["--once"], "CODE#x\n", CLAUDE_MODEL_LIMITS="")
    assert none.returncode == 0 and "fable_7d" not in none.stdout and "five_hour" in none.stdout
