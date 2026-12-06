"""TCP fault-injection proxy for tests: bad networks between `requests` and FakeServer.

Usage:
    srv = FakeServer().start()
    proxy = FaultProxy("127.0.0.1", port_of(srv)).start()
    proxy.plan("reset", "pass")          # 1st connection reset, 2nd passes
    requests.get(proxy.base + "/api/oauth/usage", timeout=(0.5, 0.5))
    proxy.stop()

A mode is either a name ("slow") or a (name, params) tuple, e.g. ("slow", {"chunk": 8}).
Modes and params (defaults in MODE_DEFAULTS):
    pass                 forward both ways until either side closes
    reset                accept, then RST (SO_LINGER 0) without forwarding
    close                accept, read the request, close cleanly (FIN), no response
    hang                 accept, read the request, never answer (until stop()/client gives up)
    slow                 forward, drip the response: chunk=16 bytes, delay=0.02 s per chunk
    truncate             forward, send only part of the response then FIN:
                         nbytes=None (exact byte count) else fraction=0.6 of the response
    reset_after_request  forward the request, wait for the full upstream response
                         (so the server has processed it), then RST the client
    delay                wait delay=1.0 s, then pass

Per new connection the mode is: next queued plan() entry; else, if drop_rate > 0 and the
seeded RNG says so, drop_mode; else default. Only binds/connects to 127.0.0.1. Stdlib only.
"""
import random
import select
import socket
import struct
import threading

HOST = "127.0.0.1"
TICK = 0.05  # poll interval so every loop notices stop() quickly

MODE_DEFAULTS = {
    "pass": {},
    "reset": {},
    "close": {},
    "hang": {},
    "slow": {"chunk": 16, "delay": 0.02},
    "truncate": {"nbytes": None, "fraction": 0.6},
    "reset_after_request": {},
    "delay": {"delay": 1.0},
}
MODES = tuple(MODE_DEFAULTS)


def _parse(mode):
    """'name' or (name, {params}) -> (name, merged params). Raises ValueError if unknown."""
    if isinstance(mode, tuple):
        name, params = mode
    else:
        name, params = mode, {}
    if name not in MODE_DEFAULTS:
        raise ValueError(f"unknown fault mode {name!r}; expected one of {MODES}")
    extra = set(params) - set(MODE_DEFAULTS[name])
    if extra:
        raise ValueError(f"unknown params for {name!r}: {sorted(extra)}")
    return name, {**MODE_DEFAULTS[name], **params}


