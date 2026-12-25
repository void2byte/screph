"""Bounded, asynchronous Windows UIA observation for recorded input events."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import time
import uuid

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .command import windows_ui_command


class WindowsUiObserver(QObject):
    """One helper and at most one in-flight observation; no backlog of stale UI.

    All callbacks run on the owning Qt thread. Returned evidence dictionaries
    are completed on that same thread and are frozen by close before export.
    A hung provider is killed, never awaited by the capture/UI thread.
    """

    observation_ready = Signal(str, object)

    def __init__(self, parent=None, *, command_factory=windows_ui_command):
        super().__init__(parent)
        self._command_factory = command_factory
        self._process = None
        self._buffer = bytearray()
        self._pending: dict | None = None
        self._pending_started = 0.0
        self._state = "disabled"
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)

    @property
    def state(self) -> str:
        return self._state

    def start(self) -> None:
        self.close()
        self._buffer.clear()
        try:
            program, arguments = self._command_factory()
        except OSError:
            self._state = "unavailable"
            return
        process = QProcess(self)
        self._process = process
        self._state = "starting"
        process.readyReadStandardOutput.connect(lambda: self._read(process))
        # Drain stderr, but never retain UI/provider text in diagnostics.
        process.readyReadStandardError.connect(process.readAllStandardError)
        process.errorOccurred.connect(lambda _error: self._failed(process))
        process.finished.connect(lambda *_args: self._finished(process))
        self._timer.start(5000)
        process.start(program, arguments)

    def observe(
        self, event: dict, region: tuple[int, int, int, int] | None,
        *, expected_window: dict | None = None,
    ) -> dict:
        evidence = {
            "schema": "screph.windows-ui-observation.v1",
            "source_event_id": str(event["event_id"]),
            "event_time_ms": int(event["time_ms"]),
            "requested_at_utc": datetime.now(timezone.utc).isoformat(),
            "coordinate_space": "screen_physical_px",
            "status": "unavailable",
            "reason": self._state,
        }
        mode = "point" if str(event["type"]).startswith("mouse_") else "focus"
        evidence["target_mode"] = mode
        if region is None:
            evidence["reason"] = "capture_scope_unavailable"
            return evidence
        evidence["capture_region"] = list(region)
        if expected_window is not None:
            evidence["expected_window"] = dict(expected_window)
        if mode == "point":
            x, y = event.get("x"), event.get("y")
            if x is None or y is None or not (
                region[0] <= x < region[0] + region[2]
                and region[1] <= y < region[1] + region[3]
            ):
                evidence["reason"] = "outside_capture_region"
                return evidence
        if self._pending is not None:
            evidence["reason"] = "busy"
            return evidence
        if self._state != "ready" or self._process is None:
            return evidence
        evidence["status"] = "pending"
        evidence.pop("reason")
        evidence["request_id"] = uuid.uuid4().hex
        self._pending = evidence
        self._pending_started = time.monotonic()
        request = {"request_id": evidence["request_id"], "mode": mode,
                   "x": event.get("x"), "y": event.get("y"), "region": region,
                   "expected_window": expected_window}
        payload = (json.dumps(request) + "\n").encode("utf-8")
        self._timer.start(1500)
        if self._process.write(payload) != len(payload):
            self._abort("write_failed")
        return evidence

    def close(self) -> None:
        self._abort("cancelled")
        self._state = "disabled"

    def _complete(self, result: dict) -> None:
        evidence, self._pending = self._pending, None
        if evidence is None:
            return
        self._timer.stop()
        evidence.update(result)
        evidence["request_elapsed_ms"] = round((time.monotonic() - self._pending_started) * 1000)
        self.observation_ready.emit(evidence["source_event_id"], evidence)

    def _abort(self, reason: str) -> None:
        self._timer.stop()
        self._state = reason
        process, self._process = self._process, None
        self._complete({"status": "unavailable", "reason": reason})
        if process is not None:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
            else:
                process.deleteLater()

    def _timeout(self) -> None:
        self._abort("timeout")

    def _failed(self, process) -> None:
        if process is self._process:
            self._abort("helper_failed")

    def _finished(self, process) -> None:
        if process is self._process:
            self._abort("helper_stopped")
        process.deleteLater()

    def _read(self, process) -> None:
        data = bytes(process.readAllStandardOutput())
        if process is not self._process:
            return
        self._buffer.extend(data)
        if len(self._buffer) > 65536:
            self._abort("invalid_response")
            return
        while b"\n" in self._buffer:
            line, _, rest = self._buffer.partition(b"\n")
            self._buffer = bytearray(rest)
            try:
                message = json.loads(line)
                if message.get("kind") == "ready" and self._state == "starting":
                    self._timer.stop()
                    self._state = "ready"
                elif message.get("kind") == "unavailable" and self._state == "starting":
                    self._abort("uia_initialization_failed")
                    return
                elif message.get("kind") == "result" and self._pending is not None:
                    if message.get("request_id") != self._pending["request_id"]:
                        raise ValueError("Mismatched observation")
                    if message.get("status") not in {"ok", "protected", "unavailable"}:
                        raise ValueError("Invalid observation status")
                    message.pop("kind")
                    self._complete(message)
                else:
                    raise ValueError("Unexpected UIA message")
            except (ValueError, TypeError, AttributeError):
                self._abort("invalid_response")
                return
