"""Loopback-only support fixture: real HTTP, explicit synthetic server receipts."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
from uuid import uuid4

from feedback.submission import SUPPORTED_POLICIES, validate_wire


class GuestSettings:
    """Ephemeral guest identity; never borrow the application's account or token."""
    def __init__(self, guest_token):
        self.values = {"auth.guest_support.guest_token": guest_token}

    def get_setting(self, key, default=None, **_):
        return self.values.get(key, default)

    def set_setting(self, key, value, **_):
        self.values[key] = value
        return True


class FeedbackHTTPFixture:
    def __init__(self, *, dropped_replies=1):
        self.lock = threading.Lock()
        self.counts = {"fetch": 0, "post": 0, "accepted": 0, "replayed": 0, "rejected": 0}
        self.receipts = {}
        self.messages = []
        self.guest_token = uuid4().hex
        self.dropped_replies = dropped_replies
        self.scope = "test-lab-controlled-" + uuid4().hex
        self.support = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
                        "context_schemas": ["feedback-context.v1", "feedback-context.v2", "feedback-context.v3"],
                        "max_observations": 16, "max_context_bytes": 131072, "media": False,
                        "policy_revision": "metadata.v6", "supported_policy_revisions": list(SUPPORTED_POLICIES),
                        "recipient_scope": self.scope}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05},
                                       name="feedback-test-loopback", daemon=True)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread.start()

    def _thread_document(self):
        with self.lock:
            messages = list(self.messages)
        return {"id": 1, "mode": "guest", "status": "open", "messages": messages, "context_support": self.support}

    def _handler(self):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def log_message(self, *_):
                pass

            def reply(self, status, body):
                data = json.dumps(body, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def allowed(self):
                return (self.client_address[0] == "127.0.0.1"
                        and self.headers.get("X-Guest-Chat-Key") == fixture.guest_token
                        and not self.headers.get("Authorization"))

            def do_GET(self):
                if not self.allowed() or self.path != "/api/user_management/guest/support-chat/":
                    return self.reply(403, {"error": "Only the controlled guest fixture is available"})
                with fixture.lock:
                    fixture.counts["fetch"] += 1
                self.reply(200, fixture._thread_document())

            def do_POST(self):
                if not self.allowed() or self.path != "/api/user_management/guest/support-chat/context-submissions/":
                    return self.reply(403, {"error": "Only controlled context submissions are available"})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 160 * 1024:
                        raise ValueError("Invalid fixture request size")
                    wire = json.loads(self.rfile.read(length))
                    validate_wire(wire, fixture.support)
                    key, digest = wire["idempotency_key"], wire["sha256"]
                    with fixture.lock:
                        fixture.counts["post"] += 1
                        previous = fixture.receipts.get(key)
                        if previous is not None and previous["sha256"] != digest:
                            raise ValueError("Idempotency key conflict")
                        if previous is None:
                            previous = {"schema": "feedback-receipt.v1", "key": key, "sha256": digest,
                                        "recipient_scope": fixture.scope, "status": "accepted",
                                        "thread_id": 1, "message_id": len(fixture.receipts) + 1}
                            fixture.receipts[key] = previous
                            fixture.messages.append({"id": previous["message_id"], "author_role": "user",
                                "body": wire["body"], "context_summary": {
                                    "schema": wire["context"]["schema"],
                                    "observation_count": len(wire["context"]["observations"])}})
                            fixture.counts["accepted"] += 1
                        else:
                            fixture.counts["replayed"] += 1
                        drop = fixture.dropped_replies > 0
                        fixture.dropped_replies -= drop
                    if drop:
                        # Simulate acceptance followed by a lost reply, not a fake UI failure.
                        self.connection.shutdown(socket.SHUT_RDWR)
                        self.connection.close()
                        self.close_connection = True
                        return
                    self.reply(200, {"receipt": previous, "thread": fixture._thread_document()})
                except (ValueError, TypeError, KeyError, OSError):
                    with fixture.lock:
                        fixture.counts["rejected"] += 1
                    self.reply(400, {"error": "Controlled fixture rejected the request"})

        return Handler

    def evidence(self):
        with self.lock:
            return {"transport": "real-support-helper-ipc-and-loopback-http",
                    "receipt_source": "controlled-test-fixture", "production_server_qualified": False,
                    "counts": dict(self.counts), "receipts": list(self.receipts.values())}

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
        if self.thread.is_alive():
            raise RuntimeError("Feedback loopback fixture did not stop")
