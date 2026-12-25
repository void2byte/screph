"""Local OCR through the selected managed environment and verified models.

The worker runs on the CPU by default. The operator may select a thread count
and a GPU execution provider; both are part of the worker identity, and a
explicitly selected device that cannot start is an error; only the "auto"
policy may resolve to the CPU, and the report names the device that ran.
"""

from __future__ import annotations

import atexit
import hashlib
import struct
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from runtime.dependencies.assets import managed_asset_specs_for_component
from .ocr_neural_worker import WORKER_SOURCE

COMPONENT_ID = "ocr.neural.runtime"
# Adapter configurations reference the existing managed asset catalog, not new pins.
PROFILES = {
    "rapidocr_ppocrv6_tiny": ("PP-OCRv6", "tiny", "en", "PP-OCRv6_det_tiny", "PP-OCRv6_rec_tiny"),
    "rapidocr_ppocrv6_small": (
        "PP-OCRv6",
        "small",
        "en",
        "PP-OCRv6_det_small",
        "PP-OCRv6_rec_small",
    ),
    "rapidocr_ppocrv5_cyrillic": (
        "PP-OCRv5",
        "mobile",
        "cyrillic",
        "ch_PP-OCRv5_det_mobile",
        "cyrillic_PP-OCRv5_rec_mobile",
    ),
}
_INFERENCE_SLOT = threading.BoundedSemaphore(1)
_WORKER = None
_MAX_REPORT_BYTES = 16_000_000


class NeuralOCRDeadlineExceeded(TimeoutError):
    """A domain deadline, distinct from a failure of the byte transport."""

    def __init__(self, kind, progress=None):
        self.ocr_transport_stage = kind + "_deadline"
        self.ocr_worker_progress = progress
        stage = (progress or {}).get("stage", "worker_start")
        super().__init__(f"Neural OCR {kind} deadline exceeded during {stage}")


class NeuralOCRCancelled(RuntimeError):
    """The owner lifetime was revoked; this is not a recognition result."""


def _failure_details(error):
    details = {"type": type(error).__name__}
    stage = getattr(error, "ocr_transport_stage", None)
    if stage is not None:
        details["stage"] = stage
    if isinstance(error, OSError):
        for name in ("errno", "winerror"):
            value = getattr(error, name, None)
            details[name] = value if type(value) is int else None
    worker = getattr(error, "ocr_worker_failure", None)
    if worker is not None:
        details["worker"] = worker
    progress = getattr(error, "ocr_worker_progress", None)
    if progress is not None:
        details["worker_progress"] = progress
    return details


def neural_ocr_failure_details(error):
    """Bounded failure metadata without exception args, paths or SDK state."""
    details = _failure_details(error)
    cleanup = getattr(error, "ocr_cleanup_error", None)
    if cleanup is not None:
        details["cleanup"] = _failure_details(cleanup)
    return details


def _failure_message(error):
    if isinstance(error, NeuralOCRDeadlineExceeded):
        return str(error)
    if isinstance(error, OSError):
        details = _failure_details(error)
        return (
            f"Neural OCR {details.get('stage', 'transport')} failed "
            f"({details['type']}, errno={details['errno']}, winerror={details['winerror']})"
        )
    return str(error) or type(error).__name__


def neural_ocr_failure_message(error):
    """Format the primary failure and an optional, separate cleanup failure."""
    message = _failure_message(error)
    cleanup = getattr(error, "ocr_cleanup_error", None)
    if cleanup is not None:
        message += "; cleanup also failed: " + _failure_message(cleanup)
    return message


def _retain_cleanup_failure(primary, cleanup):
    primary.ocr_cleanup_error = cleanup
    primary.add_note("Neural OCR cleanup also failed: " + _failure_message(cleanup))


def _worker_failure(report):
    """Read only bounded diagnostics; these never authorize an unbound result."""
    if (
        not isinstance(report, dict)
        or report.get("schema") != "screph.neural-ocr.v2"
        or report.get("status") != "runtime_error"
    ):
        return None
    failure = report.get("worker_failure")
    if (
        not isinstance(failure, dict)
        or failure.get("stage")
        not in ("request_read", "request_decode", "request_identity", "request_pixels")
        or set(failure) - {"stage", "type", "errno", "winerror", "cleanup"}
    ):
        return None

    def error_fields(value):
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("type"), str)
            or not value["type"].isascii()
            or not value["type"].isidentifier()
            or not 1 <= len(value["type"]) <= 64
        ):
            return None
        result = {"type": value["type"]}
        for name in ("errno", "winerror"):
            if name in value:
                number = value[name]
                if number is not None and (
                    type(number) is not int or not -(2**31) <= number < 2**32
                ):
                    return None
                result[name] = number
        return result

    details = error_fields(failure)
    if details is None:
        return None
    details["stage"] = failure["stage"]
    if "cleanup" in failure:
        value = failure["cleanup"]
        if not isinstance(value, dict) or set(value) - {"type", "errno", "winerror"}:
            return None
        cleanup = error_fields(value)
        if cleanup is None:
            return None
        details["cleanup"] = cleanup
    return details


