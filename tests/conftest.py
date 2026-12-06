"""Shared fixtures. Tests never touch the network: HTTP is mocked or served on 127.0.0.1."""
import socket
from unittest import mock

import pytest

from claude_usage import config, store


@pytest.fixture(autouse=True)
def clean_store():
    store.clear()
    yield
    store.clear()


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Fail fast if anything tries to connect anywhere except loopback."""
    real_connect = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"test tried to reach the network: {address!r}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    # Loopback requests must not go through a proxy.
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    """Keep retry backoff tiny so failure tests stay fast (counts and order are still real)."""
    monkeypatch.setattr(config, "RETRY_BACKOFF_S", 0.001)
    monkeypatch.setattr(config, "RETRY_AFTER_MAX_S", 0.05)


@pytest.fixture
def default_config(monkeypatch):
    """Pin config to the built-in defaults, whatever the developer's environment says."""
    monkeypatch.setattr(config, "AUTH_URL", "https://claude.com/cai/oauth/authorize")
    monkeypatch.setattr(config, "REDIRECT_URI", "https://platform.claude.com/oauth/code/callback")
    monkeypatch.setattr(config, "TOKEN_URL", "https://token.invalid/v1/oauth/token")
    monkeypatch.setattr(config, "USAGE_URL", "https://usage.invalid/api/oauth/usage")
    monkeypatch.setattr(config, "CLAUDE_AI_ORIGIN", "https://claude.ai")
    monkeypatch.setattr(config, "FULL_SIGN_IN_LINK", False)
    monkeypatch.setattr(config, "SCOPES", "user:profile")
    return config


def fake_response(status=200, body=None, text=None):
    """A stand-in for requests.Response with what the package reads."""
    r = mock.Mock()
    r.status_code = status
    r.ok = 200 <= status < 400
    r.json.return_value = body if body is not None else {}
    r.text = text if text is not None else str(body)
    return r


def token_body(access="at-1", refresh="rt-1", expires_in=3600, scope="user:profile", **extra):
    body = {"access_token": access, "refresh_token": refresh, "expires_in": expires_in, "scope": scope}
    body.update(extra)
    return body
