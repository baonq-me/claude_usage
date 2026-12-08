"""No file is written during a full sign-in, fetch and refresh.

Checks: Full sign-in, fetch and refresh with every file write made to fail.
"""
import builtins
import io
import os
import pathlib
import time
from unittest import mock

import pytest

from claude_usage import __main__ as cli
from claude_usage import oauth, store, usage, net

from ..support.mocks import fake_response, token_body

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


@pytest.fixture
def no_disk_writes(monkeypatch, tmp_path):  # tmp_path first: pytest creates it before the guard
    writes = []
    real_open, real_os_open = builtins.open, os.open

    def guarded_open(file, mode="r", *a, **kw):
        if any(c in mode for c in "wax+"):
            writes.append(("open", file, mode))
            raise AssertionError(f"write to disk: open({file!r}, {mode!r})")
        return real_open(file, mode, *a, **kw)

    def guarded_os_open(path, flags, *a, **kw):
        if flags & _WRITE_FLAGS:
            writes.append(("os.open", path, flags))
            raise AssertionError(f"write to disk: os.open({path!r}, {flags})")
        return real_os_open(path, flags, *a, **kw)

    def deny(name):
        def _deny(self, *a, **kw):
            writes.append((name, str(self)))
            raise AssertionError(f"write to disk: Path.{name}({self})")
        return _deny

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    for name in ("write_text", "write_bytes", "mkdir", "touch"):
        monkeypatch.setattr(pathlib.Path, name, deny(name))
    monkeypatch.setattr(os, "makedirs", lambda *a, **kw: writes.append(("makedirs", a)))
    monkeypatch.setattr(os, "mkdir", lambda *a, **kw: writes.append(("mkdir", a)))
    return writes


def test_full_flow_never_writes(default_config, monkeypatch, tmp_path, no_disk_writes):
    monkeypatch.chdir(tmp_path)
    post = mock.Mock(side_effect=[
        fake_response(200, token_body(access="at-1", refresh="rt-1", refresh_token_expires_in=86400)),
        fake_response(200, token_body(access="at-2", refresh="rt-2")),
        fake_response(200, token_body(access="at-3", refresh="rt-3")),
    ])
    get = mock.Mock(side_effect=[
        fake_response(200, {"five_hour": {"utilization": 1}}),
        fake_response(401, text="expired"),
        fake_response(200, {"five_hour": {"utilization": 2}}),
    ])
    monkeypatch.setattr(net.requests, "post", post)
    monkeypatch.setattr(net.requests, "get", get)

    outs = []
    cli.login(read=lambda _="": "code#state", out=outs.append)
    assert usage.fetch_raw()["five_hour"]["utilization"] == 1
    assert usage.fetch_raw()["five_hour"]["utilization"] == 2  # 401 -> refresh -> retry
    tokens = store.load(store.TOKENS)
    store.save(store.TOKENS, dict(tokens, expires_at=time.time()))  # force a margin refresh
    assert oauth.get_valid_tokens()["refresh_token"] == "rt-3"

    assert no_disk_writes == []
    assert list(tmp_path.iterdir()) == []
    assert not (tmp_path / ".tokens").exists()
    # No secret leaked into the printed output either.
    joined = "\n".join(outs)
    for secret in ("at-1", "rt-1"):
        assert secret not in joined


def test_store_has_no_file_api():
    # The store module must not reference any path / file handling.
    src = pathlib.Path(store.__file__).read_text()
    for needle in ("open(", "Path(", "os.path", "json.dump", "chmod"):
        assert needle not in src
