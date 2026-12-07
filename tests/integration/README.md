# Integration tests

The real package talks real HTTP to `support/fake_server.py` on `127.0.0.1`. Run with `pytest tests/integration`.

| File | Covers |
|---|---|
| `test_inprocess.py` | Sign-in with PKCE enforced by the server, usage fetch, 401 then refresh with token rotation, `relogin_at`, never asking for `user:inference` |
| `test_cli.py` | `python -m claude_usage --once` and `--once --raw` as a subprocess. `--once` shows the `fable_7d` line, and `CLAUDE_MODEL_LIMITS` controls which model rows appear. A bad code 3 times or an empty stdin exits 1. No new files in the working folder or repo, and no secrets in the output |
| `test_tui_pty.py` | The real full-screen console in a pseudo-terminal, with a fake fetch and a pre-filled history: SGR mouse wheel and keys scroll the history, a click on `F10Quit` quits, `F2`/`l`/a click on `F2Layout` cycles htop → compact → line, resize redraws, help opens and closes, `--no-mouse`, and the terminal is restored after `q` and SIGTERM |
