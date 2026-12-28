"""Local web dashboard: beside the console, or alone with `python -m claude_usage serve`.

A small standard-library HTTP server on 127.0.0.1. One thread updates usage and works out the
estimates (beside the console: the console's own loop, so there is one request per update);
requests only render the latest result.

Other websites can't read the page: the server answers only when the Host header names this
computer (which stops DNS rebinding), sends no CORS headers and forbids framing. It serves
pages, CSV files and one form, the import of another machine's export, and never an account
name, email or token. The import needs a code from the page and the page's own Origin, so
another website can't send one.
"""
import contextlib
import dataclasses
import errno
import hmac
import datetime as dt
import re
import secrets
import socketserver
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import alerts, config, console, forecast, imports, merge, report, shapes, web_page

HOST = "127.0.0.1"
WEEKS = (4, 8, 12)
DEFAULT_WEEKS = 8
LOG_DAYS = 3650  # everything, so an import can tell what is already counted
FOLDER_EVERY_S = 5.0  # how often the data folder is checked
UPLOAD_MAX = 4 * merge.MAX_BYTES  # one form, all files together
LOGS_WAIT_S = 60.0
FILTER_MAX = 300
NEXT_PORTS = 20  # tried in order when the wanted port is taken; after that the system picks one
CSV_FILES = ("/weekly.csv", "/daily.csv", "/replies.csv")


class Dashboard:
    """Usage, estimates and reports behind the page. tick() runs in one thread only."""

    def __init__(self, interval: float, method: str = "pace", feed: alerts.LogFeed | None = None,
                 poller: console.Poller | None = None, prof: console.ProfilePoller | None = None, clock=time.time,
                 folder: imports.Folder | None = None, lazy: bool = False):
        """lazy: read the logs and the data folder only once the page is opened (or the method needs the logs)."""
        self.clock = clock
        self.poller = poller or console.Poller(interval, clock=clock)
        self.prof = prof or console.ProfilePoller(clock=clock)
        self.feed = feed or alerts.LogFeed(days=LOG_DAYS)
        self.feed.asleep = lazy and not alerts.needs_logs(method)
        self.caster = alerts.Forecaster(method, self.feed)
        self._sleeping = lazy
        self._stop = threading.Event()
        self.problem: str | None = None  # a bug in the last tick, shown instead of freezing silently
        self.folder = folder or imports.Folder(config.DATA_DIR, imports.machine_name(config.MACHINE))
        self.token = secrets.token_urlsafe(24)  # proves that an import came from this page
        self.imported: list[shapes.ImportResult] = []  # results of the latest import
        self._folder_lock = threading.Lock()  # held while files are read, which may take long; pages never wait for it
        self._merged: tuple = (None, None, None)  # (local replies, imported replies, both combined)
        self._reports: dict = {}
        self._reports_of: list | None = None  # the replies the cached reports were made from
        self._lock = threading.RLock()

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
        threading.Thread(target=self._watch_folder, args=(stop,), daemon=True).start()
        while not stop.is_set():
            self.tick()
            stop.wait(1.0)

    def wake(self) -> None:
        """The page was opened: a lazy dashboard starts reading the logs and the data folder."""
        with self._lock:
            if not self._sleeping:
                return
            self._sleeping = self.feed.asleep = False
        self.feed.start()
        threading.Thread(target=self._watch_folder, args=(self._stop,), daemon=True).start()

    def close(self) -> None:
        self._stop.set()

    def _watch_folder(self, stop: threading.Event) -> None:
        """In its own thread: a file in a cloud folder may be downloaded only when it is opened."""
        while not stop.is_set():
            try:
                self.check_folder()
            except Exception:  # noqa: BLE001 - tried again next time; the live limits go on
                pass
            stop.wait(FOLDER_EVERY_S)

    def check_folder(self) -> None:
        with self._folder_lock:
            self.folder.refresh()

    def replies(self) -> list[shapes.Reply] | None:
        """This computer's replies and the imported ones, each once. None while the logs are being read."""
        with self._lock:
            local, other = self.feed.replies, self.folder.replies
            if local is None:
                return None
            if self._merged[0] is not local or self._merged[1] is not other:
                self._merged = (local, other, merge.combine(local, other) if other else local)
            return self._merged[2]

    def add_files(self, files: list[tuple[str, bytes]]) -> None:
        """Import uploaded files. Waits for the first log read, to know what is already counted."""
        end = time.monotonic() + LOGS_WAIT_S
        while self.feed.replies is None and time.monotonic() < end:
            time.sleep(0.05)
        with self._folder_lock:
            results = []
            self.folder.refresh()
            for name, data in files:
                known = {r.id for r in self.replies() or self.folder.replies}
                results.append(self.folder.add(name, data, known))
                self.folder.refresh()
            self.imported = results

    def report(self, weeks: int, model: str | None = None, project: str | None = None,
               machine: str | None = None) -> shapes.Report | None:
        """The report for these filters, or None while the logs are still being read."""
        with self._lock:
            replies, now = self.replies(), self.clock()
            if replies is None:
                return None
            if self._reports_of is not replies or len(self._reports) >= 32:
                self._reports, self._reports_of = {}, replies
            key = (dt.date.fromtimestamp(now), weeks, model, project, machine)
            if key not in self._reports:
                self._reports[key] = report.build(replies, now, weeks, model, project, machine)
            return self._reports[key]

    def page(self, weeks: int, model: str | None = None, project: str | None = None,
             machine: str | None = None) -> shapes.PageData:
        now, p = self.clock(), self.poller
        shown = [(k, at) for k, at in self.caster.alerts if at > now and k in (p.summary or {})]
        return shapes.PageData(now=now, summary=p.summary, plan=(self.prof.summary or {}).get("plan"),
                               last_ok=p.last_ok, next_at=p.next_at, error=public_error(p.error) or self.problem, alerts=shown,
                               method=self.caster.method, estimates=self._estimates(now),
                               report=self.report(weeks, model, project, machine),
                               report_error=None if self.replies() else self.feed.error,
                               imports=self.imported + self.folder.problems, import_token=self.token)

    def _estimates(self, now: float) -> dict[str, dict[str, shapes.Estimate]]:
        """The estimates that still hold: after a long outage a window or an expected time may have passed."""
        running = {w.key for w in forecast.windows(self.poller.summary, now)}
        old = "waiting for an update"
        return {m: {k: dataclasses.replace(e, likely=False, at=None, odds=None, reason=old) if e.likely and e.at <= now else e
                    for k, e in found.items() if k in running} for m, found in list(self.caster.table.items())}

    def csv(self, path: str, weeks: int, model: str | None = None, project: str | None = None,
            machine: str | None = None) -> str | None:
        replies, now = self.replies(), self.clock()
        if replies is None:
            return None
        if path == "/weekly.csv":
            return report.weekly_csv(self.report(weeks, model, project, machine))
        if path == "/daily.csv":
            return report.daily_csv(replies, now, weeks, model, project, machine)
        return report.replies_csv(replies, now, weeks, model, project, machine, self.folder.own_name)


