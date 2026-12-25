"""Consumer connection with its own event stream and no process-stop authority."""

from __future__ import annotations

from contextlib import contextmanager
import queue
import threading
import uuid

from .errors import CodexError


class CodexClient:
    def __init__(self, host, role: str):
        self.host = host
        self.role = role
        self.lease_id = host.acquire(role)
        self._closed = threading.Event()
        self._released = False
        self._lock = threading.RLock()
        self._listeners: set[queue.Queue] = set()
        self._observers: list = []
        self._failure = None
        self._requests = 0
        self._barriers: dict[str, threading.Event] = {}
        self._pump = threading.Thread(target=self._read, name="screph-codex-events", daemon=True)
        self._pump.start()

    @property
    def running(self) -> bool:
        return not self._closed.is_set() and self._failure is None and self.host.running

    @property
    def in_use(self) -> bool:
        with self._lock:
            return bool(self._requests or self._listeners)

    @property
    def pid(self) -> int:
        return self.host.info()["pid"]

    def observe(self, callback):
        with self._lock:
            self._observers.append(callback)

    def unobserve(self, callback):
        with self._lock:
            if callback in self._observers:
                self._observers.remove(callback)

    @contextmanager
    def events(self):
        events = queue.Queue(maxsize=2048)
        with self._lock:
            self._listeners.add(events)
        try:
            yield events
        finally:
            with self._lock:
                self._listeners.discard(events)

    def request(self, method: str, params: dict | None = None, **kwargs) -> dict:
        if not self.running:
            raise CodexError("Codex connection is closed", code=self._failure or "runtime_disconnected")
        with self._lock:
            self._requests += 1
        try:
            result = self.host.request(self.lease_id, method, params, **kwargs)
            self._drain_before_response()
            return result
        finally:
            with self._lock:
                self._requests -= 1

    def respond(self, request_id, result: dict):
        return self.host.respond(self.lease_id, request_id, result)

    def claim_workspace(self, workspace):
        self.host.claim_workspace(self.lease_id, str(workspace))

    def _drain_before_response(self):
        if threading.current_thread() is self._pump:
            return
        token, done = uuid.uuid4().hex, threading.Event()
        with self._lock:
            self._barriers[token] = done
        try:
            self.host.barrier(self.lease_id, token)
            if not done.wait(3):
                raise CodexError("Codex event delivery did not complete", code="subscriber_overflow")
        finally:
            with self._lock:
                self._barriers.pop(token, None)

    def _read(self):
        try:
            while not self._closed.is_set():
                rows = self.host.poll(self.lease_id, timeout=.2)
                for method, payload in rows:
                    if method == "screph/barrier":
                        with self._lock:
                            done = self._barriers.get(payload.get("id"))
                        if done is not None:
                            done.set()
                        continue
                    if method in {"screph/disconnected", "screph/overflow"}:
                        self._failure = payload.get("code", "runtime_disconnected")
                    with self._lock:
                        observers, listeners = tuple(self._observers), tuple(self._listeners)
                    for callback in observers:
                        try:
                            callback(method, payload)
                        except Exception:
                            # One view's callback cannot break routing for other
                            # conversations, or another observer on this lease.
                            self.unobserve(callback)
                    for listener in listeners:
                        try:
                            listener.put_nowait((method, payload))
                        except queue.Full:
                            with self._lock:
                                self._listeners.discard(listener)
                            while True:
                                try:
                                    listener.get_nowait()
                                except queue.Empty:
                                    break
                            listener.put_nowait(("screph/overflow", {"code": "subscriber_overflow"}))
                if not self.host.running:
                    break
        except CodexError as exc:
            self._failure = exc.code

    def close(self) -> bool:
        self._closed.set()
        if threading.current_thread() is not self._pump:
            self._pump.join(timeout=3)
        if self._released:
            return True
        try:
            self._released = self.host.release(self.lease_id)
        except CodexError as exc:
            if exc.code != "lease_closed":
                raise
            self._released = True
        return self._released

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
