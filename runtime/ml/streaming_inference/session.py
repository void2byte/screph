"""Inert owner of one contained inference target and its frame-buffer lease."""
from __future__ import annotations

import json
import math
import mmap
import os
import re
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path

from screph_process.platform_support import current_platform
from screph_process.pipe_transport import BoundedProcessTransport
from runtime.sources import SourceFrame

from .contracts import (
    STREAMING_INFERENCE_PROTOCOL_VERSION,
    ImageModelRuntimeConfig,
    ModelFramePrediction,
    StreamingInferenceCancelledError,
    StreamingInferenceContractError,
    StreamingInferenceWorkerError,
    frame_ref_to_document,
)

MAX_WORKER_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_WORKER_COMMAND_BYTES = 128 * 1024
MAX_WORKER_STDERR_BYTES = 64 * 1024
_IO_INTERVAL = .02
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def _reason(value):
    if type(value) is not str or _REASON.fullmatch(value) is None:
        raise ValueError("stop reason must be a bounded ASCII token")
    return value


def _timeout(value, name, *, maximum=3600):
    if type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError(name + " must be finite, positive and bounded")
    return float(value)


class PersistentStreamingInferenceSession:
    """Publish this owner before calling open/infer/close on a preview worker.

    Construction acquires no process, thread, temporary directory or mmap.
    The command worker serializes protocol operations; stop requests only set
    an event. A failed cleanup retains the original transport and buffer for
    an explicit later close. No GUI method waits for a command/native lock.
    """

    def __init__(self, config: ImageModelRuntimeConfig, *, frame_capacity: int,
                 python_executable: str | Path, startup_timeout: float = 180.0,
                 inference_timeout: float = 180.0, close_timeout: float = 12.0,
                 transport_factory=None):
        if not isinstance(config, ImageModelRuntimeConfig):
            raise TypeError("config must be an ImageModelRuntimeConfig")
        if type(frame_capacity) is not int or frame_capacity < 4:
            raise ValueError("frame_capacity must be a positive integer")
        self._config = config
        self._python_executable = Path(python_executable).expanduser().absolute()
        self._python_executable.stat()
        if not self._python_executable.is_file():
            raise ValueError("python_executable must be an existing file")
        self._frame_capacity = frame_capacity
        self._startup_timeout = _timeout(startup_timeout, "startup_timeout")
        self._inference_timeout = _timeout(inference_timeout, "inference_timeout")
        self._close_timeout = _timeout(close_timeout, "close_timeout", maximum=30)
        self._transport_factory = transport_factory or BoundedProcessTransport
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._stop_reason = ""
        self._opening = False
        self._opened = False
        self._closing = False
        self._closed = False
        self._terminal_receipt = False
        self._cleanup_error_code = ""
        self._error_code = ""
        self._stop_ack_reason = None
        self._transport = None
        self._temporary = self._buffer_file = self._buffer = None
        self._buffer_path = None
        self._stdout = bytearray()
        self._response_pending = False
        self._expected_event = None
        self._expected_frame_ref = None
        self._model_id = self._task_ref = self._device = ""

    @property
    def model_id(self):
        return self._model_id

    @property
    def task_ref(self):
        return self._task_ref

    @property
    def device(self):
        return self._device

    @property
    def cleanup_complete(self):
        with self._state_lock:
            return self._closed is True

    @property
    def terminal_receipt(self):
        with self._state_lock:
            return self._terminal_receipt is True

    @property
    def cleanup_error_code(self):
        with self._state_lock:
            return self._cleanup_error_code

    @property
    def error_code(self):
        with self._state_lock:
            return self._error_code

    @property
    def cancelled(self):
        return self._stop_requested.is_set()

    def request_stop(self, reason):
        normalized = _reason(reason)
        with self._state_lock:
            if not self._stop_reason:
                self._stop_reason = normalized
        self._stop_requested.set()

    def open(self):
        with self._lock:
            with self._state_lock:
                if self._opening or self._opened or self._closing or self._closed:
                    raise StreamingInferenceWorkerError("session cannot be reopened", code="streaming_session_closed")
                self._opening = True
            if self.cancelled:
                raise StreamingInferenceCancelledError()
            if current_platform() not in {"windows", "linux"}:
                raise self._failure("streaming_unsupported_platform", "inference process containment is unsupported")
            deadline = time.monotonic() + self._startup_timeout
            try:
                self._temporary = tempfile.TemporaryDirectory(prefix="screph-runtime-inference-")
                self._buffer_path = Path(self._temporary.name) / "frame.bgra"
                self._buffer_file = self._buffer_path.open("w+b", buffering=0)
                self._buffer_file.truncate(self._frame_capacity)
                self._buffer = mmap.mmap(self._buffer_file.fileno(), self._frame_capacity, access=mmap.ACCESS_WRITE)
                token = uuid.uuid4().hex
                command = (str(self._python_executable), "-m", "runtime.ml.streaming_inference.worker",
                           "--activation-token", token)
                environment = dict(os.environ)
                environment["PYTHONUNBUFFERED"] = "1"
                self._transport = self._transport_factory(
                    command, cwd=str(Path(__file__).resolve().parents[3]), env=environment,
                    containment="process_tree", max_command_bytes=MAX_WORKER_COMMAND_BYTES,
                    max_stdout_bytes=MAX_WORKER_RESPONSE_BYTES + 1, max_stderr_bytes=MAX_WORKER_STDERR_BYTES)
                self._transport.start()
                self._send_bytes((token + "\n").encode("ascii"), deadline)
                self._response_pending = True
                self._expected_event = "hello"
                hello = self._read_response(deadline)
                if set(hello) != {"event", "protocol_version"} or hello["event"] != "hello":
                    raise self._failure("streaming_protocol_error", "worker hello response is unsupported")
                self._send_document({"event": "load", "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                                     "configuration": self._config.to_document(),
                                     "frame_buffer_path": str(self._buffer_path.resolve()),
                                     "frame_capacity": self._frame_capacity}, deadline)
                ready = self._read_response(deadline)
                if not self._ready_matches(ready):
                    raise self._failure("streaming_protocol_error", "worker ready identity is unsupported")
                self._model_id, self._task_ref, self._device = ready["model_id"], ready["task_ref"], ready["device"]
                if self.cancelled:
                    raise StreamingInferenceCancelledError()
                with self._state_lock:
                    self._opened = True
            except StreamingInferenceWorkerError:
                raise
            except Exception as exc:
                raise self._failure("streaming_worker_failed", "worker startup failed: " + type(exc).__name__) from exc

    def infer(self, frame: SourceFrame):
        if not isinstance(frame, SourceFrame):
            raise TypeError("frame must be a SourceFrame")
        frame_bytes = len(frame.pixels)
        if (frame.pixel_format != "bgra8" or frame.stride != frame.width * 4
                or frame_bytes != frame.stride * frame.height or frame_bytes > self._frame_capacity):
            raise StreamingInferenceContractError("worker requires a capacity-matched compact bgra8 frame")
        with self._lock:
            if not self._opened or self._closing or self._closed:
                raise StreamingInferenceWorkerError("session is not open", code="streaming_session_not_open")
            self._observe_transport()
            if self.cancelled:
                raise StreamingInferenceCancelledError()
            self._buffer.seek(0)
            self._buffer.write(frame.pixels)
            self._buffer.flush()
            self._expected_frame_ref = frame.frame_ref
            deadline = time.monotonic() + self._inference_timeout
            self._send_document({"event": "infer", "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                                 "frame_ref": frame_ref_to_document(frame.frame_ref), "frame_bytes": frame_bytes,
                                 "width": frame.width, "height": frame.height, "stride": frame.stride,
                                 "pixel_format": frame.pixel_format}, deadline)
            response = self._read_response(deadline)
            if (set(response) != {"event", "protocol_version", "prediction"}
                    or response.get("event") != "prediction" or not isinstance(response["prediction"], Mapping)):
                raise self._failure("streaming_protocol_error", "worker inference response is unsupported")
            try:
                prediction = ModelFramePrediction.from_document(response["prediction"])
            except Exception as exc:
                raise self._failure("streaming_protocol_error", "worker prediction is malformed") from exc
            if (prediction.frame_ref != frame.frame_ref or prediction.model_id != self._model_id
                    or prediction.task_ref != self._task_ref or prediction.device != self._device
                    or prediction.model_manifest_digest != self._config.model_manifest_digest):
                raise self._failure("streaming_protocol_error", "worker prediction identity differs from the frame/model")
            if self.cancelled:
                raise StreamingInferenceCancelledError()
            return prediction

    def close(self, reason):
        normalized = _reason(reason)
        deadline = time.monotonic() + self._close_timeout
        if not self._lock.acquire(timeout=self._close_timeout):
            self._kill_transport()
            raise self._cleanup_failure("streaming_cleanup_deadline")
        try:
            if self.cleanup_complete:
                return
            retry = self._closing
            with self._state_lock:
                self._closing = True
                self._cleanup_error_code = ""
            failure = None
            if (self._opened and not self._response_pending and not self.error_code
                    and self._stop_ack_reason is None):
                try:
                    stop_deadline = min(deadline, time.monotonic() + 2.0)
                    self._send_document({"event": "stop", "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
                                         "reason": normalized}, stop_deadline, cancellable=False)
                    response = self._read_response(stop_deadline, cancellable=False)
                    if (set(response) != {"event", "protocol_version", "reason"}
                            or response.get("event") != "stopped" or response.get("reason") != normalized):
                        raise self._failure("streaming_protocol_error", "stop reply does not match its exact reason")
                    self._stop_ack_reason = normalized
                except StreamingInferenceWorkerError as exc:
                    failure = exc
            if self._stop_ack_reason is None:
                self._kill_transport()
            snapshot = self._finish_transport(deadline, retry=retry)
            self._release_buffer()
            target_code = snapshot.get("target_exit_code") if snapshot is not None else None
            if self._stop_ack_reason is not None and target_code != 0:
                failure = self._failure("streaming_target_exited", "graceful worker target did not exit with code zero")
            with self._state_lock:
                self._closed = True
                self._terminal_receipt = self._stop_ack_reason is not None and target_code == 0 and not self._error_code
                self._cleanup_error_code = ""
            if failure is not None:
                raise failure
            if self.error_code:
                raise StreamingInferenceWorkerError("streaming worker failed before cleanup completed", code=self.error_code)
        finally:
            self._lock.release()

    def _failure(self, code, message):
        with self._state_lock:
            if not self._error_code:
                self._error_code = code
        return StreamingInferenceWorkerError(message, code=code)

    def _cleanup_failure(self, code):
        with self._state_lock:
            self._cleanup_error_code = code
        return StreamingInferenceWorkerError("streaming inference cleanup is incomplete", code=code)

    def _ready_matches(self, document):
        return (set(document) == {"event", "protocol_version", "model_id", "task_ref", "device"}
                and document.get("event") == "ready"
                and all(type(document.get(key)) is str and 0 < len(document[key]) <= 256
                        for key in ("model_id", "task_ref", "device"))
                and document["device"] == self._config.device)

    def _send_bytes(self, payload, deadline, *, cancellable=True):
        self._observe_transport()
        if self._stdout:
            raise self._failure("streaming_protocol_error", "worker sent an unsolicited response")
        if cancellable and self.cancelled:
            raise StreamingInferenceCancelledError()
        if time.monotonic() >= deadline:
            raise self._failure("streaming_response_timeout", "worker command deadline expired")
        try:
            self._transport.send(payload)
        except Exception as exc:
            raise self._failure("streaming_transport_failed", "worker command could not be queued") from exc

    def _send_document(self, document, deadline, *, cancellable=True):
        payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(payload) > MAX_WORKER_COMMAND_BYTES:
            raise self._failure("streaming_protocol_error", "worker command exceeds its byte bound")
        self._send_bytes(payload, deadline, cancellable=cancellable)
        self._response_pending = True
        self._expected_event = {"load": "ready", "infer": "prediction", "stop": "stopped"}[document["event"]]

    def _observe_transport(self, *, allow_exit=False):
        if self._transport is None:
            return None
        data, _stderr_count = self._transport.drain()
        if len(self._stdout) + len(data) > MAX_WORKER_RESPONSE_BYTES:
            raise self._failure("streaming_protocol_error", "worker response exceeds its byte bound")
        self._stdout.extend(data)
        state = self._transport.snapshot()
        if state.get("error"):
            raise self._failure("streaming_transport_failed", "worker transport failed: " + str(state["error"]))
        if self._target_status_failed(state):
            raise self._failure("streaming_target_status_error", "worker target status or receipt is unconfirmed")
        # Exit and final stdout can arrive together. Consume the admitted reply
        # first; neither guardian poll nor pipe EOF supplies target exit proof.
        if not allow_exit and not self._stdout and state.get("target_exit_code") is not None:
            raise self._failure("streaming_target_exited", "worker target exited before its response")
        return state

    def _target_status_failed(self, state):
        code = state.get("target_exit_code")
        if code is not None and type(code) is not int:
            return True
        status = state.get("target_status")
        if status is not None:
            receipt = status.exit_receipt
            if status.error_code is not None:
                return not (self.cancelled and state.get("target_status_unobservable_after_stop") is True
                            and status.error_code == "target_status_unknown" and status.identity is not None
                            and receipt is None and code is None)
            if receipt is None:
                return code is not None
            return (status.identity is None or receipt.identity != status.identity
                    or type(receipt.returncode) is not int or code != receipt.returncode)
        cleanup = state.get("cleanup")
        return (type(cleanup) is dict and cleanup.get("containment_kind") == "linux_scope"
                and cleanup.get("complete") is True)

    def _read_response(self, deadline, *, cancellable=True):
        while True:
            state = self._observe_transport()
            end = self._stdout.find(b"\n")
            if end >= 0:
                if end + 1 != len(self._stdout):
                    raise self._failure("streaming_protocol_error", "worker flooded the single-response lane")
                raw = bytes(self._stdout[:end])
                self._stdout.clear()
                try:
                    document = json.loads(raw)
                except (ValueError, UnicodeDecodeError, RecursionError) as exc:
                    raise self._failure("streaming_protocol_error", "worker response is malformed") from exc
                if (type(document) is not dict or type(document.get("protocol_version")) is not str
                        or document.get("protocol_version") != STREAMING_INFERENCE_PROTOCOL_VERSION):
                    raise self._failure("streaming_protocol_error", "worker response protocol is unsupported")
                if document.get("event") == "error":
                    raise self._failure("streaming_worker_failed", "worker reported an inference failure")
                self._response_pending = False
                self._expected_event = None
                return document
            if state is not None and state.get("thread_alive") is False:
                raise self._failure("streaming_target_exited", "worker ended without a complete response")
            if cancellable and self.cancelled:
                raise StreamingInferenceCancelledError()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill_transport()
                raise self._failure("streaming_response_timeout", "worker response deadline expired")
            if cancellable:
                self._stop_requested.wait(min(_IO_INTERVAL, remaining))
            else:
                time.sleep(min(_IO_INTERVAL, remaining))

    def _kill_transport(self):
        if self._transport is not None:
            self._transport.kill()

    def _finish_transport(self, deadline, *, retry):
        if self._transport is None:
            return None
        retried = False
        force_at = min(deadline - min(2.0, self._close_timeout / 2), time.monotonic() + 2.0)
        while True:
            self._discard_pending_response()
            state = self._transport.snapshot()
            # Real transport/status failures survive an explicit stop request.
            if state.get("error"):
                self._failure("streaming_transport_failed", "worker transport failed during cleanup")
            if self._target_status_failed(state):
                self._failure("streaming_target_status_error", "worker target status failed during cleanup")
            receipt = state.get("cleanup")
            if type(receipt) is dict and receipt.get("complete") is True and state.get("thread_alive") is False:
                self._stdout.clear()
                return state
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill_transport()
                raise self._cleanup_failure("streaming_cleanup_deadline")
            if state.get("thread_alive") is False:
                if type(receipt) is not dict or not retry or retried:
                    raise self._cleanup_failure("streaming_cleanup_incomplete")
                retried = True
                self._transport.retry_cleanup(timeout=min(2.0, remaining))
                continue
            if self._stop_ack_reason is not None and time.monotonic() >= force_at:
                self._kill_transport()
            time.sleep(min(_IO_INTERVAL, remaining))

    def _discard_pending_response(self):
        """Discard cancellation's late reply without discarding real failures."""
        try:
            state = self._observe_transport(allow_exit=True)
            end = self._stdout.find(b"\n")
            if end < 0:
                forced_partial = (self.cancelled and self._response_pending and state.get("stop_requested") is True
                                  and (state.get("target_status_unobservable_after_stop") is True
                                       or (state.get("target_observed_alive_before_stop") is True
                                           and type(state.get("target_exit_code")) is int
                                           and state["target_exit_code"] < 0)
                                       or (state.get("windows_forced_stop_confirmed") is True
                                           and state.get("target_status") is None
                                           and type(state.get("target_exit_code")) is int
                                           and state["target_exit_code"] == 1)))
                if self._stdout and state.get("thread_alive") is False and forced_partial:
                    self._stdout.clear()
                    self._response_pending = False
                    self._expected_event = None
                    return
                if self._stdout and (not self._response_pending or state.get("thread_alive") is False):
                    raise self._failure("streaming_protocol_error", "worker cleanup received a truncated/unsolicited response")
                return
            if end + 1 != len(self._stdout) or not self._response_pending:
                raise self._failure("streaming_protocol_error", "worker flooded the cleanup response lane")
            try:
                document = json.loads(bytes(self._stdout[:end]))
            except (ValueError, UnicodeDecodeError, RecursionError) as exc:
                raise self._failure("streaming_protocol_error", "worker cleanup response is malformed") from exc
            if (type(document) is not dict or type(document.get("protocol_version")) is not str
                    or document.get("protocol_version") != STREAMING_INFERENCE_PROTOCOL_VERSION):
                raise self._failure("streaming_protocol_error", "worker cleanup response protocol is unsupported")
            if document.get("event") == "error":
                raise self._failure("streaming_worker_failed", "worker reported a failure during cancellation")
            expected = self._expected_event
            fields = {"hello": {"event", "protocol_version"},
                      "ready": {"event", "protocol_version", "model_id", "task_ref", "device"},
                      "prediction": {"event", "protocol_version", "prediction"},
                      "stopped": {"event", "protocol_version", "reason"}}
            if expected is None or document.get("event") != expected or set(document) != fields[expected]:
                raise self._failure("streaming_protocol_error", "worker late response differs from its command")
            if expected == "ready" and not self._ready_matches(document):
                raise self._failure("streaming_protocol_error", "worker late ready identity is unsupported")
            if expected == "prediction":
                try:
                    prediction = ModelFramePrediction.from_document(document["prediction"])
                except Exception as exc:
                    raise self._failure("streaming_protocol_error", "worker late prediction is malformed") from exc
                if (prediction.frame_ref != self._expected_frame_ref or prediction.model_id != self._model_id
                        or prediction.task_ref != self._task_ref or prediction.device != self._device
                        or prediction.model_manifest_digest != self._config.model_manifest_digest):
                    raise self._failure("streaming_protocol_error", "worker late prediction identity differs")
            self._response_pending = False
            self._expected_event = None
        except StreamingInferenceWorkerError:
            # The primary finite error is already retained. Cleanup must still
            # proceed against the same owner and cannot publish this reply.
            pass
        finally:
            if b"\n" in self._stdout or self.error_code:
                self._stdout.clear()

    def _release_buffer(self):
        # Tree and I/O thread are proven stopped before dropping any mmap lease.
        # BufferError retains the exact mmap/file/temp owner for a later close.
        try:
            if self._buffer is not None:
                self._buffer.close()
                self._buffer = None
            if self._buffer_file is not None:
                self._buffer_file.close()
                self._buffer_file = None
            if self._temporary is not None:
                self._temporary.cleanup()
                self._temporary = None
        except (BufferError, OSError) as exc:
            raise self._cleanup_failure("streaming_buffer_release_failed") from exc

    def _stderr_text(self):
        return self._transport.stderr_text() if self._transport is not None else ""


__all__ = ["MAX_WORKER_RESPONSE_BYTES", "MAX_WORKER_COMMAND_BYTES", "MAX_WORKER_STDERR_BYTES",
           "PersistentStreamingInferenceSession"]