def _rst(sock):
    """Close with RST instead of FIN."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    except OSError:
        pass
    sock.close()


class FaultProxy:
    def __init__(self, target_host, target_port, *, seed=0):
        if target_host not in ("127.0.0.1", "localhost"):
            raise ValueError("FaultProxy only forwards to loopback")
        self.target = (HOST, int(target_port))
        self.default = "pass"
        self.drop_rate = 0.0
        self.drop_mode = "reset"
        self.connections = 0
        self.log: list[str] = []
        self._rng = random.Random(seed)
        self._queue: list = []
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._socks: set = set()
        self._threads: list[threading.Thread] = []
        self._listener = None
        self._accepting = None  # Event that keeps the current accept loop running
        self._accept_thread = None
        self.port = 0

    # ---- lifecycle -------------------------------------------------------------------

    @property
    def base(self) -> str:
        return f"http://{HOST}:{self.port}"

    def start(self):
        self._listen()
        return self

    def stop(self):
        self._stopping.set()
        self._close_listener()
        with self._lock:
            socks, self._socks = list(self._socks), set()
            threads = list(self._threads)
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        for t in threads:
            t.join(timeout=0.5)

    def down(self):
        """Stop listening: new connections are refused (ECONNREFUSED)."""
        self._close_listener()

    def up(self):
        """Listen again on the same port."""
        if self._listener is None:
            self._listen()

    def plan(self, *modes):
        """Queue modes, consumed one per new connection before default/drop_rate apply."""
        for m in modes:
            _parse(m)
        with self._lock:
            self._queue.extend(modes)
        return self

    # ---- internals -------------------------------------------------------------------

    def _listen(self):
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind((HOST, self.port))
        ls.listen(64)
        ls.settimeout(TICK)
        self.port = ls.getsockname()[1]
        self._listener = ls
        self._accepting = threading.Event()
        self._accepting.set()
        self._accept_thread = threading.Thread(
            target=self._accept_loop, args=(ls, self._accepting), daemon=True)
        self._accept_thread.start()

    def _close_listener(self):
        if self._listener is None:
            return
        self._accepting.clear()
        self._accept_thread.join(timeout=1.0)
        self._listener.close()
        self._listener = None

    def _accept_loop(self, ls, accepting):
        while accepting.is_set() and not self._stopping.is_set():
            try:
                conn, _ = ls.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                return
            conn.settimeout(None)
            name, params = self._choose()
            t = threading.Thread(target=self._handle, args=(conn, name, params), daemon=True)
            with self._lock:
                self._socks.add(conn)
                self._threads = [x for x in self._threads if x.is_alive()] + [t]
            t.start()

    def _choose(self):
        with self._lock:
            self.connections += 1
            if self._queue:
                mode = self._queue.pop(0)
            elif self.drop_rate > 0 and self._rng.random() < self.drop_rate:
                mode = self.drop_mode
            else:
                mode = self.default
            name, params = _parse(mode)
            self.log.append(name)
        return name, params

    def _track(self, sock):
        with self._lock:
            self._socks.add(sock)

    def _forget(self, *socks):
        with self._lock:
            for s in socks:
                self._socks.discard(s)

    def _handle(self, client, name, params):
        upstream = None
        try:
            if name == "reset":
                _rst(client)
            elif name == "close":
                self._read_request(client)
                client.shutdown(socket.SHUT_RDWR)
                client.close()
            elif name == "hang":
                self._read_request(client)
                self._wait_client_gone(client)
                client.close()
            else:
                if name == "delay" and self._stopping.wait(params["delay"]):
                    client.close()
                    return
                upstream = socket.create_connection(self.target, timeout=2)
                upstream.settimeout(None)
                self._track(upstream)
                self._relay(client, upstream, name, params)
        except OSError:
            pass
        finally:
            for s in (client, upstream):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
            self._forget(client, upstream)

    def _read_request(self, client):
        """Read one HTTP request (headers + Content-Length body), best effort."""
        buf = b""
        while not self._stopping.is_set():
            r, _, _ = select.select([client], [], [], TICK)
            if not r:
                continue
            data = client.recv(65536)
            if not data:
                return buf
            buf += data
            head, sep, body = buf.partition(b"\r\n\r\n")
            if sep:
                length = 0
                for line in head.split(b"\r\n")[1:]:
                    k, _, v = line.partition(b":")
                    if k.strip().lower() == b"content-length":
                        length = int(v.strip() or 0)
                if len(body) >= length:
                    return buf
        return buf

    def _wait_client_gone(self, client):
        while not self._stopping.is_set():
            r, _, _ = select.select([client], [], [], TICK)
            if r and not client.recv(65536):
                return

    def _relay(self, client, upstream, name, params):
        held = bytearray()
        while not self._stopping.is_set():
            r, _, _ = select.select([client, upstream], [], [], TICK)
            if client in r:
                data = client.recv(65536)
                if not data:
                    return  # client gave up
                upstream.sendall(data)
            if upstream in r:
                data = upstream.recv(65536)
                if not data:
                    break  # upstream finished its response
                if name == "slow":
                    self._drip(client, data, params["chunk"], params["delay"])
                elif name in ("truncate", "reset_after_request"):
                    held += data
                else:
                    client.sendall(data)
        else:
            return
        if name == "truncate":
            n = params["nbytes"]
            if n is None:
                n = int(len(held) * params["fraction"])
            client.sendall(bytes(held[:n]))
            client.shutdown(socket.SHUT_RDWR)
        elif name == "reset_after_request":
            self._forget(client)
            _rst(client)

    def _drip(self, client, data, chunk, delay):
        for i in range(0, len(data), chunk):
            client.sendall(data[i:i + chunk])
            if self._stopping.wait(delay):
                return
