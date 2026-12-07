"""Fake OAuth token + usage + profile server on 127.0.0.1 (port 0) for integration tests."""
import base64
import hashlib
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class FakeServer:
    """POST /v1/oauth/token, GET /api/oauth/usage and GET /api/oauth/profile, with a request log.

    challenge: if set, authorization_code requests must carry a matching code_verifier.
    Otherwise the verifier is only recorded (check it afterwards with s256()).
    bad_codes: codes that are rejected with HTTP 400.
    fail_first_usage: answer the first usage call with 401 to exercise refresh.
    usage_faults: queued (status, headers) answers for the next usage calls, e.g.
    [(503, {}), (429, {"Retry-After": "1"})], to simulate an overloaded server.
    profile_faults: the same, for the next profile calls (e.g. [(401, {})] to force a refresh).
    """

    def __init__(self):
        self.requests: list[dict] = []
        self.challenge: str | None = None
        self.bad_codes: set[str] = {"bad"}
        self.fail_first_usage = False
        self.usage_faults: list[tuple[int, dict]] = []
        self.profile_faults: list[tuple[int, dict]] = []
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.usage = {
            "five_hour": {"utilization": 23.0, "resets_at": "2099-01-01T05:00:00+00:00"},
            "seven_day": {"utilization": 61.5, "resets_at": "2099-01-07T00:00:00+00:00"},
            # Per-model weekly windows, shaped like the real endpoint's limits[] (Fable, plus one
            # model that the default CLAUDE_MODEL_LIMITS hides). resets_at in Unix seconds.
            "limits": [
                {"kind": "weekly_scoped", "group": "weekly", "percent": 40, "percent_precise": 40.5,
                 "resets_at": 4071175200, "severity": "ok", "is_active": True,
                 "scope": {"model": {"display_name": "Fable"}}},
                {"kind": "weekly_scoped", "group": "weekly", "percent": 7, "resets_at": None,
                 "severity": "ok", "is_active": True, "scope": {"model": {"display_name": "Opus"}}},
            ],
            # Pay-as-you-go credits, amounts in minor units (cents): $12.40 of $50.00.
            "extra_usage": {"is_enabled": True, "monthly_limit": 5000, "used_credits": 1240,
                            "utilization": 24.8, "currency": "USD"},
        }
        self.profile = {
            "account": {"uuid": "acc-1", "email": "alex@example.com", "display_name": "Alex Tran",
                        "full_name": "Alex Tran"},
            "organization": {"uuid": "org-1", "name": "Example Co", "organization_type": "claude_max",
                             "plan_display_name": "Max 20x", "rate_limit_tier": "default_claude_max_20x"},
        }
        self._usage_calls = 0
        self._lock = threading.Lock()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05},
                                        daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    @property
    def token_url(self) -> str:
        return self.base + "/v1/oauth/token"

    @property
    def usage_url(self) -> str:
        return self.base + "/api/oauth/usage"

    @property
    def profile_url(self) -> str:
        return self.base + "/api/oauth/profile"

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def _issue(self, rt_expires_in: int) -> dict:
        self.access_token = "at-" + secrets.token_hex(8)
        self.refresh_token = "rt-" + secrets.token_hex(8)
        return {"access_token": self.access_token, "refresh_token": self.refresh_token,
                "expires_in": 3600, "scope": "user:profile", "token_type": "Bearer",
                "refresh_token_expires_in": rt_expires_in}

    def _token(self, body: dict) -> tuple[int, dict]:
        grant = body.get("grant_type")
        if grant == "authorization_code":
            if body.get("code") in self.bad_codes or not body.get("code_verifier"):
                return 400, {"error": "invalid_grant"}
            if self.challenge and s256(body["code_verifier"]) != self.challenge:
                return 400, {"error": "invalid_grant", "error_description": "PKCE mismatch"}
            return 200, self._issue(30 * 86400)
        if grant == "refresh_token":
            if body.get("refresh_token") != self.refresh_token:
                return 400, {"error": "invalid_grant"}
            return 200, self._issue(7 * 86400)
        return 400, {"error": "unsupported_grant_type"}

    def _usage(self, auth: str | None) -> tuple[int, dict] | tuple[int, dict, dict]:
        self._usage_calls += 1
        if self.usage_faults:
            status, headers = self.usage_faults.pop(0)
            return status, {"error": "simulated"}, headers
        if self.fail_first_usage and self._usage_calls == 1:
            return 401, {"error": "token expired"}
        if auth != f"Bearer {self.access_token}" or self.access_token is None:
            return 401, {"error": "unauthorized"}
        return 200, self.usage

    def _profile(self, auth: str | None) -> tuple[int, dict] | tuple[int, dict, dict]:
        if self.profile_faults:
            status, headers = self.profile_faults.pop(0)
            return status, {"error": "simulated"}, headers
        if auth != f"Bearer {self.access_token}" or self.access_token is None:
            return 401, {"error": "unauthorized"}
        return 200, self.profile

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, status, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = {"_unparsed": raw.decode(errors="replace")}
                with server._lock:
                    server.requests.append({"method": "POST", "path": self.path,
                                            "headers": dict(self.headers), "json": body})
                    if self.path == "/v1/oauth/token":
                        self._reply(*server._token(body))
                    else:
                        self._reply(404, {"error": "not found"})

            def do_GET(self):
                with server._lock:
                    server.requests.append({"method": "GET", "path": self.path,
                                            "headers": dict(self.headers)})
                    if self.path == "/api/oauth/usage":
                        self._reply(*server._usage(self.headers.get("Authorization")))
                    elif self.path == "/api/oauth/profile":
                        self._reply(*server._profile(self.headers.get("Authorization")))
                    else:
                        self._reply(404, {"error": "not found"})

        return Handler
