"""One scenario's authenticated bridge to its existing native Code budget."""

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from llm.core.native_execution_policy_proxy import MAX_BODY, PROXY_ENV


def _integer(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid bounded native metadata")
    return value


def _text(value, maximum=256):
    if not isinstance(value, str) or len(value) > maximum or "\0" in value:
        raise ValueError("Invalid native identity")
    return value


@dataclass
class _Admission:
    expires: float
    cancelled: Event = field(default_factory=Event)
    lock: Lock = field(default_factory=Lock)
    ticket: object = None
    ticket_id: str = ""
    status: str = "pending"
    review: object = None
    threads: list = field(default_factory=list)

    def expired(self):
        # This callback runs under ModelBudget.lock; never acquire bridge locks.
        return self.cancelled.is_set() or monotonic() >= self.expires


class NativeCodeBudgetServer:
    def __init__(self, budget, *, scenario_id, expected_model, lease_seconds=30):
        _text(scenario_id)
        _text(expected_model)
        if not scenario_id or not expected_model or not 2 <= lease_seconds <= 120:
            raise ValueError("Invalid native Code scope")
        with budget.lock:
            if not budget.active or not budget.run_id:
                raise ValueError("Native Code budget requires an active run")
            self.run_id = budget.run_id
        self.budget, self.scenario_id, self.expected_model = budget, scenario_id, expected_model
        self._lease_seconds = lease_seconds
        self._token = secrets.token_urlsafe(32)
        self._closed = Event()
        self._lock = Lock()
        self._admissions, self._tickets = {}, {}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(3)
                super().setup()

            def log_message(self, *args):
                pass  # Never log headers, credentials or request metadata.

            def do_POST(self):
                self.connection.settimeout(3)
                try:
                    if (self.path != "/native-code-budget"
                            or not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + owner._token)
                            or self.headers.get("Transfer-Encoding")
                            or self.headers.get("Content-Type") != "application/json"):
                        raise ValueError("Unauthorized budget request")
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_BODY:
                        raise ValueError("Invalid budget body size")
                    value = owner._dispatch(json.loads(self.rfile.read(size)))
                    raw = json.dumps({"ok": True, "value": value}, separators=(",", ":")).encode()
                    code = 200
                except Exception:
                    raw, code = b'{"ok":false,"value":null}', 403
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass

        class BoundedServer(ThreadingHTTPServer):
            daemon_threads = True
            slots = BoundedSemaphore(32)

            def process_request(self, request, client_address):
                if not self.slots.acquire(blocking=False):
                    self.shutdown_request(request)
                    return
                try:
                    super().process_request(request, client_address)
                except Exception:
                    self.slots.release()
                    raise

            def process_request_thread(self, request, client_address):
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    self.slots.release()

        self._http = BoundedServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self._server_thread = Thread(target=self._http.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        self._server_thread.start()
        self._expiry_thread = Thread(target=self._expire, daemon=True)
        self._expiry_thread.start()

    @property
    def environment(self):
        return {PROXY_ENV: json.dumps({"url": f"http://127.0.0.1:{self._http.server_port}/native-code-budget",
            "token": self._token, "run_id": self.run_id, "scenario_id": self.scenario_id})}

    def _active(self):
        if self._closed.is_set():
            raise ValueError("Native Code scope closed")
        with self.budget.lock:
            if not self.budget.active or self.budget.run_id != self.run_id:
                raise ValueError("Native Code run changed")

    def _dispatch(self, request):
        self._active()
        if (not isinstance(request, dict) or set(request) != {"run_id", "scenario_id", "op", "args"}
                or request["run_id"] != self.run_id or request["scenario_id"] != self.scenario_id
                or not isinstance(request["args"], dict)):
            raise ValueError("Native Code owner scope differs")
        op, args = request["op"], request["args"]
        if op == "admit":
            if set(args) != {"model", "prompt_bytes", "startup_bytes", "has_history", "source", "native_thread_id"}:
                raise ValueError("Invalid admission metadata")
            if (args["model"] != self.expected_model or args["source"] != "chatgpt"
                    or type(args["has_history"]) is not bool):
                raise ValueError("Unmetered or rerouted native Code request")
            _integer(args["prompt_bytes"], 64 * 1024 * 1024)
            _integer(args["startup_bytes"], 16 * 1024 * 1024)
            _text(args["native_thread_id"])
            entry = _Admission(monotonic() + self._lease_seconds)
            identity = uuid4().hex
            with self._lock:
                if self._closed.is_set() or len(self._admissions) >= 256:
                    raise ValueError("Native admission capacity exhausted")
                self._admissions[identity] = entry
                worker = Thread(target=self._admit, args=(entry, dict(args)), daemon=True)
                entry.threads.append(worker)
                worker.start()
            return identity
        if op == "admission":
            if set(args) != {"admission_id"}:
                raise ValueError("Invalid admission poll")
            with self._lock:
                entry = self._admissions.get(args["admission_id"])
            if entry is None or entry.expired():
                raise ValueError("Unknown or expired admission")
            with entry.lock:
                entry.expires = monotonic() + self._lease_seconds
                return {"ticket_id": entry.ticket_id} if entry.status == "admitted" else entry.status
        allowed = {"mark_dispatched", "cancelled", "review_requested", "suspend_for_review", "resume_after_review",
                   "review_start", "review_status", "usage", "delta", "finish", "abandon"}
        fields = {"ticket_id"} | ({"usage"} if op == "usage" else {"byte_count"} if op == "delta"
            else {"state"} if op == "finish" else set())
        if op not in allowed or set(args) != fields:
            raise ValueError("Unknown native ticket operation")
        with self._lock:
            entry = self._tickets.get(args["ticket_id"])
        if entry is None or entry.expired():
            raise ValueError("Unknown or expired native ticket")
        with entry.lock:
            entry.expires = monotonic() + self._lease_seconds
            ticket = entry.ticket
            if ticket.closed:
                if op == "finish":
                    return None
                raise ValueError("Native ticket already closed")
            if op == "review_start":
                if entry.review is not None or not ticket.quiescent:
                    raise ValueError("Native review is not quiescent")
                entry.review = "pending"
                worker = Thread(target=self._review, args=(entry,), daemon=True)
                entry.threads.append(worker)
                worker.start()
                return None
            if op == "review_status":
                if entry.review is None:
                    raise ValueError("Native review has not begun")
                return entry.review
            if op == "resume_after_review":
                if entry.review is not True:
                    raise ValueError("Native review has not granted continuation")
                ticket.resume_after_review()
                entry.review = None
                return None
            if op == "usage":
                usage = args["usage"]
                if not isinstance(usage, dict) or set(usage) != {"inputTokens", "outputTokens", "totalTokens"}:
                    raise ValueError("Invalid native usage")
                for value in usage.values():
                    _integer(value, 10**12)
                ticket.usage(usage)
            elif op == "delta":
                ticket.delta_bytes(_integer(args["byte_count"], 16 * 1024 * 1024))
            elif op == "finish":
                state = args["state"]
                if (not isinstance(state, dict) or set(state) != {"status", "thread_id", "turn_id", "tool_count", "error_code"}
                        or state["status"] not in {"completed", "failed", "cancelled"}):
                    raise ValueError("Invalid native terminal metadata")
                for key in ("thread_id", "turn_id", "error_code"):
                    _text(state[key])
                _integer(state["tool_count"], 1_000_000)
                ticket.finish(state)
            elif op == "abandon":
                entry.cancelled.set()
                ticket.abandon()
            else:
                return getattr(ticket, op)()
            return None

    def _admit(self, entry, args):
        ticket = None
        try:
            self._active()
            ticket = self.budget.admit_codegen_metadata(**args, cancel_requested=entry.expired)
            if entry.expired() or self._closed.is_set():
                ticket.abandon()
                return
            identity = uuid4().hex
            with self._lock:
                if self._closed.is_set():
                    entry.cancelled.set()
                else:
                    self._tickets[identity] = entry
            with entry.lock:
                entry.ticket, entry.ticket_id, entry.status = ticket, identity, "admitted"
            if entry.expired():
                ticket.abandon()
        except Exception:
            if ticket is not None:
                ticket.abandon()
            with entry.lock:
                entry.status = "failed"

    def _review(self, entry):
        value = False
        try:
            value = entry.ticket.wait_for_review(cancel_requested=entry.expired)
        finally:
            with entry.lock:
                entry.review = bool(value)

    def _expire(self):
        while not self._closed.wait(.25):
            with self._lock:
                entries = list(self._admissions.values())
            for entry in entries:
                if entry.expired():
                    entry.cancelled.set()
                    with entry.lock:
                        ticket = entry.ticket
                        if ticket is not None:
                            ticket.abandon()

    def close(self):
        self._closed.set()
        with self._lock:
            entries = list(self._admissions.values())
        for entry in entries:
            entry.cancelled.set()
        self._http.shutdown()
        self._http.server_close()
        self._server_thread.join(timeout=3)
        self._expiry_thread.join(timeout=3)
        for entry in entries:
            for worker in entry.threads:
                worker.join(timeout=3)
                if worker.is_alive():
                    raise RuntimeError("Native budget callback did not stop")
            with entry.lock:
                if entry.ticket is not None:
                    entry.ticket.abandon()
