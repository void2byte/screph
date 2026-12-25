"""LAN recognition server: this computer's recognition for listed LAN clients.

A listener binds one exact address, admits only listed client addresses and
checks an HMAC of every request (ADR-042). The composing process adds a
listener on each of this computer's addresses inside an allowed client network
(``listen_addresses``: virtual machines behind its virtual switch). It keeps no pixels, text or
reports: an image lives in RAM for one request. Text recognition of prepared
pixels (``/recognize``) is built in; one text recognition runs at a time and
other requests wait for the model inside their own deadline.

Further signed routes are supplied by the process that composes the server
(ADR-044: markup bindings, explicit CV methods, template matching, text
recipes). A route handler receives the verified body and returns the reply
object and an optional payload; it refuses with ``RouteRefusal``.
"""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
import socket
import sys
import threading
import time

from screph_client.contracts import (MAX_CLOCK_SKEW_S, MAX_PIXELS, MAX_REPLY, OCR_SCHEMA,
                                     RecognitionConfigurationError, allowed_clients, client_admitted,
                                     lan_address, port as valid_port, sign)
from screph_client.framing import FRAMED, pack

IDLE_TIMEOUT_S = 60
MAX_CONNECTIONS = 8


class RouteRefusal(Exception):
    """A route handler declines a verified request with an HTTP status and fields."""

    def __init__(self, status, error, **fields):
        super().__init__(error)
        self.status, self.error, self.fields = int(status), str(error), fields


class LocalEngine:
    """The selected OCR environment of this computer, one request at a time.

    ``on_worker`` receives the process id of each model worker when a report first names it,
    so the owner can treat a restarted worker like the first one (its scheduling priority).
    """

    def __init__(self, command, execution, on_worker=None):
        from .ocr_neural import PROFILES
        self.command, self.execution = list(command), execution
        self.backends = tuple(PROFILES)
        self.device = None
        self._lock = threading.Lock()
        self._on_worker, self._worker_pid = on_worker, None

    def _seen(self, report):
        pid = report.get("worker_pid")
        if pid and pid != self._worker_pid:
            self._worker_pid = pid
            if self._on_worker is not None:
                self._on_worker(pid)
        return report

    def prepare(self, backend):
        from .ocr_neural import prepare_neural_ocr, recognize_neural
        import numpy as np
        with self._lock:
            prepare_neural_ocr(backend=backend, command=self.command, preparation_timeout_sec=300,
                               execution=self.execution)
            report = self._seen(recognize_neural(np.zeros((32, 96), np.uint8), backend=backend,
                                                 command=self.command, timeout_sec=60, execution=self.execution))
        self.device = report.get("device")
        return report

    def recognize(self, image, backend, timeout):
        from .ocr_neural import recognize_neural
        queued = time.perf_counter()
        if not self._lock.acquire(timeout=timeout):
            raise TimeoutError("Recognition server is busy beyond the request deadline")
        try:
            started = time.perf_counter()
            remaining = max(1.0, timeout - (started - queued))
            report = self._seen(recognize_neural(image, backend=backend, command=self.command,
                                                 timeout_sec=remaining, execution=self.execution))
            self.device = report.get("device", self.device)
            return report, (started - queued) * 1000, (time.perf_counter() - started) * 1000
        finally:
            self._lock.release()

    def close(self):
        from .ocr_neural import close_neural_ocr_worker
        close_neural_ocr_worker()


def local_ipv4_addresses():
    """IPv4 addresses of this computer's interfaces."""
    import psutil
    return [entry.address for entries in psutil.net_if_addrs().values()
            for entry in entries if entry.family == socket.AF_INET]


