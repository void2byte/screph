from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from typing import Any, Protocol

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from shiboken6 import isValid

from runtime.job_interruption import JobCancelled, JobDeadlineExceeded
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.cleanup_notice import CleanupNotice

logger = logging.getLogger(__name__)


class JobErrorCode(str, Enum):
    CANCELLED = "cancelled"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    EXECUTION_FAILED = "execution_failed"
    STALE_RESULT = "stale_result"
    UNSAFE_RESULT = "unsafe_result"


class JobStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALE = "stale"


@dataclass(frozen=True)
class JobRequest:
    job_id: str
    operation: str
    generation: int
    context_revision: str
    created_monotonic: float
    deadline_monotonic: float | None


@dataclass(frozen=True)
class JobError:
    code: JobErrorCode
    message: str
    exception_type: str = ""
    traceback_text: str = ""


@dataclass(frozen=True, slots=True)
class CommittedJobValue:
    """An owner-confirmed effect, returned only after its commit boundary.

    This preserves its receipt across late cancellation or deadline expiry.
    It grants neither current UI authority nor exemption from thread safety.
    """

    value: Any


@dataclass(frozen=True)
class JobResult:
    request: JobRequest
    status: JobStatus
    value: Any = None
    error: JobError | None = None
    worker_thread_id: int = 0
    started_monotonic: float = 0.0
    finished_monotonic: float = 0.0
    cancellation_latency_ms: float | None = None
    committed: bool = False

    @property
    def ok(self) -> bool:
        return self.status == JobStatus.SUCCEEDED


class UnsafeJobResult(RuntimeError):
    pass


class CancellationToken:
    def __init__(self, request: JobRequest) -> None:
        self._request = request
        self._cancelled = threading.Event()
        self._reason = ""
        self._cancel_requested_monotonic: float | None = None
        self._lock = threading.Lock()

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    @property
    def cancel_requested_monotonic(self) -> float | None:
        with self._lock:
            return self._cancel_requested_monotonic

    def cancel(self, reason: str = "Job was cancelled.") -> None:
        with self._lock:
            if not self._cancelled.is_set():
                self._reason = str(reason or "Job was cancelled.")
                self._cancel_requested_monotonic = time.monotonic()
                self._cancelled.set()

    def checkpoint(self) -> None:
        if self._cancelled.is_set():
            raise JobCancelled(self.reason or "Job was cancelled.")
        deadline = self._request.deadline_monotonic
        if deadline is not None and time.monotonic() >= deadline:
            raise JobDeadlineExceeded(
                f"Job deadline exceeded for {self._request.operation!r}."
            )


JobExecute = Callable[[JobRequest, CancellationToken], Any]


class JobResource(Protocol):
    """Plain retained owner port; both properties are cached, without I/O."""
    @property
    def cleanup_complete(self) -> bool: ...

    @property
    def cleanup_error_code(self) -> str | None: ...

    def request_stop(self) -> None: ...

    def retry_cleanup(self) -> None: ...


