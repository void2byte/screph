"""Image-sequence capture using async desktop and shared window owners."""
from __future__ import annotations

import logging
import os
from typing import Optional

from PySide6.QtCore import QCoreApplication, QRect, QTimer
from PySide6.QtGui import QPixmap

from screph_capture.window_capture_usage import WindowCaptureUsage
from screph_capture.window_capture_polling import (
    request_window_open, window_frame_context, window_result_current, window_result_error,
)
from screph_capture.contracts import (
    CaptureBackendError, CaptureBackendUnavailableError, CaptureTargetUnavailableError, PhysicalRect,
)
from screph_capture.desktop_capture_session import DesktopCaptureSession
from screph_capture.desktop_targets import get_monitor_by_device_name, get_monitor_for_physical_rect
from ..backends.qt_coordinates import qt_logical_rect_to_physical
from ..backends.qt_frames import frame_packet_to_pixmap
from screph_capture.window_contracts import WindowInfo
from ..domain.capture_settings import normalize_capture_scope_mode
from .simple.simple_capture_processor import CaptureSettings, SimpleCaptureProcessor
from screph_process.platform_support import supports_screen_capture, capture_scope_supported
from ..platform_messages import screen_capture_unavailable_message

logger = logging.getLogger(__name__)


class NativeCaptureProcessor(SimpleCaptureProcessor):
    """GUI polling never invokes a blocking native window provider."""

    def __init__(self, settings: Optional[CaptureSettings] = None, *, capture_settings,
                 desktop_session=None, window_session=None, window_usage=None, reuse_latest_window_frame=False):
        super().__init__(settings)
        self.capture_settings = capture_settings
        self._desktop_session = desktop_session or DesktopCaptureSession(
            target_fps=max(1, int(getattr(self.settings, "fps", 60))),
        )
        self.destroyed.connect(self._desktop_session.request_close)
        # CaptureController and its QApplication registry own this exact session.
        self.window_capture_session = window_session
        self.window_capture_usage = window_usage or (WindowCaptureUsage(window_session) if window_session is not None else None)
        self._usage_owner = {"token": None}
        self.destroyed.connect(
            lambda *_args, usage=self.window_capture_usage, owner=self._usage_owner:
            usage.release(owner.pop("token", None)) if usage is not None else None
        )
        self._last_cursor_capture = bool(capture_settings.capture_scope_settings.window_capture_cursor)
        scope_changed = getattr(capture_settings, "capture_scope_settings_changed", None)
        if scope_changed is not None:
            scope_changed.connect(self._on_scope_settings_changed)
        self._open_ticket = self._foreground_ticket = self._select_ticket = self._capture_ticket = None
        self._ready_window_frame = None
        self._ready_window_revision = None
        self._window_poll_error = None
        self._reuse_latest_window_frame = bool(reuse_latest_window_frame)
        self._window_timer = QTimer(self)
        self._window_timer.setInterval(15 if reuse_latest_window_frame else max(15, int(1000 / self.settings.fps)))
        self._window_timer.timeout.connect(self._window_tick)
        self._foreground_info = None
        self._last_window_info = None
        self._reported_states = set()
        self._last_scope_mode = ""
        self._last_frame_context = {}
        self._last_desktop_target = self._retry_desktop_target = None

    @property
    def desktop_backend_id(self):
        if self.capture_scope_mode in {"selected_region", "selected_monitor", "active_monitor"}:
            return self._desktop_session.backend_id
        return None

    @property
    def capture_scope_mode(self):
        return normalize_capture_scope_mode(self.capture_settings.capture_scope_settings.mode)

    def select_retry_backend(self, backend_id):
        target = self._last_desktop_target
        self.stop_capture()
        if backend_id is not None:
            self._desktop_session.select_backend(backend_id)
            self._retry_desktop_target = target if self.capture_scope_mode == "active_monitor" else None

    def update_settings(self, settings):
        super().update_settings(settings)
        self._desktop_session.set_target_fps(max(1, int(settings.fps)))
        self._window_timer.setInterval(15 if self._reuse_latest_window_frame else max(15, int(1000 / settings.fps)))

    def _require_desktop_integration(self):
        if not supports_screen_capture():
            raise CaptureBackendUnavailableError(screen_capture_unavailable_message())
        if not capture_scope_supported(self.capture_scope_mode):
            raise CaptureTargetUnavailableError(self.tr(
                "Выбранная область захвата не поддерживается на этой платформе: {mode}"
            ).format(mode=self.capture_scope_mode))

    def _window_ready(self):
        session = self.window_capture_session
        if session is None:
            raise CaptureTargetUnavailableError(self.tr("Сеанс окна недоступен. Откройте панель захвата заново."))
        if self._open_ticket is None:
            self._open_ticket = request_window_open(session)
        if self._open_ticket is not None:
            result = self._open_ticket.poll()
            if result is None:
                return False
            self._open_ticket = None
            if not result.ok:
                raise window_result_error(result)
        state = session.snapshot()["state"]
        if state == "opening":
            return False
        if state != "active":
            raise CaptureBackendUnavailableError(self.tr(
                "Сеанс окна завершён. Обновите список и выберите окно заново."
            ))
        return True

    def _ambient_window_ready(self, mode):
        """Observe a fresh foreground claim; own-app focus keeps the last one."""
        session = self.window_capture_session
        if self._select_ticket is not None:
            result = self._select_ticket.poll()
            if result is None:
                return False
            self._select_ticket = None
            if not result.ok:
                if result.error_kind == "stale":
                    return False
                raise window_result_error(result)
            if not window_result_current(session, result, selection=True):
                return False
            self._foreground_info = result.value
        if self._foreground_ticket is None:
            self._foreground_ticket = session.foreground_window(
                exclude_process_id=os.getpid() if mode == "follow_active_window" else None,
            )
            # While an observation is in flight, only the existing live binding
            # can be consumed. A lost reference is never reconstructed here.
            return session.snapshot()["selected_reference"] is not None
        result = self._foreground_ticket.poll()
        if result is None:
            return session.snapshot()["selected_reference"] is not None
        self._foreground_ticket = None
        if not result.ok:
            raise window_result_error(result)
        if not window_result_current(session, result):
            return False
        window = result.value
        if window is None:
            if mode == "active_monitor":
                raise CaptureTargetUnavailableError(self.tr("Активное окно для выбора монитора недоступно."))
            return True
        if window.reference != session.snapshot()["selected_reference"]:
            self._capture_ticket = None
            self._select_ticket = session.select(window.reference)
            self._foreground_info = None
            return False
        self._foreground_info = window
        return True

    def prepare_capture(self, region=None):
        self._require_desktop_integration()
        mode = self.capture_scope_mode
        self._handle_scope_transition(mode)
        if mode in {"selected_window", "follow_active_window", "active_monitor"}:
            if not self._window_ready():
                return False
            if mode in {"follow_active_window", "active_monitor"}:
                if not self._ambient_window_ready(mode):
                    return False
            elif self.window_capture_session.snapshot()["selected_reference"] is None:
                if self.window_capture_session.snapshot()["pending_count"]:
                    return False
                raise CaptureTargetUnavailableError(self.tr("Выберите окно для текущего сеанса захвата."))
        if mode in {"selected_region", "selected_monitor", "active_monitor"}:
            target = self._desktop_target(mode, region or self.capture_region)
            if target is None:
                return False
            rect, kind, source_id = target
            return self._desktop_session.prepare_rect(rect, source_kind=kind, source_id=source_id)
        if mode in {"selected_window", "follow_active_window"}:
            self._window_timer.start()
            self._poll_window_frame()
            if self._window_poll_error is not None:
                raise self._window_poll_error
            return (self._ready_window_frame is not None
                    or mode == "follow_active_window" and self.window_capture_session.snapshot()["selected_reference"] is None)
        return True

    def capture_single_frame(self, region=None):
        self._require_desktop_integration()
        mode = self.capture_scope_mode
        self._handle_scope_transition(mode)
        self._last_frame_context = {}
        self._last_window_info = None
        if mode in {"selected_window", "follow_active_window"}:
            return self._consume_window_frame()
        if mode == "active_monitor":
            if not self._window_ready():
                return None
            if mode in {"follow_active_window", "active_monitor"} and not self._ambient_window_ready(mode):
                return None
        if mode in {"selected_region", "selected_monitor", "active_monitor"}:
            target = self._desktop_target(mode, region or self.capture_region)
            if target is None:
                return None
            rect, kind, source_id = target
            packet = self._desktop_session.capture_rect(rect, source_kind=kind, source_id=source_id)
            if packet is None:
                return None
            pixmap = frame_packet_to_pixmap(packet)
            self._remember_desktop_frame(pixmap, kind=kind, rect=rect, source_id=source_id)
            return pixmap
        raise CaptureTargetUnavailableError(self.tr("Неизвестный режим области захвата: {mode}").format(mode=mode))

    def _window_tick(self):
        try:
            self._poll_window_frame()
        except Exception as exc:
            self._ready_window_frame = None
            self._window_poll_error = exc
            self._window_timer.stop()
            self._release_window_usage()

    def _consume_window_frame(self):
        self._poll_window_frame()
        if self._window_poll_error is not None:
            raise self._window_poll_error
        frame = self._ready_window_frame
        session = self.window_capture_session
        state = session.snapshot()
        if (frame is None or frame.window.reference != state["selected_reference"]
                or self._ready_window_revision != (state["epoch"], state["selection_revision"])):
            self._ready_window_frame = None
            return None
        if not self._reuse_latest_window_frame:
            self._ready_window_frame = None
        self._last_frame_context = window_frame_context(
            frame, scope_mode=self.capture_scope_mode, provenance="native_capture_frame",
        )
        self._last_window_info = frame.window
        return frame_packet_to_pixmap(frame.packet)

    def _poll_window_frame(self):
        mode = self.capture_scope_mode
        if mode not in {"selected_window", "follow_active_window"}:
            return
        if not self._window_ready():
            return
        if mode == "follow_active_window" and not self._ambient_window_ready(mode):
            self._ready_window_frame = None
            return
        session = self.window_capture_session
        if session.snapshot()["selected_reference"] is None:
            self._ready_window_frame = None
            if mode == "selected_window":
                if session.snapshot()["pending_count"]:
                    return None
                raise CaptureTargetUnavailableError(self.tr("Окно недоступно. Выберите окно заново."))
            self._report_state_once("window_pending", self.tr("Переключитесь на целевое окно вне Screph."))
            return None
        if self._usage_owner["token"] is None:
            self._usage_owner["token"] = self.window_capture_usage.acquire()
        if self._capture_ticket is None:
            self._capture_ticket = session.capture(
                cursor_capture=bool(self.capture_settings.capture_scope_settings.window_capture_cursor),
            )
            return None
        result = self._capture_ticket.poll()
        if result is None:
            return None
        self._capture_ticket = None
        if not result.ok:
            if result.error_kind in {"pending", "stale"} or result.error_code == "window_capture_busy":
                if result.error_code != "window_capture_busy":
                    self._ready_window_frame = None
                return None
            raise window_result_error(result)
        if not window_result_current(session, result, selection=True):
            return None
        frame = result.value
        if frame.window.reference != session.snapshot()["selected_reference"]:
            return None
        self._ready_window_frame = frame
        self._ready_window_revision = result.epoch, result.selection_revision
        self._reported_states.discard("window_pending")

    def _desktop_target(self, mode, region):
        if self._retry_desktop_target is not None:
            return self._retry_desktop_target
        if mode == "selected_region":
            target = self._physical_rect(region), "region", ""
        else:
            if mode == "selected_monitor":
                monitor = get_monitor_by_device_name(self.capture_settings.capture_scope_settings.monitor_device_name)
            else:
                window = self._foreground_info
                if window is None or window.reference != self.window_capture_session.snapshot()["selected_reference"]:
                    return None
                monitor = get_monitor_for_physical_rect(window.rect)
            target = monitor.rect, "monitor", monitor.device_name
        self._last_desktop_target = target
        return target

    @staticmethod
    def _rect_payload(rect):
        return {"x": rect.left, "y": rect.top, "w": rect.width, "h": rect.height}

    def _remember_desktop_frame(self, pixmap, *, kind, rect, source_id):
        target = {"kind": kind, "coordinate_space": "screen_physical_px", "rect": self._rect_payload(rect)}
        if kind == "monitor":
            target["monitor_device_name"] = source_id
        self._last_frame_context = {
            "capture_provenance": "native_capture_frame", "capture_scope_mode": self.capture_scope_mode,
            "capture_origin": {"x": rect.left, "y": rect.top}, "device_pixel_ratio": 1.0,
            "capture_target": target, "raw_size_px": {"w": pixmap.width(), "h": pixmap.height()},
        }

    def get_last_frame_context(self):
        return dict(self._last_frame_context)

    def get_last_window_info(self) -> WindowInfo | None:
        info = self._last_window_info
        session = self.window_capture_session
        if info is not None and session is not None and session.snapshot()["selected_reference"] == info.reference:
            return info
        return None

    def _handle_scope_transition(self, mode):
        if self._last_scope_mode and mode != self._last_scope_mode:
            self._release_window_usage()
            self._window_timer.stop()
            self._ready_window_frame = self._window_poll_error = None
            self._foreground_ticket = self._select_ticket = self._capture_ticket = None
            self._foreground_info = None
            if self._last_scope_mode in {"selected_region", "selected_monitor", "active_monitor"}:
                self._desktop_session.close()
        self._last_scope_mode = mode

    @staticmethod
    def _physical_rect(region):
        if region is None:
            raise CaptureTargetUnavailableError(QCoreApplication.translate(
                "CaptureMessages",
                "Область захвата не установлена",
            ))
        if all(hasattr(region, name) for name in ("x", "y", "width", "height")):
            return qt_logical_rect_to_physical(region)
        if isinstance(region, (tuple, list)) and len(region) == 4:
            return PhysicalRect(*map(int, region))
        raise CaptureTargetUnavailableError(QCoreApplication.translate(
            "CaptureMessages",
            "Неподдерживаемый формат области захвата: {region!r}",
        ).format(region=region))

    def _report_state_once(self, state, message):
        if state not in self._reported_states:
            self._reported_states.add(state)
            self.error_occurred.emit(message)

    def _release_window_usage(self):
        token = self._usage_owner.get("token")
        self._usage_owner["token"] = None
        if self.window_capture_usage is not None:
            self.window_capture_usage.release(token)

    def _on_scope_settings_changed(self, settings):
        self._handle_scope_transition(settings.mode)
        cursor = bool(settings.window_capture_cursor)
        if cursor != self._last_cursor_capture:
            self._last_cursor_capture = cursor
            self._ready_window_frame = None
            self._capture_ticket = None

    def stop_capture(self):
        # The controller keeps its selected claim for the next recording.
        self._window_timer.stop()
        self._release_window_usage()
        self._ready_window_frame = self._window_poll_error = None
        self._ready_window_revision = None
        self._open_ticket = self._foreground_ticket = self._select_ticket = self._capture_ticket = None
        self._foreground_info = self._last_window_info = None
        self._desktop_session.close()
        self._last_frame_context = {}
        self._last_scope_mode = ""
        self._retry_desktop_target = None

    def cleanup(self):
        self.stop_capture()

    def get_capture_diagnostics(self):
        mode = self.capture_scope_mode
        if mode in {"selected_window", "follow_active_window"}:
            state = self.window_capture_session.snapshot() if self.window_capture_session else {}
            backend = {key: state.get(key) for key in (
                "state", "thread_alive", "cleanup_complete", "error_code", "cleanup_error_code",
                "epoch", "selection_revision", "pending_count", "capture_pending",
            )}
            backend["selected"] = state.get("selected_reference") is not None
            backend["acquisition"] = self.window_capture_usage.snapshot() if self.window_capture_usage else {}
        else:
            backend = self._desktop_session.get_diagnostics()
        return {"scope_mode": mode, "target": self.capture_settings.capture_scope_settings.to_dict(), "backend": backend}