def listen_addresses(bind, clients, local=None) -> tuple[str, ...]:
    """The bind address, then this computer's own addresses inside allowed client networks.

    A virtual machine behind this computer's virtual switch reaches the server
    only at the switch's host address: the switch's NAT does not hand its
    packets to this computer's LAN address. Such an address changes with the
    switch's subnet, so it is found when the server starts.
    """
    bind = lan_address(bind)
    entries = allowed_clients(clients if isinstance(clients, str) else ",".join(clients))
    networks = [ipaddress.IPv4Network(entry) for entry in entries if "/" in entry]
    found = [bind]
    for text in (local_ipv4_addresses() if local is None else local):
        try:
            address = ipaddress.IPv4Address(text)
        except ValueError:
            continue
        if str(address) not in found and any(address in network for network in networks):
            found.append(str(address))
    return tuple(found)


class LanOCRServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = MAX_CONNECTIONS
    address_family = socket.AF_INET
    allow_reuse_address = False

    def __init__(self, bind, port, clients, key, engine, *, on_request=None, on_refused=None,
                 routes=None, status_extra=None, runtime_open=None):
        self.clients = frozenset(allowed_clients(clients if isinstance(clients, str) else ",".join(clients)))
        if not self.clients:
            raise RecognitionConfigurationError("List at least one allowed client address")
        if len(key) < 32:
            raise RecognitionConfigurationError("The shared key is not set on this computer")
        self.key, self.engine, self.on_request = bytes(key), engine, on_request
        # Refusals and failures go to their own hook: the client sees only its
        # fallback, so the server log must show the refused side too.
        self.on_refused = on_refused
        # path -> handler(body, client) -> (reply object, payload bytes)
        self.routes = dict(routes or {})
        if any(not path.startswith("/") or path in ("/status", "/recognize") for path in self.routes):
            raise RecognitionConfigurationError("A route replaces a built-in route or has no leading slash")
        self.status_extra, self.runtime_open = status_extra, runtime_open
        self.stopping = threading.Event()
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.served = 0
        super().__init__((lan_address(bind), valid_port(port)), _Handler)

    def server_close(self):
        self.stopping.set()
        super().server_close()

    def status(self):
        engine = self.engine
        status = dict(schema=OCR_SCHEMA, status="ready", backends=list(engine.backends),
                      threads=engine.execution.threads, device=engine.device,
                      device_policy=engine.execution.device, served=self.served, server_time=time.time())
        if self.status_extra is not None:
            status["recognition"] = self.status_extra()
        return status

    def record(self, path, client, value):
        self.served += 1
        if self.on_request is not None:
            self.on_request(dict(client=client, path=path, served=self.served, queue_ms=value.get("queue_ms", 0.0),
                                 server_ms=value.get("server_ms", 0.0)))

    def refused(self, path, client, status, error):
        if self.on_refused is not None:
            try:
                self.on_refused(dict(client=client, path=path, status=status, error=str(error)[:200]))
            except Exception:
                pass  # Logging never changes a refusal.

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(IDLE_TIMEOUT_S)
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # A client that closes its kept-alive connection (a finished process) is
        # not a server failure: no traceback in the error log for reset/aborted/broken pipe.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1

    def setup(self):
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, *_):
        pass

    def reply(self, status, value, payload=None):
        try:
            if payload is None:
                raw, content_type = json.dumps(value, ensure_ascii=True, allow_nan=False).encode(), "application/json"
            else:
                raw, content_type = pack(value, payload), FRAMED
        except (TypeError, ValueError):
            status, raw, content_type = 500, b'{"error":"report is not JSON"}', "application/json"
        if len(raw) > MAX_REPLY:
            status, raw, content_type = 500, b'{"error":"report exceeds its bound"}', "application/json"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if status != 200:
            # A refused request may leave unread body bytes in the stream.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if status != 200:
            self.server.refused(self.path, self.client_address[0], status,
                                value.get("error", "") if type(value) is dict else "")
        self.wfile.write(raw)

    def _served(self, **row):
        server = self.server
        server.served += 1
        if server.on_request is not None:
            server.on_request(dict(client=self.client_address[0], path=self.path, served=server.served, **row))

    def do_POST(self):
        server = self.server
        try:
            if not client_admitted(self.client_address[0], server.clients):
                return self.reply(403, {"error": "client address is not allowed"})
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or self.headers.get("Transfer-Encoding") is not None:
                return self.reply(400, {"error": "exact Content-Length required"})
            length = int(lengths[0])
            if not 0 <= length <= MAX_PIXELS:
                return self.reply(400, {"error": "body size exceeds its bound"})
            body = self.rfile.read(length)
            if len(body) != length:
                return self.reply(400, {"error": "incomplete body"})
            stamp = self.headers.get("X-OCR-Time", "")
            shape_text = self.headers.get("X-OCR-Shape", "")
            try:
                skew = abs(time.time() - float(stamp))
            except ValueError:
                skew = math.inf
            expected = sign(server.key, self.path, stamp, shape_text, body)
            if not hmac.compare_digest(self.headers.get("X-OCR-Auth", ""), expected) or not skew <= MAX_CLOCK_SKEW_S:
                # The time lets an honest client correct its clock offset once.
                return self.reply(403, {"error": "authentication or clock check failed",
                                        "server_time": time.time()})
            engine = server.engine
            if self.path == "/status":
                return self.reply(200, server.status())
            if self.path == "/runtime/zenoh" and server.runtime_open is not None:
                self.close_connection = True
                sent = False

                def ready(value):
                    nonlocal sent
                    sent = True
                    self.reply(200, value)
                    self.wfile.flush()

                try:
                    server.runtime_open(server, self.client_address[0], body, ready)
                except Exception:
                    if not sent:
                        self.reply(503, {"error": "Runtime channel unavailable"})
                return
            route = server.routes.get(self.path)
            if route is not None:
                try:
                    value, payload = route(body, self.client_address[0])
                except RouteRefusal as refusal:
                    return self.reply(refusal.status, {"error": refusal.error, **refusal.fields})
                del body
                server.record(self.path, self.client_address[0], value)
                return self.reply(200, value, payload)
            if self.path != "/recognize":
                return self.reply(404, {"error": "unknown endpoint"})
            backend = self.headers.get("X-OCR-Backend", "")
            if backend not in engine.backends:
                return self.reply(400, {"error": "backend is not served by this computer"})
            try:
                shape = [int(part) for part in shape_text.split(",")]
                timeout = float(self.headers.get("X-OCR-Timeout", "30"))
            except ValueError:
                return self.reply(400, {"error": "invalid shape or timeout"})
            if (len(shape) not in (2, 3) or any(n <= 0 for n in shape) or not body
                    or math.prod(shape) != len(body)):
                return self.reply(400, {"error": "pixel length does not match its shape"})
            if not math.isfinite(timeout) or not 1 <= timeout <= 300:
                return self.reply(400, {"error": "timeout must be within 1..300 s"})
            import numpy as np
            image = np.frombuffer(body, dtype=np.uint8).reshape(shape)
            report, queue_ms, server_ms = engine.recognize(image, backend, timeout)
            del image, body
            self._served(shape=shape, queue_ms=queue_ms, server_ms=server_ms)
            self.reply(200, dict(schema=OCR_SCHEMA, report=report, queue_ms=queue_ms, server_ms=server_ms,
                                 threads=engine.execution.threads, device=report.get("device")))
        except Exception as error:
            try:
                self.reply(500, {"error": f"{type(error).__name__}: {error}"[:500]})
            except OSError:
                pass


def watch_parent(pid, on_exit, *, interval=2.0):
    """Stop the listener when the application that started it is gone."""
    import psutil

    try:
        parent = psutil.Process(pid)
        born = parent.create_time()
    except psutil.Error:
        on_exit()
        return None

    def loop():
        while True:
            time.sleep(interval)
            try:
                alive = parent.is_running() and parent.create_time() == born
            except psutil.Error:
                alive = False
            if not alive:
                on_exit()
                return

    thread = threading.Thread(target=loop, name="ocr-lan-parent-watch", daemon=True)
    thread.start()
    return thread