def _worker_error(message, report):
    failure = _worker_failure(report)
    if failure is not None:
        message += (
            f"; worker {failure['stage']} failed ({failure['type']}, "
            f"errno={failure.get('errno')}, winerror={failure.get('winerror')})"
        )
    error = RuntimeError(message)
    if failure is not None:
        error.ocr_worker_failure = failure
    return error


def _file_identity(path):
    path = Path(path).resolve()
    stat = path.stat()
    return (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _strict_json(raw):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ValueError("Duplicate OCR protocol key")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("Nonfinite OCR protocol number")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _request_bytes(image, request, request_id):
    pixels = np.ascontiguousarray(image).tobytes()
    sha = hashlib.sha256(pixels).hexdigest()
    header = json.dumps(
        dict(
            schema="screph.neural-ocr.v2",
            request_id=request_id,
            config=request,
            shape=list(image.shape),
            pixel_bytes=len(pixels),
            image_sha256=sha,
        ),
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(header) > 32768:
        raise ValueError("OCR worker request exceeds its size limit")
    return struct.pack("!I", len(header)) + header + pixels, sha


class _WarmWorker:
    """One contained selected process; bounded RAM pipes, one inference."""

    def __init__(self, identity):
        self.identity = identity
        self.transport = None

    def start(self, command, *, deadline=None):
        from screph_process.pipe_transport import BoundedProcessTransport

        options = {}
        if os.name == "nt":
            from screph_process.pipe_transport_windows_atomic import (
                WindowsAtomicPipeProcessOwner,
            )

            options["process_owner_factory"] = (WindowsAtomicPipeProcessOwner if deadline is None else
                lambda cleanup_error: WindowsAtomicPipeProcessOwner(cleanup_error, start_deadline=deadline))
        # Linux uses the existing delegated cgroup boundary; no session fallback.
        self.transport = BoundedProcessTransport(
            [*command, "-I", "-B", "-c", WORKER_SOURCE],
            max_command_bytes=64_032_772,
            max_stdout_bytes=_MAX_REPORT_BYTES + 4,
            max_stderr_bytes=64 * 1024,
            containment="process_tree",
            cwd=str(Path(command[0]).resolve().parent),
            **options,
        )
        self.transport.start()

    @property
    def pid(self):
        return self.transport.snapshot()["pid"] if self.transport is not None else 0

    def exited(self):
        if self.transport is None:
            return True
        state = self.transport.snapshot()
        return state["exit_code"] is not None or not state["thread_alive"]

    def close(self):
        if self.transport is None:
            return
        state = self.transport.snapshot()
        if not state["thread_alive"] and state.get("cleanup") and not state["cleanup"]["complete"]:
            self.transport.retry_cleanup(timeout=3)
        else:
            self.transport.kill()
        deadline = time.monotonic() + 3
        while self.transport.snapshot()["thread_alive"] and time.monotonic() < deadline:
            time.sleep(0.005)
        state = self.transport.snapshot()
        if state["thread_alive"] or not (state.get("cleanup") or {}).get("complete"):
            error = RuntimeError("OCR process tree cleanup is incomplete")
            error.ocr_transport_stage = "cleanup"
            raise error

    def progress(self):
        if self.transport is None:
            return None
        latest = None
        for line in self.transport.stderr_text().splitlines():
            if not line.startswith("SCREPH_OCR_STAGE "):
                continue
            try:
                row = json.loads(line[len("SCREPH_OCR_STAGE "):])
                if (row.get("schema") == "screph.neural-ocr.stage.v1"
                        and type(row.get("stage")) is str
                        and row["stage"].isascii() and row["stage"].isidentifier()
                        and len(row["stage"]) <= 64
                        and type(row.get("elapsed_s")) in (int, float)
                        and np.isfinite(row["elapsed_s"]) and row["elapsed_s"] >= 0):
                    latest = {"stage": row["stage"], "elapsed_s": row["elapsed_s"]}
            except (ValueError, TypeError, AttributeError):
                continue
        return latest

    def recognize(self, image, request, deadline, *, request_kind="inference", cancelled=None,
                  on_timeout=None, warning_interval=None):
        started = time.monotonic()
        def check():
            nonlocal deadline
            if cancelled is not None and cancelled():
                raise NeuralOCRCancelled("Neural OCR owner lifetime ended")
            if time.monotonic() >= deadline:
                if on_timeout is not None and on_timeout(dict(kind=request_kind,
                        interval_s=warning_interval, elapsed_s=time.monotonic()-started,
                        progress=self.progress(), continuing=True)) is True:
                    deadline = time.monotonic() + warning_interval
                    return
                raise NeuralOCRDeadlineExceeded(request_kind, self.progress())

        if self.exited():
            raise RuntimeError("OCR worker exited before the request")
        request_id = uuid.uuid4().hex
        message, sha = _request_bytes(image, request, request_id)
        check()
        try:
            self.transport.send(message)
        except OSError as error:
            error.ocr_transport_stage = "request_write"
            raise
        buffer = bytearray()
        length = None
        while True:
            check()
            try:
                data, _ = self.transport.drain()
            except OSError as error:
                error.ocr_transport_stage = "report_read"
                raise
            buffer.extend(data)
            if len(buffer) > _MAX_REPORT_BYTES + 4:
                raise RuntimeError("OCR worker report exceeds its size limit")
            if length is None and len(buffer) >= 4:
                length = struct.unpack("!I", buffer[:4])[0]
                if not 0 < length <= _MAX_REPORT_BYTES:
                    raise RuntimeError("OCR worker report exceeds its size limit")
            if length is not None and len(buffer) >= length + 4:
                if len(buffer) != length + 4:
                    raise RuntimeError("Unsolicited OCR worker response bytes")
                try:
                    report = _strict_json(bytes(buffer[4:]))
                except (ValueError, UnicodeError, RecursionError):
                    raise RuntimeError("Invalid OCR worker report") from None
                if (
                    not isinstance(report, dict)
                    or report.get("schema") != "screph.neural-ocr.v2"
                    or report.get("request_id") != request_id
                    or report.get("image_sha256") != sha
                ):
                    raise _worker_error("OCR worker report identity mismatch", report)
                if report.get("status") == "configuration_error":
                    raise NeuralOCRConfigurationError(report.get("error", "OCR is unavailable"))
                if report.get("status") != "ok":
                    raise _worker_error(report.get("error", "OCR worker failed"), report)
                return report
            state = self.transport.snapshot()
            if state["error"] or not state["thread_alive"]:
                raise RuntimeError("OCR worker exited without a request report: " + state["error"])
            time.sleep(min(0.005, max(0, deadline - time.monotonic())))


def _close_worker():
    global _WORKER
    if _WORKER is not None:
        try:
            _WORKER.close()
        except OSError as error:
            error.ocr_transport_stage = "cleanup"
            raise
        _WORKER = None


def close_neural_ocr_worker():
    """Drain the cached process after any active bounded request completes."""
    with _INFERENCE_SLOT:
        _close_worker()


atexit.register(close_neural_ocr_worker)


class NeuralOCRConfigurationError(ValueError):
    """The selected OCR route cannot run until the operator repairs it."""


DEVICES = ("auto", "cpu", "cuda", "directml")
MAX_THREADS = 64


@dataclass(frozen=True)
class NeuralOCRExecution:
    """Operator-selected execution of the model; part of the worker identity.

    ``threads`` is the onnxruntime intra-op thread count. ``device`` is the
    device policy: ``auto`` uses a GPU the OCR environment offers when it really
    starts and the CPU otherwise; ``cpu``, ``cuda`` (NVIDIA, needs onnxruntime-gpu
    and its CUDA runtime) and ``directml`` (any DirectX 12 GPU, needs
    onnxruntime-directml) are exact: the worker fails when that device cannot
    start. Every report names the device that actually ran.
    """
    threads: int = 2
    device: str = "auto"

    def __post_init__(self):
        if type(self.threads) is not int or not 1 <= self.threads <= MAX_THREADS:
            raise NeuralOCRConfigurationError(f"OCR thread count must be an integer within 1..{MAX_THREADS}")
        if self.device not in DEVICES:
            raise NeuralOCRConfigurationError("OCR device must be one of: " + ", ".join(DEVICES))

    def to_dict(self):
        return {"threads": self.threads, "device": self.device}

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != {"threads", "device"}:
            raise NeuralOCRConfigurationError("OCR execution requires exactly threads and device")
        return cls(value["threads"], value["device"])


DEFAULT_EXECUTION = NeuralOCRExecution()


def recognize_neural(
    image: np.ndarray, *, backend: str, command: list[str], timeout_sec: float = 30.0,
    cancelled=None, on_timeout=None, execution: NeuralOCRExecution | None = None,
) -> dict:
    return _recognize_neural(image, backend=backend, command=command,
                             timeout_sec=timeout_sec, request_kind="inference", cancelled=cancelled,
                             on_timeout=on_timeout, execution=execution)


def prepare_neural_ocr(*, backend: str, command: list[str], preparation_timeout_sec: float,
                       cancelled=None, on_timeout=None,
                       execution: NeuralOCRExecution | None = None) -> dict:
    """Bounded cold preparation on the same worker; never returns UI evidence."""
    if (type(preparation_timeout_sec) not in (int, float)
            or not np.isfinite(preparation_timeout_sec) or not 1 <= preparation_timeout_sec <= 3600):
        raise ValueError("OCR preparation interval must be within 1..3600 seconds")
    report = _recognize_neural(np.zeros((64, 256), dtype=np.uint8), backend=backend,
        command=command, timeout_sec=preparation_timeout_sec,
        request_kind="preparation", cancelled=cancelled, on_timeout=on_timeout,
        execution=execution)
    return {"status": "ready", "scope": "model_preparation_only", "backend": backend,
            "worker_pid": report.get("worker_pid"), "elapsed_ms": report["elapsed_ms"],
            "model_assets": report["model_assets"], "model_reused": report.get("model_reused", False)}


def neural_ocr_runtime_identity(*, backend: str, command: list[str],
                                execution: NeuralOCRExecution | None = None) -> str:
    """Identity for a borrowed model owner: exact selected files, pins and execution."""
    identity, _ = _configuration(backend, command, execution)
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()


def _configuration(backend, command, execution=None):
    execution = DEFAULT_EXECUTION if execution is None else execution
    if not isinstance(execution, NeuralOCRExecution):
        raise NeuralOCRConfigurationError("OCR execution must be a NeuralOCRExecution")
    if backend not in PROFILES:
        raise NeuralOCRConfigurationError(f"Unknown OCR backend: {backend}")
    if len(command) != 1 or not Path(command[0]).is_file():
        raise NeuralOCRConfigurationError("Select an existing OCR Python executable")
    version, model_type, language, detector, recognizer = PROFILES[backend]
    specs = {asset.id: asset for asset in managed_asset_specs_for_component(COMPONENT_ID)}
    assets = []
    for name in (detector, recognizer):
        spec = specs.get("rapidocr." + name)
        if spec is None or not spec.is_pinned or not spec.resolve_target().is_file():
            raise NeuralOCRConfigurationError(
                f"OCR model {name} is unavailable. Install or repair {COMPONENT_ID} "
                "in Components and environments."
            )
        assets.append(
            {
                "path": str(spec.resolve_target()),
                "sha256": spec.sha256,
                "size_bytes": spec.size_bytes,
            }
        )
    identity = (_file_identity(command[0]), backend, hashlib.sha256(WORKER_SOURCE.encode()).hexdigest(),
                tuple((_file_identity(a["path"]), a["sha256"], a["size_bytes"]) for a in assets),
                (execution.threads, execution.device))
    return identity, dict(assets=assets, version=version, model_type=model_type, language=language,
                          execution=execution.to_dict())


def _recognize_neural(image, *, backend, command, timeout_sec, request_kind, cancelled=None,
                      on_timeout=None, execution=None):
    global _WORKER
    if type(timeout_sec) not in (int, float) or not np.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ValueError("OCR timeout must be positive and finite")
    if cancelled is not None and not callable(cancelled):
        raise TypeError("OCR cancellation must be callable")
    if on_timeout is not None and (not callable(on_timeout) or cancelled is None):
        raise TypeError("Continuing OCR requires a timeout callback and lifetime cancellation")
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim not in (2, 3) or not image.size or image.size > 64_000_000):
        raise ValueError("OCR requires a nonempty uint8 image within 64 million samples")
    identity, request = _configuration(backend, command, execution)
    assets = request["assets"]
    if not _INFERENCE_SLOT.acquire(blocking=False):
        raise RuntimeError("Neural OCR is already running; wait for the current operation")
    try:
        started = time.monotonic()
        if _WORKER is not None and _WORKER.identity != identity:
            _close_worker()
        try:
            if _WORKER is None:
                _WORKER = _WarmWorker(identity)
                _WORKER.start(command, deadline=started + timeout_sec)
            options = {} if on_timeout is None else dict(on_timeout=on_timeout, warning_interval=timeout_sec)
            report = _WORKER.recognize(image, request, started + timeout_sec,
                                      request_kind=request_kind, cancelled=cancelled, **options)
        except BaseException as primary:
            try:
                _close_worker()
            except Exception as cleanup:
                _retain_cleanup_failure(primary, cleanup)
            raise
        report["elapsed_ms"] = (time.monotonic() - started) * 1000
        report["model_assets"] = [
            {"filename": Path(a["path"]).name, "sha256": a["sha256"]} for a in assets
        ]
        return report
    finally:
        _INFERENCE_SLOT.release()
