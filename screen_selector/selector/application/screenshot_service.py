from __future__ import annotations

import copy
import logging
import os
import re
import time
import weakref
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from PySide6.QtCore import QEvent, QObject, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from ui_common import notifications
from screph_process.platform_support import default_desktop_capture_backend
from screen_selector.capture.application.single_shot_capture import (
    ScreenshotTarget, SingleShotCapture, freeze_screenshot_target,
    screenshot_settings_key, single_shot_availability_error,
)
from screph_capture.contracts import CaptureTarget, PhysicalRect
from screen_selector.capture.backends.qt_frames import frame_packet_to_pixmap
from screph_capture.window_worker_protocol import X11_PROTOCOL, WIN32_PROTOCOL
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.settings_access import (
    png_compression_level_to_qt_quality,
    selector_file_settings_for_window,
)
from screen_selector.selector.ui.canvas.geometry_qt_adapter import geometry_to_painter_path

logger = logging.getLogger(__name__)
_NATIVE_FAILURE_CODES = X11_PROTOCOL.provider_error_codes | WIN32_PROTOCOL.provider_error_codes


@dataclass
class _WindowPresentation:
    reference: weakref.ReferenceType
    state: Qt.WindowState
    show_without_activating: bool
    closed: bool = False


class ScreenshotService(QObject):
    """Acquire explicit screenshots; Capture owns their timeline publication."""

    screenshot_ready = Signal(QPixmap)
    screenshot_failed = Signal(str)
    screenshot_cancelled = Signal()
    status_update = Signal(str)

    def __init__(self, main_window, session_data_path, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.session_data_path = session_data_path
        self.last_capture_context_hint: dict[str, Any] = {}
        self.last_capture_pixmap = QPixmap()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance_request)
        self._prepare_timer = QTimer(self)
        self._prepare_timer.setInterval(10)
        self._prepare_timer.timeout.connect(self._advance_preparation)
        self._preparation = None
        self._prepare_callback = None
        self._prepare_generation = 0
        self._target: ScreenshotTarget | None = None
        self._guard: Callable[[], bool] | None = None
        # A desktop still goes to its requester instead of the timeline, and
        # the windows hidden for it stay hidden until the requester is done.
        self._still_callback: Callable[[QPixmap | None, object], None] | None = None
        self._job: SingleShotCapture | None = None
        self._native_owner = {"job": None, "desktop_usage": None}
        self.destroyed.connect(
            lambda *_args, owner=self._native_owner: owner["desktop_usage"].cancel_warm()
            if owner["desktop_usage"] is not None else None
        )
        self.destroyed.connect(
            lambda *_args, owner=self._native_owner: owner["job"].cancel()
            if owner["job"] is not None else None
        )
        self._windows: list[_WindowPresentation] = []
        self._active_window = None
        self._focus_widget = None
        self._visibility_deadline = 0.0
        self._capture_deadline = 0.0
        self.destroyed.connect(lambda *_args: self._restore_windows())
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.cancel_pending_screenshot)

    def _ensure_dir(self, dir_path: str) -> bool:
        try:
            os.makedirs(dir_path, exist_ok=True)
            return True
        except OSError as exc:
            logger.error("Could not create screenshot session directory %s: %s", dir_path, exc)
            if self.main_window:
                notifications.critical(
                    self.main_window, self.tr("Ошибка создания директории"),
                    self.tr("Не удалось создать директорию для данных сессии: {dir_path}\n{error}").format(
                        dir_path=dir_path, error=exc,
                    ),
                )
            return False

    def _capture_selection(self):
        capture = getattr(self.main_window, "screen_capture_widget", None)
        controller = getattr(capture, "controller", None)
        model = getattr(controller, "model", None)
        settings = getattr(model, "capture_settings", None)
        recording = getattr(controller, "recording_controller", None)
        if settings is None or recording is None:
            raise RuntimeError(self.tr("Настройки источника «Захват» недоступны."))
        return settings, recording.capture_region_snapshot(), recording.capture_backend_id

    def _window_session(self):
        controller = getattr(getattr(self.main_window, "screen_capture_widget", None), "controller", None)
        return getattr(controller, "window_capture_session", None)

    def _window_usage(self):
        controller = getattr(getattr(self.main_window, "screen_capture_widget", None), "controller", None)
        return getattr(controller, "window_capture_usage", None)

    def _desktop_usage(self):
        controller = getattr(getattr(self.main_window, "screen_capture_widget", None), "controller", None)
        usage = getattr(controller, "desktop_capture_usage", None)
        self._native_owner["desktop_usage"] = usage
        return usage

    def prepare_screenshot_target(self, on_finished) -> bool:
        """Finish the foreground observation before the launcher shows Selector."""
        if self._preparation is not None or self._target is not None:
            return False
        try:
            self._preparation = freeze_screenshot_target(
                *self._capture_selection(), window_session=self._window_session(),
            )
        except Exception as exc:
            self._fail(str(exc))
            on_finished(None)
            return False
        self._prepare_callback = on_finished
        self._prepare_generation += 1
        self._prepare_timer.start()
        return True

    def _advance_preparation(self) -> None:
        preparation = self._preparation
        if preparation is None:
            return
        try:
            if preparation.settings_key != screenshot_settings_key(*self._capture_selection()):
                raise RuntimeError(self.tr("Источник захвата изменился. Повторите запрос снимка."))
            target = preparation.poll()
            if target is None:
                return
        except Exception as exc:
            target = None
            self._fail(str(exc))
        callback = self._prepare_callback
        self._prepare_callback = self._preparation = None
        self._prepare_timer.stop()
        if callback is not None:
            callback(target)

    def is_screenshot_pending(self) -> bool:
        return self._target is not None or self._preparation is not None

    def request_screenshot(
        self, *, should_capture: Callable[[], bool] | None = None,
        frozen_target: ScreenshotTarget | None = None,
    ) -> bool:
        if self._target is not None or self._preparation is not None:
            return False
        availability_error = single_shot_availability_error()
        if availability_error:
            self._fail(availability_error)
            return False
        if self._job is not None and not self._job.released.is_set():
            self._job.retry_release()
            self._fail(self.tr("Предыдущий снимок ещё освобождает ресурсы. Повторите запрос после остановки."))
            return False
        self._job = None
        try:
            if should_capture is not None and not should_capture():
                return False
            if frozen_target is None:
                return self.prepare_screenshot_target(
                    lambda target: self.request_screenshot(should_capture=should_capture, frozen_target=target)
                    if target is not None else None,
                )
            target = frozen_target
            if target.settings_key != screenshot_settings_key(*self._capture_selection()):
                self._fail(self.tr("Источник захвата изменился. Повторите запрос снимка."))
                return False
            self._target = target
            self._guard = should_capture
            self._hide_windows(target)
            self._visibility_deadline = time.monotonic() + 1.0
            self._timer.start(0)
            return True
        except Exception as exc:
            self._cancel_request(notify_cancelled=False)
            self._fail(str(exc))
            return False

    def request_desktop_still(self, rect: PhysicalRect, on_finished) -> bool:
        """Freeze one desktop rectangle with Screph's own windows hidden.

        The still is no timeline frame: ``on_finished(pixmap, context)``
        receives it, or ``on_finished(None, message)`` when it failed or was
        cancelled. After a success the windows stay hidden, so a surface shown
        over the still does not compete with them; ``release_desktop_still``
        brings them back. The Capture source type does not matter here.
        """
        if self.is_screenshot_pending() or self._windows:
            return False
        availability_error = single_shot_availability_error()
        if availability_error:
            self._fail(availability_error)
            return False
        if self._job is not None and not self._job.released.is_set():
            self._job.retry_release()
            self._fail(self.tr("Предыдущий снимок ещё освобождает ресурсы. Повторите запрос после остановки."))
            return False
        self._job = None
        try:
            settings, region, backend_id = self._capture_selection()
            self._target = ScreenshotTarget(
                CaptureTarget(kind="region", rect=rect), "desktop_still",
                screenshot_settings_key(settings, region, backend_id),
                str(backend_id or default_desktop_capture_backend()), max(1, int(settings.fps)),
                cursor_capture=False,
            )
            self._guard = None
            self._still_callback = on_finished
            self._hide_windows(self._target)
            self._visibility_deadline = time.monotonic() + 1.0
            self._timer.start(0)
            return True
        except Exception as exc:
            self._still_callback = None
            self._cancel_request(notify_cancelled=False)
            self._fail(str(exc))
            return False

    def release_desktop_still(self) -> None:
        """Show the windows that were hidden for a delivered desktop still."""
        if self._target is None:
            self._restore_windows()

    def _hide_windows(self, target: ScreenshotTarget):
        active = QApplication.activeWindow()
        focus = QApplication.focusWidget()
        self._active_window = weakref.ref(active) if active else None
        self._focus_widget = weakref.ref(focus) if focus else None
        for window in QApplication.topLevelWidgets():
            if not isValid(window) or not window.isVisible():
                continue
            reference = target.target.window_reference
            if (target.scope_mode == "selected_window" and reference is not None
                    and int(window.winId()) == reference.native_id):
                # This is an owned Qt surface of the already accepted claim.
                # Hiding it would unmap the explicit capture target itself.
                continue
            presentation = _WindowPresentation(
                weakref.ref(window), window.windowState(),
                window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating),
            )
            self._windows.append(presentation)
            window.installEventFilter(self)
            window.hide()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Close:
            for presentation in self._windows:
                if presentation.reference() is watched:
                    presentation.closed = True
                    break
            if watched is self.main_window:
                self.cancel_pending_screenshot()
        return super().eventFilter(watched, event)

    def _selection_current(self) -> bool:
        target = self._target
        if (target is None or self._guard is not None and not bool(self._guard())
                or target.settings_key != screenshot_settings_key(*self._capture_selection())):
            return False
        if target.selection_reference is not None:
            session = self._window_session()
            if session is None:
                return False
            state = session.snapshot()
            return (state["state"] == "active" and state["epoch"] == target.epoch
                    and state["selection_revision"] == target.selection_revision
                    and state["selected_reference"] == target.selection_reference)
        return True

    def _windows_hidden(self) -> bool:
        for presentation in self._windows:
            window = presentation.reference()
            if window is not None and isValid(window) and not presentation.closed:
                if window.isVisible():
                    return False
        return True

    def _advance_request(self):
        if self._target is None:
            return
        try:
            if not self._selection_current():
                self.cancel_pending_screenshot()
                return
            if self._job is None:
                if not self._windows_hidden():
                    if time.monotonic() >= self._visibility_deadline:
                        raise RuntimeError(self.tr("Окна приложения не успели скрыться для снимка."))
                    self._timer.start(10)
                    return
                self._job = SingleShotCapture(self._target, window_session=self._window_session(),
                                              window_usage=self._window_usage(), desktop_usage=self._desktop_usage())
                self._native_owner["job"] = self._job
                self._capture_deadline = time.monotonic() + 5.0
                self._job.start()
            if not self._job.done.is_set():
                if time.monotonic() >= self._capture_deadline:
                    raise RuntimeError(self.tr("Истекло время ожидания снимка."))
                self._timer.start(10)
                return
            if self._job.error is not None:
                raise self._job.error
            pixmap = frame_packet_to_pixmap(self._job.frame)
            if not self._selection_current():
                self.cancel_pending_screenshot()
                return
            if self._still_callback is not None:
                callback, self._still_callback = self._still_callback, None
                context = copy.deepcopy(self._job.context)
                # Hand the still over while the windows are still hidden.
                self._timer.stop()
                self._target = None
                self._guard = None
                callback(pixmap, context)
                return
            self.last_capture_context_hint = copy.deepcopy(self._job.context)
            self.last_capture_pixmap = pixmap.copy()
            self._finish_request()
            self.screenshot_ready.emit(pixmap)
        except Exception as exc:
            logger.exception("Explicit screenshot failed")
            self._cancel_request(notify_cancelled=False)
            self._fail(str(exc))

    def _restore_windows(self):
        windows, self._windows = self._windows, []
        for presentation in windows:
            window = presentation.reference()
            if window is None or not isValid(window):
                continue
            if isValid(self):
                window.removeEventFilter(self)
            if presentation.closed or getattr(window, "_selector_close_accepted", False):
                continue
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            window.setWindowState(presentation.state)
            window.show()
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, presentation.show_without_activating)
        active = self._active_window() if self._active_window else None
        restored = {presentation.reference() for presentation in windows if not presentation.closed}
        if active is not None and isValid(active) and active in restored and active.isVisible():
            active.activateWindow()
            handle = active.windowHandle()
            if handle is not None:
                handle.requestActivate()
            focus = self._focus_widget() if self._focus_widget else None
            if focus is not None and isValid(focus):
                focus.setFocus(Qt.FocusReason.OtherFocusReason)
        self._active_window = self._focus_widget = None

    def _finish_request(self):
        self._timer.stop()
        try:
            self._restore_windows()
        finally:
            self._target = None
            self._guard = None

    def cancel_pending_screenshot(self):
        self._cancel_request(notify_cancelled=True)

    def _cancel_request(self, *, notify_cancelled):
        usage = self._native_owner.get("desktop_usage")
        if usage is not None:
            usage.cancel_warm()
        had_request = self._target is not None or self._preparation is not None
        self._prepare_generation += 1
        self._prepare_timer.stop()
        self._preparation = self._prepare_callback = None
        if self._job is not None and not self._job.done.is_set():
            self._job.cancel()
        self._finish_request()
        if had_request and notify_cancelled:
            if self._still_callback is not None:
                callback, self._still_callback = self._still_callback, None
                callback(None, self.tr("Снимок отменён."))
            self.screenshot_cancelled.emit()

    def _fail(self, message):
        # Native codes are finite, bounded metadata. Backend detail can contain
        # private paths, URLs or credentials and belongs only in the local UI.
        code = message if message in _NATIVE_FAILURE_CODES else "details_redacted"
        logger.warning("selector.screenshot.failed native_code=%s", code)
        if self._still_callback is not None:
            callback, self._still_callback = self._still_callback, None
            callback(None, message)
        self.status_update.emit(message)
        self.screenshot_failed.emit(message)

    def get_last_capture_context_hint(self) -> dict[str, Any]:
        return copy.deepcopy(self.last_capture_context_hint)

    def get_last_capture_pixmap(self) -> QPixmap:
        return self.last_capture_pixmap.copy()

    def _png_compression(self, context: str) -> int:
        return selector_file_settings_for_window(self.main_window, context=context).png_compression

    def capture_element_view(
        self, element: ScreenElement, filename_prefix: str, source_pixmap: QPixmap
    ) -> Optional[str]:
        """
        Captures the area corresponding to a ScreenElement from the provided source_pixmap and saves it as a separate image.
        For complex shapes a PNG with alpha is created: outside the shape is transparent.
        Returns the path to the saved image, or None on error.
        """
        if not element:
            logger.warning("Attempted to capture a view for a None element.")
            return None

        if not source_pixmap or source_pixmap.isNull():
            logger.error(
                f"source_pixmap is not provided or is invalid for capturing the view of element {element.id if element else 'UNKNOWN'}. Cropping is impossible."
            )
            return None

        rect = QRect(element.x1, element.y1, element.width, element.height)
        if rect.isNull() or not rect.isValid():
            logger.warning(
                f"Invalid rectangle for element {element.id}: {rect.x()},{rect.y()} {rect.width()}x{rect.height()}"
            )
            return None

        # Intersection with the source
        source_rect = source_pixmap.rect()
        intersection_rect = rect.intersected(source_rect)
        if intersection_rect.isNull() or not intersection_rect.isValid():
            logger.error(
                f"Element {element.id} is completely outside the bounds of the provided image. Cropping is impossible."
            )
            return None

        png_comp = self._png_compression("ScreenshotService.element_view")

        # Prepare the target ARGB32 with transparency
        w, h = intersection_rect.width(), intersection_rect.height()
        result_img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        result_img.fill(QColor(0, 0, 0, 0))

        painter = QPainter(result_img)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # Geometry V1 remains in source coordinates; translate only at the Qt edge.
        geometry = element.geometry_v1.translated(
            -float(intersection_rect.x()),
            -float(intersection_rect.y()),
        )
        path = geometry_to_painter_path(geometry)

        painter.setClipPath(path)
        # Draw the source screenshot with an offset so that the needed area lands in (0,0)-(w,h)
        painter.drawPixmap(
            -intersection_rect.x(), -intersection_rect.y(), source_pixmap
        )
        painter.end()

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_element_id_part = re.sub(r"[^a-zA-Z0-9_-]", "_", str(element.id))
        file_name = f"{filename_prefix}_{safe_element_id_part}_{timestamp}.png"
        save_path = os.path.join(self.session_data_path, file_name)

        if not self._ensure_dir(self.session_data_path):
            return None
        if result_img.save(save_path, "PNG", png_compression_level_to_qt_quality(png_comp)):
            logger.info(
                f"View image of element '{element.id}' saved to: {save_path}"
            )
            return save_path
        else:
            logger.error(
                f"Failed to save the view image of element '{element.id}' to: {save_path}"
            )
            return None

    def save_segment_rgba_view(
        self, element_id: str, rgba_array, filename_prefix: str = "segment_view"
    ) -> Optional[str]:
        """
        Saves a ready RGBA image of a segment as an element view.

        Args:
            element_id: Element ID
            rgba_array: numpy array (H, W, 4) with RGBA data
            filename_prefix: File name prefix

        Returns:
            Path to the saved file, or None
        """
        import numpy as np

        if rgba_array is None or not hasattr(rgba_array, "shape"):
            logger.warning(
                f"save_segment_rgba_view: Invalid rgba_array for element {element_id}"
            )
            return None

        if len(rgba_array.shape) != 3 or rgba_array.shape[2] != 4:
            logger.warning(
                f"save_segment_rgba_view: rgba_array must be (H, W, 4), got {rgba_array.shape}"
            )
            return None

        h, w = rgba_array.shape[:2]

        png_comp = self._png_compression("ScreenshotService.segment_view")

        # Convert numpy RGBA to QImage
        # rgba_array is (R, G, B, A), it must be converted to the Qt format
        try:
            # Make sure the data is contiguous
            rgba_contiguous = np.ascontiguousarray(rgba_array)

            qimg = QImage(
                rgba_contiguous.data,
                w,
                h,
                w * 4,  # bytes per line
                QImage.Format_RGBA8888,
            )
            # Create a copy so that the data is not lost
            qimg = qimg.copy()

        except Exception as e:
            logger.error(f"save_segment_rgba_view: Error converting to QImage: {e}")
            return None

        # Generate the file name
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_element_id_part = re.sub(r"[^a-zA-Z0-9_-]", "_", str(element_id))
        file_name = f"{filename_prefix}_{safe_element_id_part}_{timestamp}.png"
        save_path = os.path.join(self.session_data_path, file_name)

        if not self._ensure_dir(self.session_data_path):
            return None
        if qimg.save(save_path, "PNG", png_compression_level_to_qt_quality(png_comp)):
            logger.info(
                f"RGBA segment view for element '{element_id}' saved to: {save_path}"
            )
            return save_path
        else:
            logger.error(
                f"Failed to save the RGBA segment view for element '{element_id}' to: {save_path}"
            )
            return None

