"""The dashboard server over real local HTTP, with made-up usage and logs.

Checks: The page and the three CSV files with filters, HEAD, unknown paths and methods, 503
while the logs are read. Only this computer: bound to 127.0.0.1, foreign, missing or repeated
`Host` headers refused, security headers, a fresh nonce per page. No name, email, token, full
path or message text in any reply. Failed updates keep the last numbers. A plan without a
5-hour limit. `serve` as a subprocess: sign-in, address, page, Ctrl-C, busy port.
"""
import csv
import datetime as dt
import http.client
import io
import json
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest

import claude_usage.__main__ as cli
from claude_usage import alerts, console, history_logs, web
from ..support.fake_server import FakeServer

REPO = pathlib.Path(__file__).resolve().parents[2]
SECRET_TEXT = "please never show this message"


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_logs(root: pathlib.Path) -> None:
    """Two replies a day for 10 weeks in two projects, with text that must never leave the file."""
    now = time.time()
    for name, model in (("web-shop", "claude-opus-5-5"), ("<b>infra</b>", "claude-fable-5-2")):
        folder = root / "projects" / name.strip("<>b/")
        folder.mkdir(parents=True)
        with open(folder / "log.jsonl", "w") as f:
            for day in range(70):
                f.write(json.dumps({
                    "type": "assistant", "timestamp": iso(now - day * 86400), "sessionId": f"s-{name[:3]}-{day}",
                    "cwd": f"/home/alex-private/{name}" if "/" not in name else "/home/alex-private/a&b", "requestId": f"r{day}",
                    "message": {"id": f"m-{model}-{day}", "model": model, "content": [{"type": "text", "text": SECRET_TEXT}],
                                "usage": {"input_tokens": 10, "output_tokens": 1000, "cache_read_input_tokens": 5}},
                }) + "\n")


def usage_data(**windows):
    now = time.time()
    data = {"five_hour": {"used": 24.0, "left": 76.0, "resets_at": iso(now + 9000), "label": "5-hour"},
            "seven_day": {"used": 74.0, "left": 26.0, "resets_at": iso(now + 2.7 * 86400), "label": "7-day"}, **windows}
    return {k: v for k, v in data.items() if v}


@pytest.fixture
def board(tmp_path):
    write_logs(tmp_path)
    poller = console.Poller(300, fetch=lambda: (usage_data(), None, None, None))
    prof = console.ProfilePoller(fetch=lambda: ({"name": "Alex Tran", "email": "alex@example.com", "plan": "Max", "org": "Example Co"}, None))
    feed = alerts.LogFeed(history_logs.LogReader(tmp_path / "projects"), days=web.LOG_DAYS)
    return web.Dashboard(300, "pace", feed=feed, poller=poller, prof=prof)


@pytest.fixture
def server(board):
    board.feed.refresh()
    board.tick()
    srv = web.Server(0, board)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def ask(srv, path="/", method="GET", host=None):
    port = srv.server_address[1]
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest(method, path, skip_host=True)
    for h in ([f"127.0.0.1:{port}"] if host is None else host):
        c.putheader("Host", h)
    c.endheaders()
    r = c.getresponse()
    body = r.read().decode()
    c.close()
    return r, body


def rows(text):
    return list(csv.DictReader(io.StringIO(text)))


# --- page ------------------------------------------------------------------------------------------

def test_page_shows_limits_estimates_and_report(server):
    r, body = ask(server)
    assert r.status == 200 and r.getheader("Content-Type") == "text/html; charset=utf-8"
    for text in ("5-hour", "7-day", ">Max<", "Recent pace", "Weekly routine", "Odds from past windows",
                 "web-shop", "a&amp;b", "Opus", "Fable", "8 weeks"):
        assert text in body, text


def test_no_personal_data_or_message_text_anywhere(server):
    for path in ("/", "/weekly.csv", "/daily.csv", "/replies.csv"):
        _, body = ask(server, path)
        for private in ("Alex", "alex", "example.com", "Example Co", SECRET_TEXT, "/home/"):
            assert private not in body, (path, private)


def test_nonce_is_fresh_and_matches_the_policy(server):
    seen = set()
    for _ in range(2):
        r, body = ask(server)
        nonces = set(re.findall(r'nonce="([^"]+)"', body))
        assert len(nonces) == 1 and "{{NONCE}}" not in body
        assert f"script-src 'nonce-{nonces.copy().pop()}'" in r.getheader("Content-Security-Policy")
        seen |= nonces
    assert len(seen) == 2


def test_security_headers(server):
    for path in ("/", "/weekly.csv", "/nope"):
        r, _ = ask(server, path)
        assert "default-src 'none'" in r.getheader("Content-Security-Policy")
        assert "frame-ancestors 'none'" in r.getheader("Content-Security-Policy")
        assert (r.getheader("Cache-Control"), r.getheader("X-Frame-Options")) == ("no-store", "DENY")
        assert r.getheader("X-Content-Type-Options") == "nosniff"
        assert r.getheader("Access-Control-Allow-Origin") is None