class _JobThread(QThread):
    def __init__(
        self,
        request: JobRequest,
        token: CancellationToken,
        execute: JobExecute,
        resource: JobResource | None = None,
    ) -> None:
        super().__init__()
        self._request = request
        self._token = token
        self._execute = execute
        self._resource = resource
        self._run_entered = False
        self.result: JobResult | None = None

    def run(self) -> None:
        self._run_entered = True
        started = time.monotonic()
        worker_thread_id = threading.get_ident()
        committed = False
        try:
            if self._resource is None:
                self._token.checkpoint()
            # Resource jobs must enter their retained owner even when a stop
            # arrived before dispatch: partial leases still need cleanup.
            value = self._execute(self._request, self._token)
            if isinstance(value, CommittedJobValue):
                committed = True
                value = value.value
            else:
                self._token.checkpoint()
            _assert_thread_transfer_safe(value)
        except JobCancelled as exc:
            finished = time.monotonic()
            cancel_requested = self._token.cancel_requested_monotonic
            result = JobResult(
                request=self._request,
                status=JobStatus.CANCELLED,
                error=JobError(JobErrorCode.CANCELLED, str(exc)),
                worker_thread_id=worker_thread_id,
                started_monotonic=started,
                finished_monotonic=finished,
                cancellation_latency_ms=(
                    max(0.0, finished - cancel_requested) * 1000.0
                    if cancel_requested is not None
                    else None
                ),
            )
        except JobDeadlineExceeded as exc:
            result = JobResult(
                request=self._request,
                status=JobStatus.FAILED,
                error=JobError(JobErrorCode.DEADLINE_EXCEEDED, str(exc)),
                worker_thread_id=worker_thread_id,
                started_monotonic=started,
                finished_monotonic=time.monotonic(),
            )
        except UnsafeJobResult as exc:
            logger.error(
                "Background job returned unsafe cross-thread data job_id=%s operation=%s: %s",
                self._request.job_id,
                self._request.operation,
                exc,
            )
            result = JobResult(
                request=self._request,
                status=JobStatus.FAILED,
                error=JobError(JobErrorCode.UNSAFE_RESULT, str(exc)),
                committed=committed,
                worker_thread_id=worker_thread_id,
                started_monotonic=started,
                finished_monotonic=time.monotonic(),
            )
        except Exception as exc:
            traceback_text = traceback.format_exc()
            logger.exception(
                "Background job failed job_id=%s operation=%s generation=%s",
                self._request.job_id,
                self._request.operation,
                self._request.generation,
            )
            result = JobResult(
                request=self._request,
                status=JobStatus.FAILED,
                error=JobError(
                    JobErrorCode.EXECUTION_FAILED,
                    str(exc) or type(exc).__name__,
                    exception_type=type(exc).__name__,
                    traceback_text=traceback_text,
                ),
                worker_thread_id=worker_thread_id,
                started_monotonic=started,
                finished_monotonic=time.monotonic(),
            )
        else:
            result = JobResult(
                request=self._request,
                status=JobStatus.SUCCEEDED,
                value=value,
                committed=committed,
                worker_thread_id=worker_thread_id,
                started_monotonic=started,
                finished_monotonic=time.monotonic(),
            )
        self.result = result


def _assert_thread_transfer_safe(value: Any, seen: set[int] | None = None) -> None:
    if value is None or isinstance(value, (str, bytes, int, float, bool, QImage)):
        return
    if isinstance(value, QPixmap):
        raise UnsafeJobResult(
            "QPixmap cannot cross a worker boundary; return a detached QImage instead."
        )
    if isinstance(value, QObject):
        raise UnsafeJobResult(
            f"QObject result {type(value).__name__} cannot cross a worker boundary."
        )
    seen = seen if seen is not None else set()
    object_id = id(value)
    if object_id in seen:
        return
    seen.add(object_id)
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_thread_transfer_safe(key, seen)
            _assert_thread_transfer_safe(item, seen)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _assert_thread_transfer_safe(item, seen)
        return
    if is_dataclass(value) and not isinstance(value, type):
        for field in fields(value):
            _assert_thread_transfer_safe(getattr(value, field.name), seen)


_ACTIVE_JOBS: set[_JobThread] = set()


