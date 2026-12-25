"""Application-retained asynchronous jobs with process and native-thread drainage."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import sys
from threading import Event
import uuid

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot

from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessSubjectRef, ProcessTerminalState
from runtime.program_changes.startup import PINNED
from ui_common.application_shutdown import application_shutdown_barrier
from utils.qt_threading import require_qt_gui_thread
from .job_protocol import (
    KINDS, MAX_IMAGE_BYTES, MAX_ITEMS, MAX_JOB_BYTES, MAX_PIXELS,
    REPORT_SCHEMA, REQUEST_SCHEMA, read_json, workspace_path, workspace_bytes, write_json,
)

PROCESS_TIMEOUT_SECONDS = 180.0
RESEARCH_TIMEOUT_SECONDS = 35.0
PHOTO_TIMEOUT_SECONDS = 35.0
# The last four let the worker find and apply the same received changes as the program.
WORKER_ENVIRONMENT = ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH",
                      PINNED, "SCREPH_CONFIG_DIR", "LOCALAPPDATA", "XDG_DATA_HOME")


def worker_command(request_path: Path, *, compiled: bool | None = None) -> tuple[str, ...]:
    if compiled is None:
        compiled = bool(getattr(sys, "frozen", False) or "__compiled__" in globals())
    if compiled:
        return ("--internal-camera-calibration-worker", str(request_path))
    return ("-u", "-m", "camera_calibration.application.worker", str(request_path))


def _portable(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _portable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_portable(item) for item in value]
    return value


class _Run:
    """Worker-only I/O; GUI cancellation is the sole cross-thread Event mutation."""
    def __init__(self, job_id, kind, payload, workspace):
        self.job_id, self.kind, self.payload = job_id, kind, payload
        self.workspace = workspace
        self.cancelled = Event()
        self.result = None
        self.error = ""
        self.cleanup_error = ""
        self.process = None

    def checkpoint(self):
        if self.cancelled.is_set():
            raise InterruptedError("Calibration cancelled")

    def prepare(self):
        self.checkpoint()
        # Caller owns the whole session. A job only creates its unique child.
        self.workspace.mkdir(exist_ok=False)
        if self.kind == "detect":
            total = workspace_bytes(self.workspace.parent)
            for index, item in enumerate(self.payload.get("items", ())):
                self.checkpoint()
                if isinstance(item, dict) and "image" in item:
                    image = item.pop("image")
                    path = workspace_path(self.workspace, f"snapshot-{index:03d}.npy")
                    total += image.nbytes + 256
                    if total > MAX_JOB_BYTES:
                        raise ValueError("Calibration snapshots exceed 1 GiB")
                    with path.open("wb") as stream:
                        np.save(stream, image, allow_pickle=False)
                    item["path"] = str(path)
        request = workspace_path(self.workspace, "request.json")
        write_json(request, {"schema": REQUEST_SCHEMA, "kind": self.kind,
                             "payload": _portable(self.payload)})
        self.payload = None  # Pixel copies can be released before native detection.
        return request

    def execute(self):
        try:
            request = self.prepare()
            self.checkpoint()
            request_bytes = request.read_bytes()
            digest = "sha256:" + hashlib.sha256(request_bytes).hexdigest()
            compiled = bool(getattr(sys, "frozen", False) or "__compiled__" in globals())
            cwd = Path(sys.executable).absolute().parent if compiled else Path(__file__).resolve().parents[2]
            spec = ProcessLaunchSpec(
                launch_id=self.job_id, executable=sys.executable,
                argv=worker_command(request, compiled=compiled), cwd=str(cwd),
                subject=ProcessSubjectRef("camera-calibration", digest, str(request), digest, "application/json"),
                inherited_environment=tuple(key for key in WORKER_ENVIRONMENT if key in os.environ),
                environment={"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                             "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
                timeout_seconds=PHOTO_TIMEOUT_SECONDS if self.kind == "equipment_photo" else RESEARCH_TIMEOUT_SECONDS if self.kind in {"research_search", "research_read"} else PROCESS_TIMEOUT_SECONDS, stop_grace_seconds=0.3,
                stdout_limit_bytes=65536, stderr_limit_bytes=65536,
            )
            self.process = ControlledProcessHost().start(spec)
            while True:
                if self.cancelled.is_set():
                    self.process.request_stop("Calibration cancelled")
                try:
                    receipt = self.process.wait(timeout=0.05)
                    break
                except TimeoutError:
                    continue
            self.cleanup_error = receipt.process_tree_cleanup_error
            if self.cleanup_error:
                return
            self.checkpoint()
            if receipt.state is ProcessTerminalState.TIMED_OUT:
                limit = PHOTO_TIMEOUT_SECONDS if self.kind == "equipment_photo" else RESEARCH_TIMEOUT_SECONDS if self.kind in {"research_search", "research_read"} else PROCESS_TIMEOUT_SECONDS
                raise RuntimeError(f"Calibration worker exceeded its {limit:g} second time limit")
            report_path = workspace_path(self.workspace, "report.json")
            if not report_path.is_file():
                raise RuntimeError("Calibration worker returned no report: " + receipt.stderr_tail[-2048:])
            report = read_json(report_path)
            if report.get("schema") != REPORT_SCHEMA:
                raise ValueError("Invalid calibration report schema")
            if report.get("status") != "ok" or receipt.state is not ProcessTerminalState.COMPLETED:
                raise RuntimeError(str(report.get("message", "Calibration worker failed"))[:4096])
            if not isinstance(report.get("result"), dict):
                raise ValueError("Invalid calibration result")
            self.result = report["result"]
        except InterruptedError:
            self.cancelled.set()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"[:4096]
        finally:
            self.payload = None
            if self.process is not None:
                try:
                    # Even exceptional callers retain resources until containment drains.
                    receipt = self.process.stop("Calibration job finished")
                    self.cleanup_error = receipt.process_tree_cleanup_error
                except Exception as exc:
                    self.cleanup_error = f"Calibration process cleanup failed: {exc}"[:4096]


class _JobThread(QThread):
    def __init__(self, run, parent):
        super().__init__(parent)
        self.run_state = run

    def run(self):
        self.run_state.execute()


class CalibrationJobs(QObject):
    """One job per service. ``parent`` is its logical, independently retiring owner.

    Application parenting plus the shutdown barrier retain this service and its
    native thread beyond owner destruction. No caller may delete the session
    workspace while ``is_running`` is true. Cleanup failure keeps that lease.
    """
    completed = Signal(str, object)
    failed = Signal(str, str)
    cancelled = Signal(str)
    cleanup_blocked = Signal(str, str)

    def __init__(self, parent=None):
        if not require_qt_gui_thread("Calibration job ownership"):
            raise RuntimeError("Calibration jobs require the Qt GUI thread")
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("Calibration jobs require a Qt application")
        super().__init__(app)
        self._barrier = application_shutdown_barrier()
        self._thread = None
        self._run = None
        self._closed = False
        self._reported_cleanup_error = ""
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        if parent is not None:
            parent.destroyed.connect(self.close)

    @property
    def is_running(self) -> bool:
        return self._run is not None

    def start(self, kind: str, payload: dict, workspace: Path) -> str:
        if not require_qt_gui_thread("Calibration job admission"):
            raise RuntimeError("Calibration jobs require the Qt GUI thread")
        if self._closed or self._barrier.quitting:
            raise RuntimeError("Calibration jobs are closing")
        if self.is_running:
            raise RuntimeError("A calibration job is already running")
        if kind not in KINDS or not isinstance(payload, dict):
            raise ValueError("Unsupported calibration operation or payload")
        root = Path(workspace).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Calibration session workspace must be a directory")
        if kind == "detect":
            items = payload.get("items")
            if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
                raise ValueError("Detection requires 1 to 200 images")
            total = 0
            for item in items:
                if isinstance(item, dict) and "image" in item:
                    image = item["image"]
                    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                            or image.ndim != 3 or image.shape[2] != 3
                            or not 0 < image.shape[0] * image.shape[1] <= MAX_PIXELS
                            or image.nbytes > MAX_IMAGE_BYTES):
                        raise ValueError("Expected bounded uint8 BGR snapshots")
                    total += image.nbytes + 256
            if total > MAX_JOB_BYTES:
                raise ValueError("Calibration snapshots exceed 1 GiB")
        # Snapshot before scheduling: later edits cannot alter the admitted job.
        frozen = deepcopy(payload)
        job_id = uuid.uuid4().hex
        run = _Run(job_id, kind, frozen, root / job_id)
        thread = _JobThread(run, self)
        thread.finished.connect(self._poll)
        self._barrier.retain(self, request_stop=self.close, is_stopped=self._cleanup_complete)
        self._run, self._thread = run, thread
        self._reported_cleanup_error = ""
        self._timer.start()
        try:
            thread.start()
        except Exception:
            self._run = self._thread = None
            self._timer.stop()
            self._barrier.forget(self)
            thread.deleteLater()
            raise
        return job_id

    @Slot()
    def cancel(self):
        if self._run is not None:
            self._run.cancelled.set()

    @Slot()
    def close(self):
        self._closed = True
        self.cancel()
        if not self.is_running:
            self.deleteLater()

    def _cleanup_complete(self):
        if self._run is not None and self._run.cleanup_error:
            raise RuntimeError(self._run.cleanup_error)
        return not self.is_running

    @Slot()
    def _poll(self):
        thread, run = self._thread, self._run
        if thread is None or not thread.wait(0):
            return
        if run.cleanup_error:
            if self._reported_cleanup_error != run.cleanup_error:
                self._reported_cleanup_error = run.cleanup_error
                self.cleanup_blocked.emit(run.job_id, run.cleanup_error)
            return
        self._thread = self._run = None
        self._timer.stop()
        self._barrier.forget(self)
        thread.deleteLater()
        if self._closed:
            self.deleteLater()
        elif run.cancelled.is_set():
            self.cancelled.emit(run.job_id)
        elif run.error:
            self.failed.emit(run.job_id, run.error)
        else:
            self.completed.emit(run.job_id, run.result)
