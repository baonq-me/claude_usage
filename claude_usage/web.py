"""Local web dashboard: `python -m claude_usage serve`.

A small standard-library HTTP server on 127.0.0.1. One background thread updates usage,
reads the local logs and works out the estimates; requests only render the latest result.

Other websites can't read the page: the server answers only when the Host header names this
computer (which stops DNS rebinding), sends no CORS headers and forbids framing. It serves
GET and HEAD only, and never an account name, email or token.
"""
import dataclasses
import datetime as dt
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import alerts, console, forecast, report, shapes, web_page

HOST = "127.0.0.1"
WEEKS = (4, 8, 12)
DEFAULT_WEEKS = 8
LOG_DAYS = 7 * (max(WEEKS) + 1) + 2  # the longest report plus the running week
FILTER_MAX = 300
CSV_FILES = ("/weekly.csv", "/daily.csv", "/replies.csv")


class Dashboard:
    """Usage, estimates and reports behind the page. tick() runs in one thread only."""

    def __init__(self, interval: float, method: str = "pace", feed: alerts.LogFeed | None = None,
                 poller: console.Poller | None = None, prof: console.ProfilePoller | None = None, clock=time.time):
        self.clock = clock
        self.poller = poller or console.Poller(interval, clock=clock)
        self.prof = prof or console.ProfilePoller(clock=clock)
        self.feed = feed or alerts.LogFeed(days=LOG_DAYS)
        self.caster = alerts.Forecaster(method, self.feed)
        self.problem: str | None = None  # a bug in the last tick, shown instead of freezing silently
        self._reports: dict = {}
        self._lock = threading.Lock()

    def tick(self) -> None:
        """Update whatever is due. Never raises: this is the only thread that updates the page."""
        try:
            self._tick()
            self.problem = None
        except Exception as e:  # noqa: BLE001
            self.problem = f"internal error ({type(e).__name__})"

    def _tick(self) -> None:
        if self.poller.due():
            try:
                self.poller.poll()
            except Exception as e:  # noqa: BLE001 - shown on the page, the server keeps running
                self.poller.apply(None, f"{type(e).__name__}: {e}")
            if self.poller.error is None:
                self.caster.update(self.poller.summary, self.clock())
                self.prof.arm()
        if self.prof.due():
            self.prof.poll()
        self.caster.settle()

    def run(self, stop: threading.Event) -> None:
        self.feed.start()  # don't make the report wait for the first usage reply
        while not stop.is_set():
            self.tick()
            stop.wait(1.0)

    def report(self, weeks: int, model: str | None, project: str | None) -> shapes.Report | None:
        """The report for these filters, or None while the logs are still being read."""
        replies, now = self.feed.replies, self.clock()
        if replies is None:
            return None
        key = (id(replies), dt.date.fromtimestamp(now), weeks, model, project)
        with self._lock:
            if key not in self._reports:
                if len(self._reports) >= 32 or any(k[0] != id(replies) for k in self._reports):
                    self._reports.clear()
                self._reports[key] = report.build(replies, now, weeks, model, project)
            return self._reports[key]

    def page(self, weeks: int, model: str | None, project: str | None) -> shapes.PageData:
        now, p = self.clock(), self.poller
        shown = [(k, at) for k, at in self.caster.alerts if at > now and k in (p.summary or {})]
        return shapes.PageData(now=now, summary=p.summary, plan=(self.prof.summary or {}).get("plan"),
                               last_ok=p.last_ok, next_at=p.next_at, error=public_error(p.error) or self.problem, alerts=shown,
                               method=self.caster.method, estimates=self._estimates(now),
                               report=self.report(weeks, model, project), report_error=self.feed.error)

    def _estimates(self, now: float) -> dict[str, dict[str, shapes.Estimate]]:
        """The estimates that still hold: after a long outage a window or an expected time may have passed."""
        running = {w.key for w in forecast.windows(self.poller.summary, now)}
        old = "waiting for an update"
        return {m: {k: dataclasses.replace(e, likely=False, at=None, odds=None, reason=old) if e.likely and e.at <= now else e
                    for k, e in found.items() if k in running} for m, found in list(self.caster.table.items())}

    def csv(self, path: str, weeks: int, model: str | None, project: str | None) -> str | None:
        replies = self.feed.replies
        if replies is None:
            return None
        if path == "/weekly.csv":
            return report.weekly_csv(self.report(weeks, model, project))
        make = report.daily_csv if path == "/daily.csv" else report.replies_csv
        return make(replies, self.clock(), weeks, model, project)


