"""In-memory secret store. Nothing is ever written to disk.

Tokens and the pending PKCE verifier live only as long as this process: when the
program exits, the sign-in is gone and the next run starts with a fresh login.
"""
import copy

TOKENS = "tokens"
PENDING = "pending"

_data: dict[str, dict] = {}


def save(key: str, data: dict) -> None:
    _data[key] = copy.deepcopy(data)


def load(key: str) -> dict | None:
    value = _data.get(key)
    return copy.deepcopy(value) if value is not None else None


def delete(key: str) -> None:
    _data.pop(key, None)


def clear() -> None:
    _data.clear()
