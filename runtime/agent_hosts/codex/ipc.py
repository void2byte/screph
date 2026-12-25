"""Authenticated loopback transport for trusted Screph processes.

Only the finite host interface is exposed, never raw Codex JSON-RPC. Credentials
come from the application secret store; registry files contain no bearer token.
HTTP bodies, exceptions containing bodies, and access logs are never recorded.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hmac
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import uuid

from .errors import CodexCancelledError, CodexError

MAX_BYTES = 16 * 1024 * 1024
PROTOCOL = 1


class HostEndpoint:
    def __init__(self, host, token: str, *, lease_timeout=20):
        self.host, self.token = host, token
        self.lease_timeout = lease_timeout
        self._lock = threading.RLock()
        self._leases: dict[str, float] = {}
        self._calls: dict[str, tuple[str, threading.Event]] = {}
        self._seen_calls: dict[str, set[str]] = {}
        self._cancelled_before_start: dict[tuple[str, str], float] = {}
        self._stopped = threading.Event()
        self._capacity = threading.BoundedSemaphore(64)
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def log_message(self, *_):
                pass

            def do_POST(self):
                self.connection.settimeout(35)
                if (self.path != "/codex/v1" or self.headers.get("Origin")
                        or self.headers.get("Host") != f"127.0.0.1:{endpoint.port}"
                        or not hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + endpoint.token).encode())
                        or self.headers.get("Content-Type") != "application/json"):
                    self.send_error(403)
                    return
                if not endpoint._capacity.acquire(blocking=False):
                    self.send_error(503)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_BYTES or self.headers.get("Transfer-Encoding"):
                        raise ValueError()
                    packet = json.loads(self.rfile.read(length))
                    result = {"result": endpoint.dispatch(packet)}
                except CodexError as exc:
                    result = {"error": {"code": exc.code, "message": str(exc)}}
                except Exception:
                    result = {"error": {"code": "ipc_error", "message": "Invalid Codex host operation"}}
                finally:
                    endpoint._capacity.release()
                try:
                    data = json.dumps(result, ensure_ascii=False).encode()
                    if len(data) > MAX_BYTES:
                        self.send_error(413)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(data)
                except (OSError, ValueError):
                    pass

        class BoundedServer(ThreadingHTTPServer):
            slots = threading.BoundedSemaphore(64)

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
                    super().process_request_thread(request, address)
                finally:
                    self.slots.release()

        self._server = BoundedServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": .1},
                                        name="screph-codex-host", daemon=True)
        self._reaper = threading.Thread(target=self._reap, name="screph-codex-leases", daemon=True)

    def start(self):
        self._thread.start()
        self._reaper.start()

    def dispatch(self, packet: dict):
        if not isinstance(packet, dict) or packet.get("epoch") != self.host.epoch:
            raise CodexError("The Codex host has changed; reconnect", code="host_changed")
        operation = packet.get("operation")
        if operation == "info":
            return {**self.host.info(), "protocol": PROTOCOL}
        if operation == "acquire":
            with self._lock:
                if len(self._leases) >= 32:
                    raise CodexError("Too many Codex consumers", code="host_busy")
                lease = self.host.acquire(packet["role"])
                self._leases[lease] = time.monotonic()
                self._seen_calls[lease] = set()
                return lease
        lease = packet.get("lease_id")
        with self._lock:
            if lease not in self._leases:
                raise CodexError("Unknown Codex connection", code="lease_closed")
            self._leases[lease] = time.monotonic()
        if operation == "poll":
            # A single native event can be large. Avoid combining many maximum
            # sized events into one HTTP response and losing consumed events.
            return self.host.poll(lease, timeout=.2, limit=1)
        if operation == "barrier":
            return self.host.barrier(lease, str(packet["token"]))
        if operation == "respond":
            return self.host.respond(lease, packet["request_id"], packet["result"])
        if operation == "claim_workspace":
            return self.host.claim_workspace(lease, packet["workspace"])
        if operation == "release":
            result = self.host.release(lease)
            with self._lock:
                if result:
                    self._leases.pop(lease, None)
                    self._seen_calls.pop(lease, None)
            return result
        if operation == "cancel":
            with self._lock:
                call = self._calls.get(packet["call_id"])
                if call and call[0] == lease:
                    call[1].set()
                elif packet["call_id"] not in self._seen_calls[lease]:
                    if len(self._cancelled_before_start) < 128:
                        self._cancelled_before_start[(lease, packet["call_id"])] = time.monotonic()
            return None
        if operation == "request":
            call_id = str(packet["call_id"])
            cancelled = threading.Event()
            with self._lock:
                if call_id in self._calls or call_id in self._seen_calls[lease]:
                    raise CodexError("Duplicate host request", code="duplicate_request")
                if len(self._seen_calls[lease]) >= 1024:
                    raise CodexError("Reconnect this Codex consumer to continue", code="host_call_limit")
                self._seen_calls[lease].add(call_id)
                if self._cancelled_before_start.pop((lease, call_id), None) is not None:
                    raise CodexCancelledError()
                self._calls[call_id] = lease, cancelled
            try:
                return self.host.request(lease, packet["method"], packet.get("params"),
                                         timeout=min(max(float(packet.get("timeout", 15)), .1), 120),
                                         cancelled=cancelled.is_set)
            finally:
                with self._lock:
                    self._calls.pop(call_id, None)
        raise CodexError("Unsupported Codex host operation", code="scope_mismatch")

    def _reap(self):
        while not self._stopped.wait(1):
            with self._lock:
                self._cancelled_before_start = {key: timestamp for key, timestamp in self._cancelled_before_start.items()
                                               if key[0] in self._leases and time.monotonic() - timestamp < 30}
                expired = [lease for lease, seen in self._leases.items()
                           if time.monotonic() - seen > self.lease_timeout]
            for lease in expired:
                try:
                    if self.host.release(lease):
                        with self._lock:
                            self._leases.pop(lease, None)
                            self._seen_calls.pop(lease, None)
                except CodexError:
                    with self._lock:
                        self._leases.pop(lease, None)
                        self._seen_calls.pop(lease, None)

    def close(self):
        self._stopped.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)
        self._reaper.join(timeout=10)


class RemoteHost:
    """The same lease port as CodexHost, without process ownership."""

    def __init__(self, *, port: int, token: str, epoch: str, identity: str):
        self.port, self.token, self.epoch, self.identity = port, token, epoch, identity
        self._running = True

    @property
    def running(self):
        return self._running

    @property
    def in_use(self):
        # A borrowing process must never stop the owner's host.
        return True

    def _call(self, operation, *, wire_timeout=18, **kwargs):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=wire_timeout)
        data = json.dumps({"epoch": self.epoch, "operation": operation, **kwargs}, ensure_ascii=False).encode()
        if len(data) > MAX_BYTES:
            raise CodexError("Codex request is too large", code="request_too_large")
        try:
            connection.request("POST", "/codex/v1", data, {
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(MAX_BYTES + 1)
            if response.status != 200 or len(raw) > MAX_BYTES:
                raise ValueError()
            result = json.loads(raw)
        except (OSError, ValueError, HTTPException) as exc:
            self._running = False
            raise CodexError("The shared Codex host disconnected", code="runtime_disconnected") from exc
        finally:
            connection.close()
        if "error" in result:
            error = result["error"]
            if error["code"] == "cancelled":
                raise CodexCancelledError()
            raise CodexError(error["message"], code=error["code"])
        return result["result"]

    def info(self):
        return self._call("info", wire_timeout=2)

    def acquire(self, role):
        return self._call("acquire", role=role)

    def poll(self, lease_id, **_):
        return self._call("poll", lease_id=lease_id, wire_timeout=3)

    def barrier(self, lease_id, token):
        return self._call("barrier", lease_id=lease_id, token=token)

    def respond(self, lease_id, request_id, result):
        return self._call("respond", lease_id=lease_id, request_id=request_id, result=result)

    def claim_workspace(self, lease_id, workspace):
        return self._call("claim_workspace", lease_id=lease_id, workspace=workspace)

    def release(self, lease_id):
        return self._call("release", lease_id=lease_id)

    def request(self, lease_id, method, params=None, *, timeout=15, cancelled=None):
        if cancelled and cancelled():
            raise CodexCancelledError()
        call_id = uuid.uuid4().hex
        # A second connection carries cancellation while the first waits for
        # RPC. The server's scoped request tracks late native events as usual.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self._call, "request", lease_id=lease_id, method=method,
                                 params=params, call_id=call_id, timeout=timeout, wire_timeout=timeout + 3)
            sent_cancel = False
            while not future.done():
                if not sent_cancel and cancelled and cancelled():
                    self._call("cancel", lease_id=lease_id, call_id=call_id, wire_timeout=2)
                    sent_cancel = True
                time.sleep(.02)
            return future.result()

    def shutdown(self) -> bool:
        self._running = False
        return True

    def shutdown_if_idle(self):
        return False
