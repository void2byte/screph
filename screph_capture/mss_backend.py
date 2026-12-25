"""MSS backend for regions in physical virtual-desktop coordinates."""

from __future__ import annotations

import importlib
import threading
import time
from typing import Callable
from screph_process.platform_support import supports_screen_capture, screen_capture_unavailable_reason

from .contracts import (
    CaptureBackendError,
    CaptureBackendUnavailableError,
    CaptureCancelledError,
    CaptureCapabilities,
    CaptureTarget,
    CaptureTargetUnavailableError,
    FramePacket,
    PhysicalRect,
)
from screph_process.messages import translate


class MssRegionCaptureBackend:
    """Capture arbitrary virtual-desktop regions through Python MSS."""

    capabilities = CaptureCapabilities(
        backend_name="mss",
        supports_regions=True,
        supports_monitors=True,
        supports_cursor_toggle=False,
    )

    def __init__(
        self, *, mss_factory: Callable[[], object] | None = None,
        cancel_event: threading.Event | None = None,
    ):
        self._mss_factory = mss_factory
        self._session = None
        self._session_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._sequence = 0
        self._cancel = cancel_event if cancel_event is not None else threading.Event()
        self._target: CaptureTarget | None = None
        self._first_frame: FramePacket | None = None

    def set_target_fps(self, target_fps: int) -> None:
        # MSS is sampled by DesktopCaptureSession's paced owner loop.
        if target_fps <= 0:
            raise ValueError("Capture FPS must be positive")

    def prepare_rect(self, rect: PhysicalRect, *, source_kind="region", source_id="") -> None:
        target = CaptureTarget(kind=source_kind, rect=rect, source_id=source_id)
        if target != self._target:
            self._first_frame = self.capture(target)
            self._target = target

    def latest_frame(self) -> FramePacket:
        if self._first_frame is not None:
            packet, self._first_frame = self._first_frame, None
            return packet
        if self._target is None:
            raise CaptureBackendError("MSS capture session is not prepared")
        return self.capture(self._target)

    def _load_factory(self) -> Callable[[], object]:
        if self._mss_factory is not None:
            return self._mss_factory
        if not supports_screen_capture():
            raise CaptureBackendUnavailableError(screen_capture_unavailable_reason())
        try:
            module = importlib.import_module("mss")
        except ImportError as exc:
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "Backend MSS не установлен. Установите зависимость mss.",
                )
            ) from exc
        self._mss_factory = module.mss
        return self._mss_factory

    def ensure_available(self) -> None:
        self._load_factory()

    def _get_session(self):
        with self._lock:
            self._check_session_thread()
            if self._session is None:
                self._session = self._load_factory()()
                self._session_thread = threading.current_thread()
            return self._session

    def _check_session_thread(self) -> None:
        if self._session is not None and self._session_thread is not threading.current_thread():
            raise CaptureBackendError("MSS must be used and closed on its capture thread")

    def capture_rect(
        self,
        rect: PhysicalRect,
        *,
        source_kind: str = "region",
        source_id: str = "",
    ) -> FramePacket:
        if self._cancel.is_set():
            raise CaptureCancelledError(translate("CaptureMessages", "Захват экрана отменён"))
        if source_kind not in {"region", "monitor"}:
            raise CaptureTargetUnavailableError(
                f"MSS does not support source kind {source_kind!r}"
            )

        session = self._get_session()
        if source_kind == "monitor":
            from .desktop_targets import get_monitor_by_device_name
            # A fresh target probe is required: MSS caches session.monitors.
            if get_monitor_by_device_name(source_id).rect != rect:
                raise CaptureTargetUnavailableError(translate(
                    "CaptureMessages",
                    "Геометрия выбранного монитора изменилась",
                ))
        try:
            captured_at_ns, pixels = self._grab(session, rect)
        except CaptureTargetUnavailableError:
            raise
        except Exception as exc:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "{backend_name} не смог захватить область ({left}, {top}, {width}, "
                    "{height}): {exc}",
                ).format(
                    backend_name=self.capabilities.backend_name.upper(),
                    left=rect.left,
                    top=rect.top,
                    width=rect.width,
                    height=rect.height,
                    exc=exc,
                )
            ) from exc
        self._sequence += 1
        return FramePacket(
            sequence=self._sequence,
            captured_at_ns=captured_at_ns,
            width=rect.width,
            height=rect.height,
            stride=rect.width * 4,
            pixels=pixels,
            source_kind=source_kind,
            source_id=source_id
            or f"{rect.left},{rect.top},{rect.width},{rect.height}",
        )

    def _grab(self, session, rect: PhysicalRect) -> tuple[int, bytes]:
        """(monotonic time, opaque BGRA8) of exactly this rectangle."""
        screenshot = session.grab({"left": rect.left, "top": rect.top,
                                   "width": rect.width, "height": rect.height})
        width = int(screenshot.width)
        height = int(screenshot.height)
        if width != rect.width or height != rect.height:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "Размер кадра MSS не совпадает с физической областью захвата: "
                    "{width}x{height} вместо {width2}x{height2}",
                ).format(width=width, height=height, width2=rect.width, height2=rect.height)
            )
        # MSS/GDI pixels do not carry meaningful alpha. Publish opaque
        # BGRA for Qt and program consumers.
        pixels = bytearray(screenshot.bgra)
        pixels[3::4] = b"\xff" * (width * height)
        return time.monotonic_ns(), bytes(pixels)

    def capture(self, target: CaptureTarget) -> FramePacket:
        if target.rect is None:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "Для цели {kind!r} не задан физический прямоугольник",
                ).format(kind=target.kind)
            )
        return self.capture_rect(
            target.rect,
            source_kind=target.kind,
            source_id=target.source_id,
        )

    def close(self) -> None:
        with self._lock:
            self._check_session_thread()
            self._target = None
            self._first_frame = None
            if self._session is not None:
                self._session.close()
                self._session = None
                self._session_thread = None

    def get_diagnostics(self) -> dict:
        with self._lock:
            return {
                "backend": self.capabilities.backend_name,
                "state": "running" if self._session is not None else "stopped",
                "latest_sequence": self._sequence,
                "thread_id": self._session_thread.ident if self._session_thread else None,
            }
