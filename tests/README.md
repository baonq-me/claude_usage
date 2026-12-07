# Tests

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # everything: 517 tests, about 22 s
pytest tests/unit           # one group
```

## Groups

| Folder | What | Speed |
|---|---|---|
| [unit/](unit/) | One module at a time, with HTTP mocked | under 1 s |
| [integration/](integration/) | The real package over real HTTP to a fake local server, in process and as a CLI subprocess | about 2 s |
| [network/](network/) | Bad networks: the real package through a fault-injection proxy (drops, hangs, outages, rate limits…) | about 13 s |
| [support/](support/) | Shared helpers: fake server, fault proxy, mock responses. No tests | n/a |

## Rules

- **Tests never touch the internet.** An autouse fixture in `conftest.py` fails any socket connect that isn't loopback and clears proxy variables. Bad networks are simulated on `127.0.0.1`.
- **Secrets never hit disk.** `store.clear()` runs before and after each test, and `unit/test_no_disk.py` makes every file write fail during a full sign-in.
- **Configuration:** in-process tests patch attributes on `claude_usage.config`. Subprocess tests use `CLAUDE_*` environment variables.
- **Speed:** retry backoff is set to about 1 ms in tests (`conftest.py`), so failure paths stay fast while attempt counts stay real.
