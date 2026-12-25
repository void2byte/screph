"""Qt-free asynchronous owner of one blocking window provider.

GUI callers submit finite requests and poll tickets; they never wait for native
I/O. A single worker serializes provider calls. Selection edits invalidate old
results without cancelling the provider. Closing or failing the owner cancels
native work. Completed tickets belong to their callers, not to a session history.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
import re
import threading
import time
from typing import Literal

from .contracts import (
    CaptureBackendUnavailableError, CaptureCancelledError,
    CaptureFramePendingError, CaptureFrameTimeoutError,
    CaptureTargetUnavailableError,
)
from .window_contracts import MAX_WINDOW_ROWS, WindowFrame, WindowInfo, validate_frame_boundary
from .window_target import WindowReference
from .window_provider_protocol import WindowProvider, WindowProviderFactory


WindowOperation = Literal[
    "open", "reopen", "enumerate", "foreground", "resolve", "select", "capture", "suspend_capture",
]
WindowErrorKind = Literal["", "admission", "deadline", "stale", "pending", "target", "backend", "cancelled", "terminal"]
WindowResultValue = None | WindowInfo | WindowFrame | tuple[WindowInfo, ...]
MAX_WINDOW_SESSION_QUEUE = 64
DEFAULT_WINDOW_CAPTURE_TIMEOUT_S = 2.5
# Public request ceiling for the slow-machine fivefold maximum-wait profile.
# Callers still submit an absolute remaining deadline; polling stays unchanged.
MAX_WINDOW_SESSION_TIMEOUT = 150.0
_AUTHORITY = re.compile(r"[0-9a-f]{32}\Z")
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,95}\Z")


@dataclass(frozen=True, slots=True)
class WindowRequestResult:
    request_id: int
    operation: WindowOperation
    epoch: int
    selection_revision: int
    value: WindowResultValue = None
    error_code: str = ""
    error_kind: WindowErrorKind = ""
    terminal: bool = False

    @property
    def ok(self) -> bool:
        return not self.error_code


@dataclass(frozen=True, slots=True)
class WindowRequestTicket:
    request_id: int
    operation: WindowOperation
    epoch: int
    selection_revision: int
    deadline: float
    _lock: object = field(default_factory=threading.Lock, repr=False, compare=False)
    _result: list = field(default_factory=lambda: [None], repr=False, compare=False)
    _completed: object = field(default_factory=threading.Event, repr=False, compare=False)

    @property
    def done(self) -> bool:
        with self._lock:
            return self._result[0] is not None

    def poll(self) -> WindowRequestResult | None:
        """Return a ready result immediately, without invoking client callbacks."""
        with self._lock:
            return self._result[0]

    def wait(self, timeout: float) -> WindowRequestResult | None:
        """Return the result as soon as it is ready, or None after ``timeout`` seconds.

        A worker-thread caller waits here in short slices between its own
        cancellation checks instead of sleeping between ``poll`` calls. GUI
        callers keep polling: this method blocks its thread.
        """
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Window ticket wait must be finite and nonnegative")
        self._completed.wait(timeout)
        return self.poll()

    def _complete(self, result: WindowRequestResult) -> None:
        with self._lock:
            if self._result[0] is None:
                self._result[0] = result
        self._completed.set()


@dataclass(frozen=True, slots=True)
class _Request:
    ticket: WindowRequestTicket
    reference: WindowReference | None = None
    exclude_process_id: int | None = None
    cursor_capture: bool = False
    after_ns: int = 0
    frame_wait: float = 0.0


def _timeout(value: float) -> float:
    if (type(value) not in {int, float} or not math.isfinite(value)
            or not 0 <= value <= MAX_WINDOW_SESSION_TIMEOUT):
        raise ValueError(f"Window session timeout must be finite and between 0 and {MAX_WINDOW_SESSION_TIMEOUT:g} seconds")
    return float(value)


def _provider_error(exc: BaseException, error_codes: frozenset[str]) -> tuple[str, WindowErrorKind, bool]:
    code = getattr(exc, "code", None)
    if type(code) is not str or code not in error_codes:
        code = ""
    terminal = getattr(exc, "terminal", False) is True
    if isinstance(exc, CaptureFrameTimeoutError):
        return code or "window_request_timeout", "deadline", True
    if isinstance(exc, CaptureFramePendingError):
        return code or "window_frame_pending", "pending", terminal
    if isinstance(exc, CaptureTargetUnavailableError):
        return code or "window_target_unavailable", "target", terminal
    if isinstance(exc, CaptureBackendUnavailableError):
        return code or "window_backend_unavailable", "backend", terminal
    if isinstance(exc, CaptureCancelledError):
        return code or "window_provider_cancelled", "cancelled", True
    return code or "window_provider_failed", "terminal", True


class WindowCaptureSession:
    """One selection authority and one retained provider, with bounded admission.

    The injected factory must construct an inert provider. Its operations must
    honor their timeout; ``close() is True`` proves all native resources were
    released. No provider method, including snapshot, runs on a polling caller.
    Queue bounds exclude the single running request. At most one capture is
    queued or running; finished frames are held only by caller-owned tickets.
    """

    def __init__(
        self, *, provider_factory: WindowProviderFactory,
        max_pending_requests: int = 8, cleanup_timeout: float = 2.5,
    ):
        if not callable(provider_factory):
            raise ValueError("Window session requires an inert provider factory")
        if type(max_pending_requests) is not int or not 1 <= max_pending_requests <= MAX_WINDOW_SESSION_QUEUE:
            raise ValueError("Invalid window session queue bound")
        self._factory = provider_factory
        self._queue_limit = max_pending_requests
        self._cleanup_timeout = _timeout(cleanup_timeout)
        self._condition = threading.Condition(threading.RLock())
        self._shutdown = threading.Event()
        self._queue: deque[_Request] = deque()
        self._current: _Request | None = None
        self._thread: threading.Thread | None = None
        self._provider: WindowProvider | None = None
        self._state = "new"
        self._epoch = 0
        self._next_request_id = 0
        self._authority: str | None = None
        self._previous_authority: str | None = None
        self._error_codes: frozenset[str] = frozenset()
        self._selected: WindowReference | None = None
        self._selected_info: WindowInfo | None = None
        self._selection_revision = 0
        self._capture_pending = False
        self._capture_request_id: int | None = None
        self._stop_worker = False
        self._cleanup_complete = True
        self._cleanup_in_progress = False
        self._cleanup_error_code = ""
        self._error_code = ""

    def snapshot(self) -> dict:
        with self._condition:
            return {
                "state": self._state,
                "thread_alive": self._thread is not None and self._thread.is_alive(),
                "cleanup_complete": self._cleanup_complete,
                "error_code": self._error_code,
                "cleanup_error_code": self._cleanup_error_code,
                "cleanup_in_progress": self._cleanup_in_progress,
                "provider_retained": self._provider is not None,
                "epoch": self._epoch,
                "authority": self._authority,
                "selected_reference": self._selected,
                "selected_info": self._selected_info,
                "selection_revision": self._selection_revision,
                "queued_count": len(self._queue),
                "pending_count": len(self._queue) + int(self._current is not None),
                "capture_pending": self._capture_pending,
            }

    def _ticket_locked(self, operation, deadline):
        self._next_request_id += 1
        return WindowRequestTicket(
            self._next_request_id, operation, self._epoch,
            self._selection_revision, deadline,
        )

    def _finish(self, request, *, value=None, code="", kind="", terminal=False):
        ticket = request.ticket
        if ticket.operation == "capture" and self._capture_request_id == ticket.request_id:
            self._capture_pending = False
            self._capture_request_id = None
        ticket._complete(WindowRequestResult(
            ticket.request_id, ticket.operation, ticket.epoch,
            ticket.selection_revision, value, code, kind, terminal,
        ))

    def _reject_locked(self, ticket, code, kind="admission", *, terminal=False):
        self._finish(_Request(ticket), code=code, kind=kind, terminal=terminal)
        return ticket

    def _admit_locked(self, request):
        if request.ticket.operation == "capture" and self._capture_pending:
            return self._reject_locked(request.ticket, "window_capture_busy")
        if len(self._queue) >= self._queue_limit:
            terminal = request.ticket.operation == "suspend_capture"
            ticket = self._reject_locked(request.ticket, "window_queue_full", terminal=terminal)
            if terminal:
                self._fail_locked("window_queue_full")
            return ticket
        if request.ticket.operation == "capture":
            self._capture_pending = True
            self._capture_request_id = request.ticket.request_id
        self._queue.append(request)
        self._condition.notify_all()
        return request.ticket

    def _unavailable_locked(self):
        if self._shutdown.is_set():
            return "window_session_closed"
        if self._state == "failed":
            return "window_reopen_required"
        if self._state not in {"opening", "active"}:
            return "window_open_required"
        return ""

    def _drop_stale_selection_locked(self):
        retained = deque()
        while self._queue:
            request = self._queue.popleft()
            if (request.ticket.operation in {"select", "capture"}
                    and request.ticket.selection_revision != self._selection_revision):
                self._finish(request, code="window_selection_changed", kind="stale")
            else:
                retained.append(request)
        self._queue = retained

    def _drain_locked(self, code, kind):
        while self._queue:
            request = self._queue.popleft()
            self._finish(request, code=code, kind=kind)

    def _invalidate_selection_locked(self):
        self._selected = None
        self._selected_info = None
        self._selection_revision += 1

    def _fail_locked(self, code):
        self._error_code = self._error_code or code
        self._state = "closed" if self._shutdown.is_set() else "failed"
        self._authority = None
        self._invalidate_selection_locked()
        self._stop_worker = True
        self._drain_locked("window_epoch_failed", "stale")
        self._condition.notify_all()

    def _launch_locked(self, ticket):
        self._cleanup_complete = False
        self._error_codes = frozenset()
        self._stop_worker = False
        self._queue.append(_Request(ticket))
        thread = None
        try:
            thread = threading.Thread(target=self._run, name="ScrephWindowCapture", daemon=True)
            self._thread = thread
            thread.start()
        except Exception:
            self._finish(_Request(ticket), code="window_worker_start_failed", kind="terminal", terminal=True)
            self._fail_locked("window_worker_start_failed")
            if (thread is None or not thread.is_alive()) and self._provider is None:
                self._cleanup_complete = True
        return ticket

    def open(self, *, timeout=2.5) -> WindowRequestTicket:
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            if self._state != "new" or self._shutdown.is_set():
                ticket = self._ticket_locked("open", deadline)
                code = ("window_session_closed" if self._shutdown.is_set()
                        else "window_reopen_required" if self._state == "failed"
                        else "window_already_open")
                return self._reject_locked(ticket, code)
            self._epoch += 1
            self._state = "opening"
            return self._launch_locked(self._ticket_locked("open", deadline))

    def reopen(self, *, timeout=2.5) -> WindowRequestTicket:
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            ticket = self._ticket_locked("reopen", deadline)
            if self._shutdown.is_set():
                return self._reject_locked(ticket, "window_session_closed")
            if self._state != "failed":
                return self._reject_locked(ticket, "window_reopen_not_required")
            if (self._cleanup_complete is not True or self._provider is not None
                    or self._thread is not None and self._thread.is_alive()):
                return self._reject_locked(ticket, "window_cleanup_incomplete")
            self._epoch += 1
            self._invalidate_selection_locked()
            self._error_code = self._cleanup_error_code = ""
            self._state = "opening"
            # Retain the admission's identity but stamp the newly owned epoch.
            ticket = WindowRequestTicket(ticket.request_id, "reopen", self._epoch,
                                         self._selection_revision, deadline)
            return self._launch_locked(ticket)

    def _submit(self, operation, *, timeout, reference=None, exclude_process_id=None,
                cursor_capture=False, expected_selection=None, after_ns=0, frame_wait=0.0):
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            ticket = self._ticket_locked(operation, deadline)
            unavailable = self._unavailable_locked()
            if unavailable:
                return self._reject_locked(ticket, unavailable)
            if operation == "capture":
                if expected_selection is not None:
                    epoch, revision, expected_reference = expected_selection
                    if epoch != self._epoch:
                        return self._reject_locked(ticket, "window_epoch_changed", "stale")
                    if revision != self._selection_revision or expected_reference != self._selected:
                        return self._reject_locked(ticket, "window_selection_changed", "stale")
                reference = self._selected
                if reference is None:
                    return self._reject_locked(ticket, "window_selection_required")
            return self._admit_locked(_Request(ticket, reference, exclude_process_id, cursor_capture,
                                               after_ns, frame_wait))

    @staticmethod
    def _exclude_process(value):
        if value is not None and (type(value) is not int or not 0 <= value < 2**32):
            raise ValueError("Invalid excluded window process identifier")

    @staticmethod
    def _reference(value):
        if not isinstance(value, WindowReference):
            raise ValueError("Window operation requires a live typed reference")

    def enumerate_windows(self, exclude_process_id=None, *, timeout=2.5) -> WindowRequestTicket:
        self._exclude_process(exclude_process_id)
        return self._submit("enumerate", timeout=timeout, exclude_process_id=exclude_process_id)

    def foreground_window(self, exclude_process_id=None, *, timeout=2.5) -> WindowRequestTicket:
        self._exclude_process(exclude_process_id)
        return self._submit("foreground", timeout=timeout, exclude_process_id=exclude_process_id)

    def resolve(self, reference: WindowReference, *, timeout=2.5) -> WindowRequestTicket:
        self._reference(reference)
        return self._submit("resolve", timeout=timeout, reference=reference)

    def select(self, reference: WindowReference | None, *, timeout=2.5) -> WindowRequestTicket:
        if reference is not None:
            self._reference(reference)
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            if self._shutdown.is_set() or reference is not None and self._state != "active":
                ticket = self._ticket_locked("select", deadline)
                return self._reject_locked(ticket, self._unavailable_locked() or "window_not_ready")
            self._invalidate_selection_locked()
            self._drop_stale_selection_locked()
            ticket = self._ticket_locked("select", deadline)
            if reference is None:
                self._finish(_Request(ticket))
                return ticket
            return self._admit_locked(_Request(ticket, reference))

    def capture(
        self, *, cursor_capture=False, timeout=DEFAULT_WINDOW_CAPTURE_TIMEOUT_S,
        expected_epoch=None, expected_selection_revision=None, expected_reference=None, after_ns=0,
        frame_wait=0.0,
    ) -> WindowRequestTicket:
        """Queue one capture of the selected window.

        ``frame_wait`` (seconds, at most one) lets the provider wait for a frame
        newer than ``after_ns`` inside this request instead of reporting
        ``frame_not_newer`` at once; it is bounded by half of ``timeout``.
        """
        validate_frame_boundary(after_ns)
        if type(cursor_capture) is not bool:
            raise ValueError("Window cursor capture must be boolean")
        if (type(frame_wait) not in {int, float} or not math.isfinite(frame_wait)
                or not 0 <= frame_wait <= 1):
            raise ValueError("Window frame wait must be finite and at most one second")
        expectation = (expected_epoch, expected_selection_revision, expected_reference)
        if any(value is not None for value in expectation):
            if (type(expected_epoch) is not int or expected_epoch <= 0
                    or type(expected_selection_revision) is not int or expected_selection_revision <= 0):
                raise ValueError("Guarded window capture requires an epoch and selection revision")
            self._reference(expected_reference)
        else:
            expectation = None
        return self._submit("capture", timeout=timeout, cursor_capture=cursor_capture,
                            expected_selection=expectation, after_ns=after_ns,
                            frame_wait=float(frame_wait))

    def suspend_capture(self, *, timeout=2.5) -> WindowRequestTicket:
        """Queue acquisition release while retaining selection and provider claims."""
        return self._submit("suspend_capture", timeout=timeout)

    def request_close(self) -> None:
        with self._condition:
            if self._shutdown.is_set():
                return
            self._shutdown.set()
            self._stop_worker = True
            self._authority = None
            self._invalidate_selection_locked()
            self._state = "closing"
            self._drain_locked("window_session_closed", "cancelled")
            if self._thread is None or not self._thread.is_alive():
                self._state = "closed"
                if self._provider is None:
                    self._cleanup_complete = True
            self._condition.notify_all()

    def retry_cleanup(self, *, timeout=2.5) -> bool:
        """Admit one explicit cleanup retry without waiting on the caller."""
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            if (self._provider is None or self._cleanup_complete
                    or self._cleanup_in_progress
                    or self._thread is not None and self._thread.is_alive()):
                return False
            self._cleanup_in_progress = True
            try:
                thread = threading.Thread(
                    target=self._retry_cleanup, args=(deadline,),
                    name="ScrephWindowCleanup", daemon=True,
                )
                self._thread = thread
                thread.start()
            except Exception:
                self._cleanup_in_progress = False
                self._cleanup_error_code = "window_cleanup_worker_start_failed"
                self._error_code = self._error_code or self._cleanup_error_code
                return False
            return True

    def _valid_window(self, window):
        if not isinstance(window, WindowInfo) or window.reference.authority != self._authority:
            raise ValueError("Invalid provider window metadata")
        return window

    def _cancelled(self):
        with self._condition:
            return self._shutdown.is_set() or self._stop_worker

    def _invoke(self, request, remaining):
        operation = request.ticket.operation
        provider = self._provider
        options = {"timeout": remaining, "cancelled": self._cancelled}
        if operation in {"open", "reopen"}:
            provider = self._factory()
            with self._condition:
                self._provider = provider  # Publish ownership before native open.
            if provider is None:
                raise ValueError("Inert provider factory returned no owner")
            codes = provider.error_codes
            if (type(codes) is not frozenset or len(codes) > 256
                    or any(type(code) is not str or _ERROR_CODE.fullmatch(code) is None for code in codes)):
                raise ValueError("Provider must declare a bounded finite error catalogue")
            self._error_codes = codes
            if self._cancelled():
                raise CaptureCancelledError()
            remaining = request.ticket.deadline - time.monotonic()
            if remaining <= 0:
                raise CaptureFrameTimeoutError()
            provider.open(timeout=remaining, cancelled=self._cancelled)
            authority = provider.authority
            if (type(authority) is not str or _AUTHORITY.fullmatch(authority) is None
                    or authority == self._previous_authority):
                raise ValueError("Provider did not establish a fresh epoch")
            with self._condition:
                if not self._stop_worker:
                    self._authority = self._previous_authority = authority
                    self._state = "active"
            return None
        if provider is None:
            raise ValueError("Window provider owner is missing")
        if request.reference is not None and request.reference.authority != self._authority:
            raise CaptureTargetUnavailableError()
        if operation == "suspend_capture":
            if provider.suspend_capture(**options) is not None:
                raise ValueError("Invalid provider acquisition suspension acknowledgement")
            return None
        if operation == "enumerate":
            windows = provider.enumerate_windows(request.exclude_process_id, **options)
            if not isinstance(windows, (list, tuple)) or len(windows) > MAX_WINDOW_ROWS:
                raise ValueError("Invalid provider window catalogue")
            rows = tuple(self._valid_window(window) for window in windows)
            if len({window.reference for window in rows}) != len(rows):
                raise ValueError("Duplicate provider window claims")
            return rows
        if operation == "foreground":
            window = provider.foreground_window(request.exclude_process_id, **options)
            return self._valid_window(window) if window is not None else None
        if operation in {"resolve", "select"}:
            window = self._valid_window(provider.resolve(request.reference, **options))
            if window.reference != request.reference:
                raise ValueError("Provider resolved a different window claim")
            return window
        if operation == "capture":
            frame = provider.capture(request.reference, cursor_capture=request.cursor_capture,
                                     after_ns=request.after_ns, frame_wait=request.frame_wait, **options)
            if not isinstance(frame, WindowFrame) or frame.window.reference != request.reference:
                raise ValueError("Provider captured a different window claim")
            self._valid_window(frame.window)
            if frame.packet.captured_at_ns <= request.after_ns:
                raise ValueError("Provider captured a frame outside the requested native-clock boundary")
            return frame
        raise ValueError("Unknown window session operation")

    def _execute(self, request):
        with self._condition:
            if (request.ticket.operation in {"select", "capture"}
                    and request.ticket.selection_revision != self._selection_revision):
                self._finish(request, code="window_selection_changed", kind="stale")
                return
        remaining = request.ticket.deadline - time.monotonic()
        if remaining <= 0:
            with self._condition:
                terminal = request.ticket.operation in {"open", "reopen", "suspend_capture"}
                self._finish(request, code="window_request_expired", kind="deadline", terminal=terminal)
                if terminal:
                    self._fail_locked("window_request_expired")
            return
        try:
            value = self._invoke(request, remaining)
            if time.monotonic() >= request.ticket.deadline:
                raise CaptureFrameTimeoutError()
            code, kind, terminal = "", "", False
        except BaseException as exc:
            value = None
            code, kind, terminal = _provider_error(exc, self._error_codes)
            terminal = terminal or request.ticket.operation in {"open", "reopen", "suspend_capture"}
        with self._condition:
            if self._shutdown.is_set():
                self._finish(request, code="window_session_closed", kind="cancelled", terminal=True)
                return
            if terminal:
                self._finish(request, code=code, kind=kind, terminal=True)
                self._fail_locked(code)
                return
            if self._stop_worker:
                self._finish(request, code="window_epoch_failed", kind="stale")
                return
            if (request.ticket.operation in {"select", "capture"}
                    and request.ticket.selection_revision != self._selection_revision):
                self._finish(request, code="window_selection_changed", kind="stale")
                return
            if not code and request.ticket.operation == "select":
                self._selected = request.reference
                self._selected_info = value
            elif (request.reference == self._selected and request.reference is not None
                  and request.ticket.epoch == self._epoch
                  and request.ticket.selection_revision == self._selection_revision):
                if not code and request.ticket.operation == "resolve":
                    self._selected_info = value
                elif not code and request.ticket.operation == "capture":
                    self._selected_info = value.window
                elif kind == "target":
                    self._invalidate_selection_locked()
                    self._drop_stale_selection_locked()
            self._finish(request, value=value, code=code, kind=kind)

    def _cleanup_provider(self, timeout):
        with self._condition:
            provider = self._provider
            self._cleanup_in_progress = True
        code = ""
        try:
            complete = provider is None or provider.close(timeout=timeout) is True
            if not complete:
                code = "window_cleanup_incomplete"
        except BaseException:
            complete, code = False, "window_cleanup_failed"
        with self._condition:
            self._cleanup_complete = complete
            self._cleanup_in_progress = False
            if complete:
                self._provider = None
            else:
                self._cleanup_error_code = code
                self._error_code = self._error_code or code
            if self._shutdown.is_set():
                self._state = "closed"

    def _retry_cleanup(self, deadline):
        self._cleanup_provider(max(0.0, deadline - time.monotonic()))

    def _run(self):
        try:
            while True:
                with self._condition:
                    while not self._queue and not self._stop_worker:
                        self._condition.wait()
                    if self._stop_worker:
                        break
                    request = self._queue.popleft()
                    self._current = request
                self._execute(request)
                with self._condition:
                    self._current = None
                request = None  # Do not retain a completed ticket while idle.
        except BaseException:
            with self._condition:
                if self._current is not None:
                    self._finish(self._current, code="window_worker_failed", kind="terminal", terminal=True)
                self._fail_locked("window_worker_failed")
        finally:
            with self._condition:
                self._drain_locked("window_session_closed" if self._shutdown.is_set() else "window_epoch_failed",
                                   "cancelled" if self._shutdown.is_set() else "stale")
                self._current = None
                self._capture_pending = False
                self._capture_request_id = None
            self._cleanup_provider(self._cleanup_timeout)
