"""Nonblocking desktop capture facade with one native resource owner thread."""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass
from typing import Callable

from .contracts import (
    CaptureBackendError, CaptureBackendUnavailableError, CaptureFramePendingError,
    CaptureFrameTimeoutError, CaptureTarget, FramePacket, PhysicalRect,
)
from .mss_backend import MssRegionCaptureBackend
from screph_process import platform_support
from screph_process.platform_support import (
    supports_screen_capture,
    default_desktop_capture_backend, screen_capture_unavailable_reason,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


def desktop_backend_factory(backend_id: str) -> Callable:
    if not supports_screen_capture():
        raise CaptureBackendUnavailableError(
            screen_capture_unavailable_reason()
        )
    if backend_id == "windows-capture-desktop":
        if platform_support.current_platform() != "windows":
            raise CaptureBackendUnavailableError(translate(
                "CaptureMessages",
                "Windows Graphics Capture доступен только в Windows.",
            ))
        from .wgc_desktop_backend import WgcDesktopCaptureBackend
        return WgcDesktopCaptureBackend
    if backend_id == "x11":
        if platform_support.current_platform() != "linux":
            raise CaptureBackendUnavailableError(translate(
                "CaptureMessages",
                "Захват X11 доступен только в Linux.",
            ))
        from .x11_desktop_backend import X11DesktopCaptureBackend
        return X11DesktopCaptureBackend
    if backend_id == "mss":
        return MssRegionCaptureBackend
    raise ValueError(f"Unknown desktop capture backend: {backend_id}")


@dataclass(frozen=True)
class _Request:
    target: CaptureTarget
    fps: int
    revision: int


class DesktopCaptureSession:
    """Keep only the latest owned packet; never call native I/O from the UI.

    Requests replace the previous target atomically. Old-target results cannot
    cross that boundary, including completion of a slow prepare or recovery.
    Stop failure retains the native owner for an explicit cleanup retry.
    """

    def __init__(
        self, *, target_fps: int = 60,
        backend_id: str | None = None,
        backend_factory: Callable | None = None,
        stop_timeout_seconds: float = 2.0,
    ) -> None:
        if not math.isfinite(stop_timeout_seconds) or stop_timeout_seconds <= 0:
            raise ValueError("Desktop capture stop timeout must be finite and positive")
        self._backend_id = backend_id or default_desktop_capture_backend()
        self._backend_factory = backend_factory or desktop_backend_factory(self._backend_id)
        self._fps = max(1, int(target_fps))
        self._stop_timeout = stop_timeout_seconds
        self._condition = threading.Condition()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._request: _Request | None = None
        self._revision = 0
        self._packet: FramePacket | None = None
        self._error: Exception | None = None
        self._close_error: str = ""
        self._close_attempt = 0
        self._state = "stopped"
        self._backend_diagnostics: dict = {}
        self._restarts = 0

    @property
    def backend_id(self) -> str:
        return self._backend_id

    def select_backend(self, backend_id: str) -> None:
        """An explicit user choice, only after releasing the previous owner."""
        factory = desktop_backend_factory(backend_id)
        self.close()
        self._backend_factory = factory
        self._backend_id = backend_id
        self._backend_diagnostics = {}

    def prepare_rect(
        self, rect: PhysicalRect, *, source_kind="region", source_id="",
    ) -> bool:
        target = CaptureTarget(kind=source_kind, rect=rect, source_id=source_id)
        with self._condition:
            if self._cancel.is_set():
                raise CaptureBackendError(translate(
                    "CaptureMessages",
                    "Предыдущая desktop session ещё останавливается.",
                ))
            if self._error is not None:
                raise self._error
            if self._request is None or self._request.target != target:
                self._replace_request(target)
            if self._thread is None:
                thread = threading.Thread(
                    target=self._run, name="ScrephDesktopCapture", daemon=True,
                )
                self._thread = thread
                try:
                    thread.start()
                except Exception:
                    self._thread = None
                    self._request = None
                    self._state = "stopped"
                    raise
            return self._packet is not None

    def _replace_request(self, target: CaptureTarget) -> None:
        self._revision += 1
        self._request = _Request(target, self._fps, self._revision)
        self._packet = None
        self._oldest_captured_at_ns = None
        self._state = "starting"
        self._condition.notify_all()

    def set_target_fps(self, target_fps: int) -> None:
        fps = max(1, int(target_fps))
        with self._condition:
            if fps != self._fps:
                self._fps = fps
                if self._request is not None and not self._cancel.is_set():
                    self._replace_request(self._request.target)

    def capture_rect(
        self, rect: PhysicalRect, *, source_kind="region", source_id="", after_ns=0,
    ) -> FramePacket | None:
        if type(after_ns) is not int or after_ns < 0:
            raise ValueError("A native nonnegative capture boundary is required")
        self.prepare_rect(rect, source_kind=source_kind, source_id=source_id)
        with self._condition:
            if self._error is not None:
                raise self._error
            if after_ns and (self._oldest_captured_at_ns is None or self._oldest_captured_at_ns <= after_ns):
                return None
            return self._packet

    def _run(self) -> None:
        backend = None
        try:
            backend = self._backend_factory(cancel_event=self._cancel)
            applied = None
            retries = 0
            while not self._cancel.is_set():
                with self._condition:
                    request = self._request
                if request is None:
                    break
                try:
                    if applied != request:
                        backend.close()
                        backend.set_target_fps(request.fps)
                        backend.prepare_rect(
                            request.target.rect, source_kind=request.target.kind,
                            source_id=request.target.source_id,
                        )
                        applied = request
                    packet = backend.latest_frame()
                except CaptureFramePendingError:
                    self._publish(request, packet=None, state="recovering")
                except CaptureFrameTimeoutError:
                    with self._condition:
                        superseded = request != self._request
                    if superseded:
                        retries = 0
                        continue
                    if retries >= 1:
                        raise
                    retries += 1
                    self._restarts += 1
                    self._publish(request, packet=None, state="recovering")
                    logger.warning("Restarting %s for the same target after frame timeout: %s", self._backend_id, request.target)
                    backend.close()
                    applied = None
                    if self._cancel.wait(0.1):
                        break
                    continue
                except Exception:
                    with self._condition:
                        superseded = request != self._request
                    if not superseded:
                        raise
                    applied = None
                    retries = 0
                    continue
                else:
                    retries = 0
                    diagnostics = backend.get_diagnostics()
                    oldest = diagnostics.get("oldest_captured_at_ns", packet.captured_at_ns)
                    self._publish(request, packet=packet, state="running", oldest=oldest)
                with self._condition:
                    self._backend_diagnostics = backend.get_diagnostics()
                    if self._request == request and not self._cancel.is_set():
                        self._condition.wait(1.0 / request.fps)
        except Exception as exc:
            with self._condition:
                if not self._cancel.is_set():
                    self._error = exc
                    self._packet = None
                    self._state = "failed"
                    logger.exception("Desktop capture session failed")
        finally:
            if backend is not None:
                self._release_backend(backend)
            with self._condition:
                self._packet = None
                if self._error is None:
                    self._state = "stopped"
                self._condition.notify_all()

    def _publish(self, request: _Request, *, packet, state, oldest=None) -> None:
        with self._condition:
            if self._request == request and not self._cancel.is_set():
                self._packet = packet
                self._oldest_captured_at_ns = oldest
                self._state = state

    def _release_backend(self, backend) -> None:
        while True:
            with self._condition:
                attempt = self._close_attempt
            try:
                backend.close()
            except Exception as exc:
                with self._condition:
                    self._close_error = str(exc)
                    self._state = "stop_failed"
                    self._backend_diagnostics = backend.get_diagnostics()
                    self._condition.notify_all()
                    self._condition.wait_for(lambda: self._close_attempt != attempt)
            else:
                with self._condition:
                    self._close_error = ""
                    self._backend_diagnostics = backend.get_diagnostics()
                return

    def request_close(self, *_args) -> None:
        """Cancellation safe for QObject.destroyed; captures no Qt objects."""
        with self._condition:
            self._cancel.set()
            self._packet = None
            self._request = None
            self._close_attempt += 1
            self._condition.notify_all()

    def close(self) -> None:
        self.request_close()
        thread = self._thread
        if thread is not None:
            thread.join(self._stop_timeout)
            if thread.is_alive():
                raise CaptureBackendError(
                    self._close_error or translate(
                        "CaptureMessages",
                        "Desktop capture worker ещё останавливается.",
                    )
                )
        with self._condition:
            self._thread = None
            self._error = None
            self._close_error = ""
            self._state = "stopped"
            self._cancel.clear()

    def get_diagnostics(self) -> dict:
        with self._condition:
            return {
                "backend": self._backend_id,
                **self._backend_diagnostics, "state": self._state,
                "owner_thread_alive": bool(self._thread and self._thread.is_alive()),
                "request_revision": self._revision,
                "recovery_restarts": self._restarts,
                "error": str(self._error or ""), "cleanup_error": self._close_error,
            }
