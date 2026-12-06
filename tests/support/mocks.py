"""Stand-ins for requests.Response and token-endpoint bodies, for mocked HTTP tests."""
from unittest import mock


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