def public_error(error: str | None) -> str | None:
    """An update error without the server's reply text, which could hold personal data."""
    return re.sub(r"(failed: HTTP \d+)\b.*", r"\1", error, flags=re.DOTALL) if error else None


def form_parts(body: bytes, content_type: str) -> list[tuple[str, str, bytes]]:
    """(field, file name, content) of a multipart form, in order. Raises ValueError when it isn't one."""
    found = re.fullmatch(r'multipart/form-data;\s*boundary="?([^";]{1,200})"?', content_type.strip(), re.IGNORECASE)
    if not found:
        raise ValueError("not a multipart form")
    parts = []
    for part in (b"\r\n" + body).split(b"\r\n--" + found.group(1).encode("latin-1", "replace"))[1:]:
        if part.startswith(b"--"):
            return parts
        head, blank, content = part.partition(b"\r\n\r\n")
        names = dict(re.findall(r'\b(name|filename)="([^"]*)"', head.decode("utf-8", "replace")))
        if not blank or "name" not in names:
            raise ValueError("damaged form")
        parts.append((names["name"], names.get("filename", ""), content))
    raise ValueError("the form was cut off")


def filters(query: str) -> tuple[int, str | None, str | None, str | None]:
    """(weeks, model, project, machine) from a query string; anything unusable falls back to the default."""
    q = urllib.parse.parse_qs(query, max_num_fields=20)
    weeks = q.get("weeks", [""])[0]
    model, project, machine = (q.get(k, [""])[0][:FILTER_MAX] or None for k in ("model", "project", "machine"))
    return int(weeks) if weeks in {str(w) for w in WEEKS} else DEFAULT_WEEKS, model, project, machine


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
            "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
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
            if url.path == "/" or url.path in CSV_FILES:
                board.wake()
            self._answer(board, url.path, wanted)
        except (ConnectionError, TimeoutError):
            raise  # the browser went away
        except Exception as e:  # noqa: BLE001 - say so instead of sending nothing
            self._send(500, f"The page could not be made ({type(e).__name__}).\n")

    def _answer(self, board: Dashboard, path: str, wanted: tuple) -> None:
        if path == "/":
            nonce = secrets.token_urlsafe(16)
            data = board.page(*wanted)
            waiting = not data.error and data.summary is None or not data.report_error and data.report is None \
                or board.caster.pending
            html = web_page.render(data, weeks=wanted[0], refresh_s=3 if waiting else 60)
            return self._send(200, html.replace("{{NONCE}}", nonce), "text/html", nonce)
        if path in CSV_FILES:
            text = board.csv(path, *wanted)
            if text is None:
                return self._send(503, "Still reading the logs, try again in a few seconds.\n", Retry_After="5")
            return self._send(200, text, "text/csv", Content_Disposition=f'attachment; filename="{path[1:]}"')
        return self._send(404, "Not found.\n")

    do_HEAD = do_GET

    def do_POST(self) -> None:
        """The import form, the only request that changes something."""
        self.close_connection = True
        origins = self.headers.get_all("Origin", [])
        if not self._is_local() or origins != [f"http://{self.headers['Host']}"]:
            return self._refuse(403, "Imports are only accepted from the dashboard page itself.\n")
        if urllib.parse.urlsplit(self.path).path != "/import":
            return self._refuse(404, "Not found.\n")
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,12}", length):
            return self._refuse(411, "Bad request.\n")
        if int(length) > UPLOAD_MAX:
            return self._refuse(413, "Too much at once: 50 MB per file, 200 MB together.\n")
        try:
            parts = form_parts(self.rfile.read(int(length)), self.headers.get("Content-Type", ""))
        except ValueError:
            return self._send(400, "Bad request.\n")
        fields = {name: content.decode("utf-8", "replace") for name, _, content in parts if name != "file"}
        board: Dashboard = self.server.dashboard
        if not hmac.compare_digest(fields.get("token", "").encode(), board.token.encode()):
            return self._send(403, "This page is out of date. Go back, reload it and import again.\n")
        files = [(name[:FILTER_MAX], content) for field, name, content in parts if field == "file" and name]
        try:
            board.add_files(files)
        except Exception as e:  # noqa: BLE001 - say so instead of sending nothing
            return self._send(500, f"The import failed ({type(e).__name__}).\n")
        keep = {k: fields[k][:FILTER_MAX] for k in ("weeks", "model", "project", "machine") if fields.get(k)}
        self._send(303, "", Location="/" + ("?" + urllib.parse.urlencode(keep) if keep else ""))

    def _refuse(self, status: int, body: str) -> None:
        """Answer without using the upload. Some of it is still read, or the browser would show no answer."""
        self._send(status, body)
        left = min(int(self.headers["Content-Length"]) if (self.headers.get("Content-Length") or "").isdigit() else 0, UPLOAD_MAX)
        while left > 0 and (got := self.rfile.read(min(left, 1 << 16))):
            left -= len(got)

    def log_message(self, *args) -> None:
        """Keep the terminal quiet, and project names out of logs."""


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, dashboard: Dashboard):
        self.dashboard = dashboard
        super().__init__((HOST, port), Handler)

    def server_bind(self) -> None:
        """Without HTTPServer's lookup of the computer's name, which takes seconds on some networks."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_address[1]}"

    def handle_error(self, request, client_address) -> None:
        """A browser that hangs up mid-reply is not worth a traceback."""


def open_server(port: int, dashboard: Dashboard) -> Server:
    """A server on this port, or on the next free one. Raises OSError or OverflowError for an unusable port."""
    for p in [port, *range(port + 1, min(port + 1 + NEXT_PORTS, 65536))]:
        try:
            return Server(p, dashboard)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
    return Server(0, dashboard)


@contextlib.contextmanager
def beside_console(server: Server):
    """Answer requests in the background while the console runs and keeps the dashboard's data current."""
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.dashboard.close()
        server.shutdown()
        server.server_close()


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
