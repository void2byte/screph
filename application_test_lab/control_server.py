"""Named agent commands for the same controller used by the visible panel."""

import os
from pathlib import Path
from uuid import uuid4

from .contracts import PROTOCOL_VERSION, SESSION_HELLO_FORMAT
from .plans import PROFILE_IDS, RunPlan
from .reports import write_document
from .transport import LocalCommandServer


class TestLabControlServer(LocalCommandServer):
    def __init__(self, controller, *, descriptor_path: Path, is_busy=None, parent=None):
        super().__init__(server_name=f"screph-lab-control-{uuid4().hex}", parent=parent or controller)
        self.controller = controller
        self.is_busy = is_busy
        self.descriptor_path = Path(descriptor_path)
        self._live_requests = {}
        self._live_response_connected = False
        controller.event_received.connect(self._send_event)
        controller.state_changed.connect(self._send_state)

    def listen(self) -> None:
        super().listen()
        write_document(self.descriptor_path, {
            "format": "screph.test-lab-control.v1", "protocol_version": PROTOCOL_VERSION,
            "server_name": self.server_name, "pid": os.getpid(),
        })

    def close(self) -> None:
        super().close()
        self.descriptor_path.unlink(missing_ok=True)

    def hello_document(self) -> dict:
        return {"type": "hello", "format": SESSION_HELLO_FORMAT, "server_name": self.server_name, "role": "test-lab-control"}

    def _send_event(self, event: dict) -> None:
        self._send({"type": "event", **event})

    def _send_state(self, state: str, message: str) -> None:
        self._send_event({"event": "session_state", "state": state, "message": message})

    def _dispatch(self, document: dict) -> None:
        request_id, command = document.get("request_id"), document.get("command")
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("A request ID is required")
        if command == "ping":
            result = {"role": "test-lab-control"}
        elif command == "catalog":
            result = {**self.controller.catalog(), "profiles": list(PROFILE_IDS)}
        elif command == "status":
            result = self.controller.snapshot()
        elif command == "report":
            result = {"report": self.controller.report, "path": str(self.controller.report_path or "")}
        elif command == "verification-log":
            result = self.controller.verification_log.read(document.get("after_sequence", 0))
        elif command == "run":
            plan = RunPlan.from_document(document.get("plan"))
            self.controller.run(plan)
            result = {"accepted": True, "plan": plan.to_document()}
        elif command == "cancel":
            self.controller.cancel()
            result = {"cancel_requested": True}
        elif command == "approve-reviewed-code":
            from .journeys.explorer_items_review import REVIEW_FIELDS
            review = document.get("review")
            if (not isinstance(review, dict) or set(review) != REVIEW_FIELDS
                    or any(not isinstance(value, str) or not value or len(value) > 160 for value in review.values())):
                raise ValueError("Code review requires exact task/action/step IDs and source/contract digests")
            if not self._live_response_connected:
                self.controller.session.client.response_received.connect(self._live_response)
                self._live_response_connected = True
            live_request_id = self.controller.approve_reviewed_code(review)
            self._live_requests[live_request_id] = request_id
            return
        elif command == "thread-snapshot":
            if not self._live_response_connected:
                self.controller.session.client.response_received.connect(self._live_response)
                self._live_response_connected = True
            live_request_id = self.controller.thread_snapshot()
            self._live_requests[live_request_id] = request_id
            return
        elif command == "launch":
            self.controller.launch()
            result = {"launch_requested": True}
        elif command == "shutdown":
            self.controller.shutdown()
            result = {"shutdown_requested": True}
        elif command == "close":
            if self.controller.is_running or self.controller.session.is_process_running:
                raise RuntimeError("Shut down the managed Screph process before closing the lab")
            if self.is_busy is not None and self.is_busy():
                raise RuntimeError("Wait for the Test Lab video export to finish before closing the lab")
            from PySide6.QtCore import QCoreApplication, QTimer
            result = {"closing": True}
            QTimer.singleShot(0, QCoreApplication.instance().quit)
        else:
            raise ValueError(f"Unsupported Test Lab control command: {command}")
        self._respond(request_id, result)

    def _live_response(self, response):
        request_id = self._live_requests.pop(response.get("request_id"), None)
        if request_id is not None:
            self._respond(request_id, response.get("result") or {})