def public_error(error: str | None) -> str | None:
    """An update error without the server's reply text, which could hold personal data."""
    return re.sub(r"(failed: HTTP \d+)\b.*", r"\1", error, flags=re.DOTALL) if error else None


def filters(query: str) -> tuple[int, str | None, str | None]:
    """(weeks, model, project) from a query string; anything unusable falls back to the default."""
    q = urllib.parse.parse_qs(query, max_num_fields=20)
    weeks = q.get("weeks", [""])[0]
    model, project = (q.get(k, [""])[0][:FILTER_MAX] or None for k in ("model", "project"))
    return int(weeks) if weeks in {str(w) for w in WEEKS} else DEFAULT_WEEKS, model, project


class Handler(BaseHTTPRequestHandler):
    server_version = "claude_usage"
    sys_version = ""
    timeout = 15  # a stuck client can't hold a thread for long

    def _send(self, status: int, body: str, kind: str = "text/plain", nonce: str | None = None, **headers) -> None:
        data = body.encode("utf-8", "replace")
        self.send_response(status)
        csp = "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        if nonce:
            csp += f"; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'"
        for name, value in {
            "Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(data)),
            "Content-Security-Policy": csp, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
            **{k.replace("_", "-"): v for k, v in headers.items()},
        }.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _is_local(self) -> bool:
        port = self.server.server_address[1]
        names = [HOST, "localhost"] if port == 80 else [f"{HOST}:{port}", f"localhost:{port}"]
        return self.headers.get_all("Host", []) in [[n] for n in names]

    def do_GET(self) -> None:
        if not self._is_local():
            return self._send(403, "This page only answers on this computer.\n")
        url = urllib.parse.urlsplit(self.path)
        board: Dashboard = self.server.dashboard
        try:
            wanted = filters(url.query)
        except ValueError:  # too many fields
            return self._send(400, "Bad request.\n")
        try:
            self._answer(board, url.path, wanted)
        except (ConnectionError, TimeoutError):
            raise  # the browser went away
        except Exception as e:  # noqa: BLE001 - say so instead of sending nothing
            self._send(500, f"The page could not be made ({type(e).__name__}).\n")

    def _answer(self, board: Dashboard, path: str, wanted: tuple[int, str | None, str | None]) -> None:
        if path == "/":
            nonce = secrets.token_urlsafe(16)
            data = board.page(*wanted)
            waiting = not data.error and data.summary is None or not data.report_error and data.report is None
            html = web_page.render(data, weeks=wanted[0], refresh_s=3 if waiting else 60)
            return self._send(200, html.replace("{{NONCE}}", nonce), "text/html", nonce)
        if path in CSV_FILES:
            text = board.csv(path, *wanted)
            if text is None:
                return self._send(503, "Still reading the logs, try again in a few seconds.\n", Retry_After="5")
            return self._send(200, text, "text/csv", Content_Disposition=f'attachment; filename="{path[1:]}"')
        return self._send(404, "Not found.\n")

    do_HEAD = do_GET

    def log_message(self, *args) -> None:
        """Keep the terminal quiet, and project names out of logs."""


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, dashboard: Dashboard):
        self.dashboard = dashboard
        super().__init__((HOST, port), Handler)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_address[1]}"

    def handle_error(self, request, client_address) -> None:
        """A browser that hangs up mid-reply is not worth a traceback."""


def serve(server: Server) -> None:
    """Answer requests until Ctrl-C."""
    stop = threading.Event()
    threading.Thread(target=server.dashboard.run, args=(stop,), daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
