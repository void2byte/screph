"""Application-owned, bounded contained-process lane for camera/URL acquisition."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot

from screph_process.pipe_transport import BoundedProcessTransport
from ui_common.application_shutdown import application_shutdown_barrier

from screph_capture.live_protocol import LiveFrame, MAX_COMMAND_BYTES, MAX_FRAME_BYTES, MAX_HEADER_BYTES, decode_message


@dataclass(frozen=True)
class LiveDeadlines:
    open_ms: int = 30000
    read_ms: int = 10000
    stop_ms: int = 750
    reap_ms: int = 2000


def worker_command():
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, "--internal-live-capture-worker"]
    return [sys.executable, "-u", "-m", "screen_selector.capture.application.live_worker"]


class _LiveRegistry(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.hosts = set()
        self.quitting = False
        self._shutdown_barrier = application_shutdown_barrier()
        app.aboutToQuit.connect(self._emergency_stop)

    def retain(self, host):
        self._shutdown_barrier.retain(
            self, request_stop=self._begin_shutdown, is_stopped=lambda: not self.hosts)
        self.hosts.add(host)

    @Slot()
    def _begin_shutdown(self):
        self.quitting = True
        for host in tuple(self.hosts):
            host.close()

    def released(self, host):
        self.hosts.discard(host)
        if not self.hosts:
            self._shutdown_barrier.forget(self)

    @Slot()
    def _emergency_stop(self):
        self.quitting = True
        for host in tuple(self.hosts):
            host._kill()


def _registry():
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Live process owner requires Qt application")
    if not hasattr(app, "_capture_live_registry"):
        app._capture_live_registry = _LiveRegistry(app)
    return app._capture_live_registry


class LiveCaptureProcess(QObject):
    state_changed = Signal()
    settled = Signal()

    def __init__(self, *, command_factory=worker_command, deadlines=LiveDeadlines()):
        registry = _registry()
        super().__init__(registry)
        self._registry = registry
        self._command_factory = command_factory
        self.deadlines = deadlines
        self._process = None
        self._request = self._desired = None
        self._activated = False
        self._buffer = bytearray()
        self._latest = None
        self._awaiting = ""
        self._deadline = 0.0
        self._stopping = self._killed = self._closed = False
        self._error = ""
        self._phase = "idle"
        self._native_phase = "idle"
        self._last_exit_code = None
        self._cleanup_error = ""
        self._transport_cleanup = None
        self._sequence = 0
        self._stderr_bytes = 0
        self._frames_received = self._frames_discarded = 0
        self._max_buffer = self._processes_started = 0
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._tick)

    def snapshot(self):
        return {"phase": self._phase, "native_phase": self._native_phase,
                "cleanup_error": self._cleanup_error,
                "transport_cleanup": self._process.snapshot()["cleanup"] if self._process else self._transport_cleanup,
                "last_exit_code": self._last_exit_code, "error": self._error, "closed": self._closed,
                "pid": self._process.snapshot()["pid"] if self._process else 0,
                "generation": self._desired.generation if self._desired else None,
                "source_identity": self._desired.identity if self._desired else "",
                "native_generation": self._request.generation if self._request else None,
                "contained": bool(self._process and self._process.snapshot()["contained"]),
                "pending": int(self._desired is not None and self._desired != self._request),
                "process_count": int(self._process is not None),
                "awaiting": self._awaiting, "latest_count": int(self._latest is not None),
                "frames_received": self._frames_received, "discarded": self._frames_discarded,
                "max_buffer_bytes": self._max_buffer, "stderr_bytes": self._stderr_bytes,
                "processes_started": self._processes_started, "forced_stop": self._killed}

    def start(self, request):
        if self._closed or self._registry.quitting or self._phase == "shutdown_blocked":
            raise RuntimeError("Live source owner is closed or shutdown is blocked")
        self._registry.retain(self)
        self._desired = request
        self._latest = None
        self._error = ""
        if self._process is not None:
            self._begin_stop()
        self._timer.start()
        # Defer launch so the caller can publish the matching generation first.

    def stop(self):
        self._desired = None
        self._latest = None
        if self._process is not None:
            self._begin_stop()
        else:
            self._settle()

    @Slot()
    def close(self):
        self._closed = True
        self.stop()

    def _begin_stop(self):
        if self._stopping:
            return
        self._stopping = True
        self._latest = None
        self._deadline = time.monotonic() + self.deadlines.stop_ms / 1000
        self._phase = "stopping"
        if self._activated:
            try:
                self._send({"command": "stop"})
            except RuntimeError:
                self._cleanup_error = "live_stop_command_failed"
        self._timer.start()

    def _send(self, command):
        data = json.dumps(command, separators=(",", ":")).encode("utf-8") + b"\n"
        self._process.send(data)

    def request_frame(self):
        if (self._process is None or self._stopping or self._awaiting or self._latest is not None
                or self._desired != self._request or self._phase != "ready"):
            return
        self._awaiting = "read"
        self._deadline = time.monotonic() + self.deadlines.read_ms / 1000
        try:
            self._send({"command": "read"})
        except Exception:
            self._fail("live_command_failed")

    def take_latest(self):
        result, self._latest = self._latest, None
        if result is not None and (self._desired is None or result.generation != self._desired.generation):
            self._frames_discarded += 1
            return None
        return result

    @Slot()
    def _tick(self):
        if self._process is None:
            if self._desired is not None:
                self._launch()
            else:
                self._settle()
            return
        state = self._process.snapshot()
        if state["running"] and not self._activated:
            self._activated = True
            self._started()
        data, stderr_bytes = self._process.drain()
        self._stderr_bytes += stderr_bytes
        if data:
            self._read_output(data)
        if not state["thread_alive"]:
            self._finished(state)
            return
        if state["error"] and not self._stopping:
            self._fail(state["error"])
        if self._deadline and time.monotonic() >= self._deadline:
            if self._stopping:
                if not self._killed:
                    self._kill()
                else:
                    self._phase = "shutdown_blocked"
                    self._error = "live_process_exit_unconfirmed"
                    self._deadline = 0
                    self.state_changed.emit()
            else:
                self._fail("live_" + (self._awaiting or "operation") + "_timeout")

    def _launch(self):
        if sum(host._process is not None for host in self._registry.hosts) >= 2:
            self._fail("live_process_capacity_exceeded")
            return
        try:
            self._process = BoundedProcessTransport(
                self._command_factory(), max_command_bytes=MAX_COMMAND_BYTES,
                max_stdout_bytes=MAX_FRAME_BYTES + MAX_HEADER_BYTES + 4,
                cwd=str(Path(__file__).resolve().parents[3]),
            )
            self._request = self._desired
            self._sequence = 0
            self._cleanup_error = ""
            self._transport_cleanup = None
            self._buffer.clear()
            self._stopping = self._killed = self._activated = False
            self._phase = "opening"
            self._awaiting = "open"
            self._deadline = time.monotonic() + self.deadlines.open_ms / 1000
            self._processes_started += 1
            self._process.start()
        except Exception:
            self._fail("live_process_start_failed")
            if self._process is not None and not self._process.snapshot()["thread_alive"]:
                self._finished(self._process.snapshot())

    def _started(self):
        try:
            if self._stopping:
                self._send({"command": "stop"})
            else:
                self._send({"command": "open", "source": self._request.to_dict()})
        except Exception:
            self._fail("live_command_failed")
            self._kill()

    def _read_output(self, data):
        self._buffer.extend(data)
        self._max_buffer = max(self._max_buffer, len(self._buffer))
        try:
            if len(self._buffer) > MAX_FRAME_BYTES + MAX_HEADER_BYTES + 4:
                raise ValueError("Live IPC buffer exceeded its bound")
            while (message := decode_message(self._buffer)) is not None:
                header, pixels = message
                if header.get("kind") == "phase" and self._request is not None:
                    if header.get("generation") == self._request.generation:
                        self._native_phase = str(header.get("stage"))
                    continue
                if self._stopping or self._desired != self._request:
                    if header.get("kind") == "error":
                        self._cleanup_error = str(header.get("code") or "live_worker_failed")
                    self._frames_discarded += header.get("kind") == "frame"
                    continue
                if (header.get("generation") != self._request.generation
                        or header.get("source_identity") != self._request.identity):
                    self._frames_discarded += 1
                    continue
                kind = header.get("kind")
                if kind == "opened" and self._awaiting == "open":
                    self._awaiting = ""
                    self._deadline = 0
                    self._phase = "ready"
                    self.request_frame()
                elif kind == "frame" and self._awaiting == "read":
                    frame = LiveFrame.from_message(header, pixels)
                    if frame.sequence <= self._sequence:
                        raise ValueError("Out-of-order live frame")
                    self._sequence = frame.sequence
                    self._frames_received += 1
                    self._latest = frame
                    self._awaiting = ""
                    self._deadline = 0
                elif kind == "error":
                    self._fail(str(header.get("code") or "live_worker_failed"))
                else:
                    raise ValueError("Unexpected live worker response")
        except Exception:
            self._buffer.clear()
            self._fail("live_protocol_failed")

    def _fail(self, code):
        if self._error:
            return
        self._error = code
        self._latest = None
        if self._process is not None:
            self._begin_stop()
        # Preserve desired identity for the controller to correlate the error.
        failed_request = self._desired
        self.state_changed.emit()
        if self._desired is failed_request:
            self._desired = None
        if self._process is None:
            self._settle()

    def _kill(self):
        if self._process is None:
            return
        if self._phase == "shutdown_blocked" and not self._process.snapshot()["thread_alive"]:
            return  # A recorded failed teardown is not retried by app shutdown.
        self._killed = True
        self._phase = "killing"
        try:
            self._process.kill()  # Platform-owned force request, never QThread.terminate().
        except OSError:
            self._cleanup_error = "live_process_termination_failed"
        self._deadline = time.monotonic() + self.deadlines.reap_ms / 1000

    def _finished(self, state):
        if self._process is None or state["thread_alive"]:
            return
        receipt = state["cleanup"]
        if receipt is None or not receipt["complete"]:
            self._block_transport_cleanup(state)
            return
        self._transport_cleanup = receipt
        if not self._stopping:
            self._fail(state["error"] or "live_process_exited")
        self._process = None
        self._last_exit_code = int(receipt["exit_code"])
        self._request = None
        self._awaiting = ""
        self._buffer.clear()
        if self._desired is None:
            self._settle()
        # Replacement starts only after process exit AND the I/O thread has returned.

    def _block_transport_cleanup(self, state):
        """A dead I/O thread is not an acknowledgement of resource release."""
        changed = self._phase != "shutdown_blocked"
        self._phase = "shutdown_blocked"
        self._stopping = True
        self._desired = self._latest = None
        self._deadline = 0
        self._awaiting = ""
        self._buffer.clear()
        self._transport_cleanup = state["cleanup"]
        self._last_exit_code = state["exit_code"]
        self._error = "live_transport_cleanup_failed"
        self._cleanup_error = "; ".join(state["cleanup_errors"]) or "live_transport_cleanup_unconfirmed"
        self._timer.stop()  # No repeated cleanup attempt or automatic replacement.
        if changed:
            self.state_changed.emit()
        # Registry + transport retain root/pipes/containment references, even on close.

    def _settle(self):
        self._timer.stop()
        self._phase = "idle"
        self._registry.released(self)
        self.settled.emit()
        if self._closed:
            self.deleteLater()