# --- only this computer ----------------------------------------------------------------------------

def test_bound_to_loopback_only(server):
    assert server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("host", [[], ["evil.example"], ["127.0.0.1"], ["127.0.0.1:1"], ["evil.example:{port}"],
                                  ["127.0.0.1:{port}", "evil.example"], ["127.0.0.1:{port}.evil.example"]])
@pytest.mark.parametrize("path", ["/", "/replies.csv"])
def test_foreign_host_is_refused(server, host, path):
    r, body = ask(server, path, host=[h.format(port=server.server_address[1]) for h in host])
    assert r.status == 403 and "web-shop" not in body


def test_localhost_is_accepted(server):
    assert ask(server, host=[f"localhost:{server.server_address[1]}"])[0].status == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS"])
def test_only_get_and_head(server, method):
    assert ask(server, method=method)[0].status == 501


def test_head_has_no_body(server):
    r, body = ask(server, method="HEAD")
    assert r.status == 200 and int(r.getheader("Content-Length")) > 1000 and body == ""


@pytest.mark.parametrize("path", ["/nope", "/weekly.csv/", "/../CLAUDE.md", "//evil.example/", "/%2e%2e/x"])
def test_unknown_paths(server, path):
    assert ask(server, path)[0].status == 404


# --- filters and CSV -------------------------------------------------------------------------------

def test_csv_files(server):
    r, weekly = ask(server, "/weekly.csv")
    assert r.getheader("Content-Disposition") == 'attachment; filename="weekly.csv"'
    assert len(rows(weekly)) == 8 and all(w["output_tokens"] == "14000" for w in rows(weekly))
    assert len(rows(ask(server, "/daily.csv?weeks=4")[1])) == 28
    assert len(rows(ask(server, "/replies.csv?weeks=4")[1])) == 56


def test_filters_reach_page_and_csv(server):
    q = urllib.parse.urlencode({"weeks": 4, "model": "Fable", "project": "a&b"})
    got = rows(ask(server, f"/replies.csv?{q}")[1])
    assert len(got) == 28 and {(g["model"], g["project"]) for g in got} == {("claude-fable-5-2", "a&b")}
    assert "✓ 4 weeks" in ask(server, f"/?{q}")[1]


@pytest.mark.parametrize("query, expected", [
    ("", (8, None, None)), ("weeks=12&model=Opus&project=x", (12, "Opus", "x")), ("weeks=9999999", (8, None, None)),
    ("weeks=-4", (8, None, None)), ("weeks=abc", (8, None, None)), ("model=&project=", (8, None, None)),
    ("project=" + "x" * 5000, (8, None, "x" * web.FILTER_MAX)), ("project=a%26b", (8, None, "a&b")),
])
def test_filter_values(query, expected):
    assert web.filters(query) == expected


def test_too_many_parameters_is_a_bad_request(server):
    assert ask(server, "/?" + "&".join(f"a{i}=1" for i in range(50)))[0].status == 400


def test_hostile_filter_is_escaped(server):
    _, body = ask(server, "/?project=" + urllib.parse.quote('"><script>alert(1)</script>{{NONCE}}'))
    assert "<script>alert" not in body and "&lt;script&gt;alert" in body


# --- background work -------------------------------------------------------------------------------

def test_while_logs_are_being_read(board):
    board.tick()  # usage only; the feed thread may still be running
    board.feed._data = (None, {})
    assert board.page(8, None, None).report is None and board.csv("/weekly.csv", 8, None, None) is None


def test_failed_update_keeps_the_last_numbers(board):
    board.tick()
    board.poller.fetch = lambda: (None, "network down")
    board.poller.next_at = 0
    board.tick()
    page = board.page(8, None, None)
    assert page.error == "network down" and page.summary["seven_day"]["used"] == 74.0


def test_a_crashing_fetch_does_not_stop_the_dashboard(board):
    def boom():
        raise RuntimeError("bug")
    board.poller.fetch = boom
    board.tick()
    assert "RuntimeError" in board.page(8, None, None).error


def test_server_reply_text_stays_off_the_page(board):
    board.poller.fetch = lambda: (None, 'usage request failed: HTTP 403 {"account": "alex@example.com"}')
    board.tick()
    assert board.page(8, None, None).error == "usage request failed: HTTP 403"


def test_a_bug_is_shown_and_does_not_stop_later_updates(board, monkeypatch):
    monkeypatch.setattr(board.caster, "update", lambda *a: 1 / 0)
    board.tick()
    assert "ZeroDivisionError" in board.page(8, None, None).error
    monkeypatch.undo()
    board.poller.next_at = 0
    board.tick()
    assert board.page(8, None, None).error is None


def test_a_page_that_cannot_be_made_says_so(server, monkeypatch):
    monkeypatch.setattr(web.web_page, "render", lambda *a, **kw: 1 / 0)
    r, body = ask(server)
    assert r.status == 500 and "ZeroDivisionError" in body