class _JobRegistry(QObject):
    """Retain original unparented threads beyond a deleted UI controller."""
    def __init__(self, app):
        super().__init__(app)
        self.jobs = {}
        self.notices = {}
        self.quitting = False
        self.barrier = application_shutdown_barrier()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)

    def retain(self, controller, thread, token):
        if self.quitting or self.barrier.quitting:
            raise RuntimeError("Application is shutting down")
        self.barrier.retain(self, request_stop=self.request_shutdown, is_stopped=lambda: not self.jobs)
        self.jobs[thread] = (controller._owner_key, weakref.ref(controller), token, controller._resource)
        _ACTIVE_JOBS.add(thread)
        self.timer.start()

    def retire(self, owner_key):
        for thread, (key, owner, token, resource) in tuple(self.jobs.items()):
            if key == owner_key:
                token.cancel("Job owner is shutting down.")
                if resource is not None:
                    resource.request_stop()
                notice = self.notices.get(thread)
                if notice is not None:
                    notice.present(notice.code, closing=True)

    @Slot()
    def request_shutdown(self):
        self.quitting = True
        for _key, _owner, token, resource in tuple(self.jobs.values()):
            token.cancel("Application is shutting down.")
            if resource is not None:
                resource.request_stop()
        for thread, notice in tuple(self.notices.items()):
            notice.present("background_cleanup_incomplete", closing=self.barrier.quitting)

    @Slot()
    def poll(self):
        for thread, (_key, reference, _token, resource) in tuple(self.jobs.items()):
            controller = reference()
            if resource is not None:
                try:
                    complete = resource.cleanup_complete is True
                    code = resource.cleanup_error_code
                except Exception:
                    complete, code = False, "background_resource_status_failed"
                if not complete:
                    if thread.wait(0):
                        code = code or ("background_thread_start_failed" if not thread._run_entered
                                        else "background_resource_cleanup_incomplete")
                    if controller is not None and isValid(controller):
                        controller._report_cleanup_blocked(code)
                    if code:
                        notice = self.notices.get(thread)
                        if notice is None:
                            notice = CleanupNotice(self, lambda thread=thread: self.retry(thread))
                            self.notices[thread] = notice
                        orphaned = controller is None or not isValid(controller)
                        if notice.dialog is None or notice.code != code or (orphaned and not notice.locked):
                            notice.present(code, closing=orphaned or self.barrier.quitting)
                    continue
                if controller is not None and isValid(controller):
                    controller._report_cleanup_blocked(None)
            if not thread.wait(0):
                continue  # finished may precede native thread-local teardown.
            self.jobs.pop(thread)
            notice = self.notices.pop(thread, None)
            if notice is not None:
                notice.clear()
            _ACTIVE_JOBS.discard(thread)
            if controller is not None:
                controller._complete_thread(thread, publish=isValid(controller))
            thread.deleteLater()
        if not self.jobs:
            self.timer.stop()
            self.barrier.forget(self)

    def retry(self, thread):
        entry = self.jobs.get(thread)
        if entry is None or entry[3] is None:
            return False
        resource = entry[3]
        if not thread._run_entered and thread.wait(0):
            try:
                thread.start()
            except BaseException:
                return False
        resource.retry_cleanup()
        return True


def _job_registry():
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Background jobs require a Qt application")
    registry = getattr(app, "_qt_job_registry", None)
    if registry is None or not isValid(registry):
        registry = _JobRegistry(app)
        app._qt_job_registry = registry
    return registry


