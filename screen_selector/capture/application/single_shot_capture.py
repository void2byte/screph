"""Capture-owned frozen desktop selection and bounded single-frame acquisition."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication

from screph_process.platform_support import (
    supports_screen_capture, capture_scope_supported,
    default_desktop_capture_backend,
)
from screph_capture.contracts import (
    CaptureBackendError, CaptureCancelledError, CaptureFrameTimeoutError, CaptureTarget,
    CaptureTargetUnavailableError, FramePacket, PhysicalRect,
)
from screph_capture.desktop_capture_session import desktop_backend_factory
from ..backends.qt_coordinates import qt_logical_rect_to_physical
from screph_capture import desktop_targets
from screph_capture.window_contracts import WindowFrame
from screph_capture.window_target import WindowReference
from screph_capture.window_capture_usage import WindowCaptureUsage
from screph_capture.window_capture_polling import (
    request_window_open, window_frame_context, window_result_current, window_result_error,
)
from ..platform_messages import screen_capture_unavailable_message

_OWNER_LOCK = threading.Lock()
_NATIVE_OWNER = None



def single_shot_availability_error() -> str:
    """A recreated Selector cannot overlap the prior native capture owner."""
    with _OWNER_LOCK:
        owner = _NATIVE_OWNER
        if owner is None or owner.released.is_set():
            return ""
        if owner.cleanup_exhausted and owner.window_capture_session is not None:
            state = owner.window_capture_session.snapshot()
            if state.get("cleanup_complete") is True and state.get("thread_alive") is False:
                owner.released.set()
                return ""
        if owner.cleanup_exhausted:
            return QCoreApplication.translate('ScreenshotService', "Не удалось освободить источник снимка: {error}. Перезапустите приложение.").format(error=owner.error)
        return QCoreApplication.translate('ScreenshotService', "Предыдущий снимок ещё освобождает ресурсы. Повторите запрос после остановки.")


@dataclass(frozen=True)
class ScreenshotTarget:
    target: CaptureTarget
    scope_mode: str
    settings_key: tuple
    backend_id: str
    fps: int
    cursor_capture: bool = True
    epoch: int = 0
    selection_revision: int = 0
    selection_reference: WindowReference | None = None


def screenshot_settings_key(capture_settings, region, backend_id) -> tuple:
    scope = capture_settings.capture_scope_settings
    region_key = (
        (region.x(), region.y(), region.width(), region.height())
        if region is not None and hasattr(region, "x") else region
    )
    hint = scope.window_hint
    return (
        capture_settings.source_settings.source_type, scope.mode,
        (hint.provider, hint.title, hint.class_name) if hint and scope.mode == "selected_window" else None,
        scope.monitor_device_name if scope.mode == "selected_monitor" else None,
        region_key if scope.mode == "selected_region" else None,
        scope.window_capture_cursor,
        str(backend_id or default_desktop_capture_backend()), int(capture_settings.fps),
    )


class ScreenshotPreparation:
    """Freeze the foreground asynchronously, before Selector gains focus."""

    def __init__(self, capture_settings, region, backend_id=None, *, window_session=None):
        if not supports_screen_capture():
            raise CaptureTargetUnavailableError(screen_capture_unavailable_message())
        if capture_settings.source_settings.source_type != "screen":
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Для снимка выберите источник «Экран» во вкладке «Захват»."))
        self.scope = capture_settings.capture_scope_settings
        self.mode = self.scope.mode
        if not capture_scope_supported(self.mode):
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выбранная область захвата не поддерживается на этой платформе: {mode}").format(mode=self.mode))
        self.settings_key = screenshot_settings_key(capture_settings, region, backend_id)
        self.backend_id = str(backend_id or default_desktop_capture_backend())
        self.fps = max(1, int(capture_settings.fps))
        self.session = window_session
        self._stage = "open"
        self._ticket = None
        self._target = None
        self._window = None
        self._epoch = self._revision = 0
        self._selection = None
        self._deadline = time.monotonic() + 7.5
        if self.mode in {"selected_region", "selected_monitor", "active_monitor"}:
            desktop_backend_factory(self.backend_id)
        if self.mode == "selected_region":
            rect = region if isinstance(region, PhysicalRect) else qt_logical_rect_to_physical(region)
            self._target = CaptureTarget(kind="region", rect=rect)
        elif self.mode == "selected_monitor":
            monitor = desktop_targets.get_monitor_by_device_name(self.scope.monitor_device_name)
            self._target = CaptureTarget(kind="monitor", rect=monitor.rect, source_id=monitor.device_name)
        elif self.mode in {"selected_window", "follow_active_window", "active_monitor"}:
            if self.session is None:
                raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Сеанс окна недоступен."))
            self._ticket = request_window_open(self.session)
        else:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Неизвестная область захвата: {mode}.").format(mode=self.mode))

    def _snapshot(self):
        return ScreenshotTarget(
            self._target, self.mode, self.settings_key, self.backend_id, self.fps,
            cursor_capture=self.scope.window_capture_cursor,
            epoch=self._epoch, selection_revision=self._revision, selection_reference=self._selection,
        )

    def poll(self) -> ScreenshotTarget | None:
        if self._target is not None:
            return self._snapshot()
        if time.monotonic() >= self._deadline:
            raise CaptureFrameTimeoutError(QCoreApplication.translate('ScreenshotService', "Истекло время подготовки снимка."))
        session = self.session
        if self._stage == "open":
            if self._ticket is not None:
                result = self._ticket.poll()
                if result is None:
                    return None
                self._ticket = None
                if not result.ok:
                    raise window_result_error(result)
            state = session.snapshot()
            if state["state"] == "opening":
                return None
            if state["state"] != "active":
                raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Обновите список и выберите окно заново."))
            self._epoch, self._revision = state["epoch"], state["selection_revision"]
            if self.mode == "selected_window":
                reference = state["selected_reference"]
                if reference is None:
                    raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выберите окно для текущего сеанса захвата."))
                self._ticket = session.resolve(reference)
                self._stage = "resolve"
            else:
                self._ticket = session.foreground_window(
                    exclude_process_id=os.getpid() if self.mode == "follow_active_window" else None,
                )
                self._stage = "foreground"
            return None
        result = self._ticket.poll()
        if result is None:
            return None
        if not result.ok:
            raise window_result_error(result)
        state = session.snapshot()
        if (not window_result_current(session, result)
                or state["selection_revision"] != self._revision):
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выбор окна изменился во время подготовки снимка."))
        window = result.value
        if window is None:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Активное окно вне Screph для снимка недоступно."))
        if self._stage == "foreground":
            self._ticket = session.select(window.reference)
            self._revision = self._ticket.selection_revision
            self._stage = "select"
            return None
        if state["selected_reference"] != window.reference:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выбор окна изменился во время подготовки снимка."))
        self._window = window
        self._selection = window.reference
        if self.mode == "active_monitor":
            monitor = desktop_targets.get_monitor_for_physical_rect(window.rect)
            self._target = CaptureTarget(kind="monitor", rect=monitor.rect, source_id=monitor.device_name)
        else:
            if window.minimized or not window.mapped:
                raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Окно для снимка свернуто или скрыто."))
            self._target = CaptureTarget(
                kind="window", window_reference=window.reference, rect=window.rect,
                source_id=window.reference.source_id,
            )
        return self._snapshot()


def freeze_screenshot_target(capture_settings, region, backend_id=None, *, window_session=None):
    return ScreenshotPreparation(capture_settings, region, backend_id, window_session=window_session)


def validate_screenshot_target(snapshot: ScreenshotTarget, window_session=None) -> None:
    if snapshot.selection_reference is not None:
        if window_session is None:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Сеанс окна недоступен."))
        state = window_session.snapshot()
        if (state["state"] != "active" or state["epoch"] != snapshot.epoch
                or state["selection_revision"] != snapshot.selection_revision
                or state["selected_reference"] != snapshot.selection_reference):
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выбор окна изменился. Повторите запрос снимка."))
    if snapshot.target.kind == "monitor":
        monitor = desktop_targets.get_monitor_by_device_name(snapshot.target.source_id)
        if monitor.rect != snapshot.target.rect:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Геометрия монитора изменилась во время снимка."))


def screenshot_context(snapshot: ScreenshotTarget, frame: FramePacket | WindowFrame) -> dict:
    target = snapshot.target
    if target.kind == "window":
        if not isinstance(frame, WindowFrame) or frame.window.reference != target.window_reference:
            raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Получен кадр другого источника захвата."))
        return window_frame_context(frame, scope_mode=snapshot.scope_mode, provenance="selector_screenshot")
    rect = target.rect
    if frame.source_kind != target.kind or (target.source_id and frame.source_id != target.source_id):
        raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Получен кадр другого источника захвата."))
    if (frame.width, frame.height) != (rect.width, rect.height):
        raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Размер снимка не совпадает с границами захвата."))
    identity = {
        "kind": target.kind, "coordinate_space": "screen_physical_px",
        "rect": {"x": rect.left, "y": rect.top, "w": rect.width, "h": rect.height},
    }
    if target.kind == "monitor":
        identity["monitor_device_name"] = target.source_id
    return {
        "capture_provenance": "selector_screenshot", "capture_scope_mode": snapshot.scope_mode,
        "capture_origin": {"x": rect.left, "y": rect.top}, "device_pixel_ratio": 1.0,
        "raw_size_px": {"w": frame.width, "h": frame.height},
        "capture_target": identity, "captured_at_ns": frame.captured_at_ns,
    }


class SingleShotCapture:
    """One native resource owner; GUI cancellation never waits on native I/O."""

    def __init__(self, snapshot: ScreenshotTarget, *, window_session=None, window_usage=None,
                 desktop_usage=None, timeout_seconds=3.0):
        self.snapshot = snapshot
        self.desktop_usage = desktop_usage
        self._desktop_lease = None
        self.retained_source = None
        self.window_capture_session = window_session
        self.window_capture_usage = window_usage or (WindowCaptureUsage(window_session) if window_session else None)
        self._usage_token = None
        self.timeout_seconds = timeout_seconds
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.frame: FramePacket | None = None
        self.context: dict = {}
        self.error: Exception | None = None
        self._backend = None
        self._retry_release = threading.Event()
        self.released = threading.Event()
        self.cleanup_exhausted = False
        self.thread = threading.Thread(target=self._run, name="ScrephScreenshot", daemon=True)

    def start(self):
        global _NATIVE_OWNER
        with _OWNER_LOCK:
            if _NATIVE_OWNER is not None and not _NATIVE_OWNER.released.is_set():
                self.error = CaptureBackendError(QCoreApplication.translate('ScreenshotService', "Предыдущий источник снимка ещё не освобождён."))
                self.released.set()
                self.done.set()
                raise self.error
            _NATIVE_OWNER = self
        try:
            self.thread.start()
        except Exception as exc:
            self.error = exc
            self.released.set()
            self.done.set()
            with _OWNER_LOCK:
                if _NATIVE_OWNER is self:
                    _NATIVE_OWNER = None
            raise

    def cancel(self):
        self.cancelled.set()
        self._retry_release.set()

    def retry_release(self):
        self._retry_release.set()

    def _run(self):
        global _NATIVE_OWNER
        try:
            if self.cancelled.is_set():
                raise CaptureCancelledError(QCoreApplication.translate('ScreenshotService', "Снимок отменён."))
            validate_screenshot_target(self.snapshot, self.window_capture_session)
            deadline = time.monotonic() + self.timeout_seconds
            # QWidget.hide() already reached native visibility. Synchronize with
            # the Windows compositor on this owner thread, without a timed pause.
            if os.name == "nt" and self.snapshot.target.kind != "window":
                import ctypes
                flush = ctypes.windll.dwmapi.DwmFlush
                flush.argtypes = []
                flush.restype = ctypes.c_long
                if flush() < 0:
                    raise CaptureBackendError(QCoreApplication.translate('ScreenshotService', "Не удалось дождаться обновления рабочего стола."))
            target = self.snapshot.target
            if target.kind == "window":
                session = self.window_capture_session
                self._usage_token = self.window_capture_usage.acquire()
                ticket = None
                while not self.cancelled.is_set():
                    validate_screenshot_target(self.snapshot, session)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise CaptureFrameTimeoutError(QCoreApplication.translate('ScreenshotService', "Не удалось получить кадр за отведённое время."))
                    if ticket is None:
                        ticket = session.capture(cursor_capture=self.snapshot.cursor_capture, timeout=remaining)
                    result = ticket.poll()
                    if result is None:
                        self.cancelled.wait(0.01)
                        continue
                    ticket = None
                    if not result.ok:
                        if result.error_kind == "pending" or result.error_code == "window_capture_busy":
                            self.cancelled.wait(0.01)
                            continue
                        raise window_result_error(result)
                    if not window_result_current(session, result, selection=True):
                        raise CaptureTargetUnavailableError(QCoreApplication.translate('ScreenshotService', "Выбор окна изменился. Повторите запрос снимка."))
                    validate_screenshot_target(self.snapshot, session)
                    self.context = screenshot_context(self.snapshot, result.value)
                    self.frame = result.value.packet
                    break
            elif self.desktop_usage is not None:
                # Native DWM time can lead callback receipt by <10ms. Require
                # each contributing monitor to advance beyond this margin.
                after_ns = time.perf_counter_ns() + 10_000_000
                self._desktop_lease = self.desktop_usage.lease(
                    fps=self.snapshot.fps, backend_id=self.snapshot.backend_id)
                while not self.cancelled.is_set():
                    if time.monotonic() >= deadline:
                        raise CaptureFrameTimeoutError(QCoreApplication.translate('ScreenshotService', "Не удалось получить кадр за отведённое время."))
                    packet = self._desktop_lease.capture_rect(target.rect, source_kind=target.kind,
                        source_id=target.source_id, after_ns=after_ns)
                    if packet is not None:
                        validate_screenshot_target(self.snapshot, self.window_capture_session)
                        self.context = screenshot_context(self.snapshot, packet)
                        self.context["native_after_ns"] = after_ns
                        self.frame = packet
                        break
                    self.cancelled.wait(.01)
            else:
                self._backend = desktop_backend_factory(self.snapshot.backend_id)(cancel_event=self.cancelled)
                self._backend.set_target_fps(self.snapshot.fps)
                self._backend.prepare_rect(target.rect, source_kind=target.kind, source_id=target.source_id)
                while not self.cancelled.is_set():
                    if time.monotonic() >= deadline:
                        raise CaptureFrameTimeoutError(QCoreApplication.translate('ScreenshotService', "Не удалось получить кадр за отведённое время."))
                    frame = self._backend.latest_frame()
                    if frame is not None:
                        validate_screenshot_target(self.snapshot, self.window_capture_session)
                        self.context = screenshot_context(self.snapshot, frame)
                        self.frame = frame
                        break
                    self.cancelled.wait(0.01)
            if self.cancelled.is_set():
                raise CaptureCancelledError(QCoreApplication.translate('ScreenshotService', "Снимок отменён."))
        except Exception as exc:
            self.error = exc
            self.frame = None
        finally:
            if self.desktop_usage is not None and self.snapshot.target.kind != "window":
                if self._desktop_lease is not None:
                    self._desktop_lease.release(warm=self.error is None and not self.cancelled.is_set())
                self.retained_source = self.desktop_usage.snapshot()
                self.context["desktop_source_ownership"] = self.retained_source
                self.released.set()  # This request released its lease; source ownership is explicit above.
                with _OWNER_LOCK:
                    if _NATIVE_OWNER is self:
                        _NATIVE_OWNER = None
                self.done.set()
                return
            if self.snapshot.target.kind == "window":
                self._finish_window_release()
                return
            # The same owner automatically completes a slow native stop even
            # after its QObject disappeared. Retries are finite; an unreleased
            # source stays in the process gate instead of allowing overlap.
            for retry_delay in (0.0, 0.05, 0.15, 0.3):
                if retry_delay:
                    self._retry_release.wait(retry_delay)
                    self._retry_release.clear()
                try:
                    if self._backend is not None:
                        self._backend.close()
                except Exception as exc:
                    self.error = exc
                    self.frame = None
                    self.done.set()
                else:
                    self._backend = None
                    self.released.set()
                    with _OWNER_LOCK:
                        if _NATIVE_OWNER is self:
                            _NATIVE_OWNER = None
                    self.done.set()
                    break
            else:
                self.cleanup_exhausted = True
                self.done.set()

    def _finish_window_release(self):
        global _NATIVE_OWNER
        complete = False
        try:
            ticket = self.window_capture_usage.release(self._usage_token) if self.window_capture_usage else None
            self._usage_token = None
            if ticket is not None:
                deadline = time.monotonic() + 5.0
                result = ticket.poll()
                while result is None and time.monotonic() < deadline:
                    self._retry_release.wait(0.01)
                    self._retry_release.clear()
                    result = ticket.poll()
                if result is None or not result.ok:
                    raise CaptureBackendError(QCoreApplication.translate('ScreenshotService', "Не удалось остановить захват окна: {error}").format(
                        error=result.error_code if result else "window_suspend_timeout"))
            complete = True
        except Exception as exc:
            self.error = exc
            self.frame = None
            state = self.window_capture_session.snapshot() if self.window_capture_session else {}
            complete = state.get("cleanup_complete") is True and state.get("thread_alive") is False
        self.cleanup_exhausted = not complete
        if complete:
            self.released.set()
            with _OWNER_LOCK:
                if _NATIVE_OWNER is self:
                    _NATIVE_OWNER = None
        self.done.set()