def test_page_reloads_quickly_only_while_waiting(server, board):
    assert "},60000);" in ask(server)[1]
    board.feed._data = (None, {})
    assert "},3000);" in ask(server)[1]


def test_old_estimates_go_away_during_an_outage(board, monkeypatch):
    board.feed.refresh()
    board.tick()
    likely = web.shapes.Estimate("pace", True, time.time() + 600)
    board.caster.table = {"pace": {"five_hour": likely, "seven_day": likely}}
    assert board._estimates(time.time())["pace"]["seven_day"].likely
    later = board._estimates(time.time() + 3600)["pace"]
    assert not later["seven_day"].likely and later["seven_day"].reason == "waiting for an update"
    assert "five_hour" not in board._estimates(time.time() + 4 * 3600)["pace"]


def test_estimates_appear_once_the_logs_arrive(board):
    board.feed.start = lambda: None
    board.tick()
    assert board.page(8, None, None).estimates["odds"]["seven_day"].reason == "needs Claude Code's local logs"
    board.feed.refresh()
    board.tick()
    assert board.page(8, None, None).estimates["odds"]["seven_day"].odds is not None


def test_alert_reaches_the_banner_after_two_updates(board):
    now = time.time()
    board.clock = lambda: now
    board.tick()
    assert board.page(8, None, None).alerts == []
    board.poller.next_at, now = 0, now + 300
    board.tick()
    assert [k for k, _ in board.page(8, None, None).alerts] == ["seven_day"]


def test_plan_without_five_hour_limit(board, server):
    board.poller.fetch = lambda: (usage_data(five_hour=None), None, None, None)
    board.poller.next_at = 0
    board.tick()
    assert "5-hour" not in ask(server)[1]


def test_no_logs_still_shows_live_limits(tmp_path):
    board = web.Dashboard(300, feed=alerts.LogFeed(history_logs.LogReader(tmp_path / "none")),
                          poller=console.Poller(300, fetch=lambda: (usage_data(), None, None, None)),
                          prof=console.ProfilePoller(fetch=lambda: (None, "no")))
    board.feed.refresh()
    board.tick()
    html = web.web_page.render(board.page(8, None, None))
    assert "no Claude Code logs found" in html and "74" in html


# --- the command -----------------------------------------------------------------------------------

def serve_env(fake, tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_") and not k.lower().endswith("_proxy")}
    return {**env, "CLAUDE_TOKEN_URL": fake.token_url, "CLAUDE_USAGE_URL": fake.usage_url,
            "CLAUDE_PROFILE_URL": fake.profile_url, "CLAUDE_CONFIG_DIR": str(tmp_path),
            "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
            "NO_PROXY": "127.0.0.1,localhost", "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}


def test_serve_command_signs_in_serves_and_stops(tmp_path):
    write_logs(tmp_path)
    fake = FakeServer().start()
    p = subprocess.Popen([sys.executable, "-m", "claude_usage", "serve", "--port", "0", "--no-browser"], cwd=tmp_path,
                         env=serve_env(fake, tmp_path), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True,
                         # a test run started in the background would hand down an ignored Ctrl-C
                         preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
    try:
        out = ""
        while "/oauth/authorize?" not in out:
            out += p.stdout.readline()
        p.stdin.write("CODE#x\n")
        p.stdin.flush()
        while "Dashboard: http://127.0.0.1:" not in out:
            line = p.stdout.readline()
            assert line, out
            out += line
        port = int(re.search(r"127\.0\.0\.1:(\d+)", out).group(1))
        body = ""
        for _ in range(100):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/")
            body = c.getresponse().read().decode()
            if "web-shop" in body and "7-day" in body:
                break
            time.sleep(0.1)
        assert "web-shop" in body and "7-day" in body
        p.send_signal(signal.SIGINT)
        rest = p.communicate(timeout=5)[0]
        assert p.returncode == 0 and "Traceback" not in out + rest and "web-shop" not in out + rest
    finally:
        p.kill()
        fake.stop()


def test_browser_opens_without_holding_up_the_server(monkeypatch):
    """A text browser returns only when it is closed, and it needs the page to load first."""
    pages = []

    def text_browser(url):
        c = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=5)
        c.request("GET", "/")
        pages.append(c.getresponse().status)
        servers[0].shutdown()
    servers, real = [], web.Server
    monkeypatch.setattr(cli.web, "Server", lambda *a: servers.append(real(*a)) or servers[0])
    monkeypatch.setattr(cli, "login", lambda: None)
    monkeypatch.setattr(cli.webbrowser, "open", text_browser)
    monkeypatch.setattr(web.Dashboard, "run", lambda self, stop: None)
    assert cli.main(["serve", "--port", "0"]) == 0 and pages == [200]


def test_busy_port_fails_before_the_sign_in(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        r = subprocess.run([sys.executable, "-m", "claude_usage", "serve", "--port", str(s.getsockname()[1])], cwd=tmp_path,
                           env={**os.environ, "PYTHONPATH": str(REPO)}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    assert r.returncode == 1 and "can't use port" in r.stderr and "--port" in r.stderr and "authorize" not in r.stdout