class QtJobController(QObject):
    started = Signal(object)
    finished = Signal(object)
    idle = Signal(object)
    cleanup_blocked = Signal(object, str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        current_context_revision: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._current_context_revision = current_context_revision
        self._generation = 0
        self._thread: _JobThread | None = None
        self._request: JobRequest | None = None
        self._token: CancellationToken | None = None
        self._shutdown_requested = False
        self._owner_key = uuid.uuid4().hex
        self._registry = None
        self._resource = None
        self._cleanup_error_code = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None

    @property
    def active_request(self) -> JobRequest | None:
        return self._request

    @property
    def cleanup_complete(self) -> bool:
        return self._thread is None

    @property
    def cleanup_error_code(self):
        return self._cleanup_error_code

    def start(
        self,
        operation: str,
        execute: JobExecute,
        *,
        context_revision: str = "",
        timeout_seconds: float | None = None,
        resource: JobResource | None = None,
        job_id: str = "",
    ) -> JobRequest:
        normalized_operation = str(operation or "").strip()
        if not normalized_operation:
            raise ValueError("Background job operation is required.")
        if not callable(execute):
            raise TypeError("Background job execution port must be callable.")
        if resource is not None and (isinstance(resource, QObject)
                or not callable(getattr(resource, "request_stop", None))
                or not callable(getattr(resource, "retry_cleanup", None))):
            raise TypeError("Background resource requires a plain stop/retry ownership port")
        if self._shutdown_requested:
            raise RuntimeError("Background job controller is shutting down")
        if self.is_running:
            active = self._request.operation if self._request is not None else "unknown"
            raise RuntimeError(f"Background job {active!r} is already active.")
        timeout = None if timeout_seconds is None else float(timeout_seconds)
        if timeout is not None and timeout <= 0:
            raise ValueError("Background job timeout must be greater than zero.")

        self._generation += 1
        created = time.monotonic()
        request = JobRequest(
            job_id=job_id or str(uuid.uuid4()),
            operation=normalized_operation,
            generation=self._generation,
            context_revision=str(context_revision or ""),
            created_monotonic=created,
            deadline_monotonic=(created + timeout if timeout is not None else None),
        )
        token = CancellationToken(request)
        thread = _JobThread(request, token, execute, resource)
        registry = _job_registry()
        if self._registry is None:
            self._registry = registry
            self.destroyed.connect(
                lambda *_args, key=self._owner_key, registry=registry: registry.retire(key)
            )
        thread.finished.connect(registry.poll)

        try:
            self._resource = resource
            registry.retain(self, thread, token)
        except BaseException:
            self._resource = None
            thread.deleteLater()
            raise

        self._request = request
        self._token = token
        self._thread = thread
        self._cleanup_error_code = None
        try:
            thread.start()
        except BaseException:
            token.cancel("Background thread start failed.")
            if resource is not None:
                resource.request_stop()
            # A start may raise after starting: the original thread stays owned.
            registry.timer.start()
            raise
        self.started.emit(request)
        return request

    def cancel(self, reason: str = "Job was cancelled.") -> bool:
        if self._token is None or not self.is_running:
            return False
        self._token.cancel(reason)
        if self._resource is not None:
            self._resource.request_stop()
        return True

    def retry_cleanup(self) -> bool:
        if self._resource is None or self._thread is None:
            return False
        return self._registry.retry(self._thread)

    def _report_cleanup_blocked(self, code):
        if code == self._cleanup_error_code:
            return
        self._cleanup_error_code = code
        if code and self._request is not None and not self._shutdown_requested:
            self.cleanup_blocked.emit(self._request, code)

    @Slot()
    def request_shutdown(self) -> None:
        self._shutdown_requested = True
        self.cancel("Application is shutting down.")

    @Slot()
    def shutdown(self) -> None:
        self.request_shutdown()

    def _finalize_result(self, result: JobResult) -> JobResult:
        request = self._request
        if request is None or result.request.generation != request.generation:
            return self._stale_result(result, "A newer job generation is active.")
        if (
            result.status == JobStatus.SUCCEEDED
            and request.context_revision
            and self._current_context_revision is not None
        ):
            try:
                current = str(self._current_context_revision() or "")
            except Exception:
                logger.exception("Background job context observation failed")
                return self._stale_result(
                    result, "Job context revision could not be verified."
                )
            if current != request.context_revision:
                result = self._stale_result(
                    result,
                    "Job context revision changed before result delivery.",
                )
        return result

    @staticmethod
    def _stale_result(result: JobResult, message: str) -> JobResult:
        return JobResult(
            request=result.request,
            status=JobStatus.STALE,
            value=result.value if result.committed else None,
            committed=result.committed,
            error=JobError(JobErrorCode.STALE_RESULT, message),
            worker_thread_id=result.worker_thread_id,
            started_monotonic=result.started_monotonic,
            finished_monotonic=result.finished_monotonic,
            cancellation_latency_ms=result.cancellation_latency_ms,
        )

    def _complete_thread(self, thread, *, publish) -> None:
        request = self._request
        if self._thread is not thread:
            return
        result = thread.result if thread is not None else None
        if result is None and request is not None:
            logger.critical(
                "Background thread finished without a terminal result job_id=%s operation=%s",
                request.job_id,
                request.operation,
            )
            result = JobResult(
                request=request,
                status=JobStatus.FAILED,
                error=JobError(
                    JobErrorCode.EXECUTION_FAILED,
                    "Background thread finished without a terminal result.",
                ),
                finished_monotonic=time.monotonic(),
            )
        publish = publish and not self._shutdown_requested
        final_result = self._finalize_result(result) if publish and result is not None else None
        self._thread = None
        self._request = None
        self._token = None
        self._resource = None
        self._cleanup_error_code = None
        if final_result is not None:
            self.finished.emit(final_result)
        if publish and request is not None:
            self.idle.emit(request)
