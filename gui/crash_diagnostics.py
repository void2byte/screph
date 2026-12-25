"""Bounded, GUI-thread crash diagnostics recorded before event dispatch.

This is the detailed level of crash reporting (see
``utils.crash_reporting.DetailedDiagnosticsState``): installed only while that
level is active, off by default. ``sync_gui_crash_diagnostics`` installs or
removes the recorder at runtime after the preference changes.

This module deliberately records only stable widget identity and small input
metadata.  It must never inspect user-visible text, URLs, clipboard contents,
or paths: its output may be included in a diagnostics bundle.
"""

from __future__ import annotations

import logging
import re
import threading
import weakref

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, qVersion
from PySide6.QtGui import QCloseEvent, QGuiApplication, QHideEvent, QKeyEvent, QMouseEvent, QShowEvent
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


logger = logging.getLogger(__name__)

_RECORDER_ATTRIBUTE = "_screph_gui_crash_diagnostics"
_OBJECT_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]{0,95}$")
_HEARTBEAT_INTERVAL_MS = 5_000
_NAVIGATION_KEYS = {
    Qt.Key.Key_Return: "Return",
    Qt.Key.Key_Enter: "Enter",
    Qt.Key.Key_Escape: "Escape",
}
_MOUSE_EVENTS = {
    QEvent.Type.MouseButtonPress: "gui.mouse_press",
    QEvent.Type.MouseButtonRelease: "gui.mouse_release",
    QEvent.Type.MouseButtonDblClick: "gui.mouse_double_click",
}
_WINDOW_EVENTS = {
    QEvent.Type.Show: "gui.window_show",
    QEvent.Type.Hide: "gui.window_hide",
    QEvent.Type.Close: "gui.window_close",
}


def _safe_object_name(widget: QWidget | None) -> str:
    if widget is None:
        return ""
    try:
        value = str(widget.objectName() or "")
    except Exception:
        return ""
    return value if _OBJECT_NAME_RE.fullmatch(value) else ""


def _widget_context(receiver: QWidget) -> dict[str, object]:
    window = receiver.window()
    return {
        "receiver_class": type(receiver).__name__,
        "object_name": _safe_object_name(receiver),
        "window_class": type(window).__name__ if window is not None else "",
        "window_object_name": _safe_object_name(window),
    }


class GuiCrashDiagnosticsRecorder(QObject):
    """Own the bounded GUI-event telemetry for one ``QApplication``."""

    def __init__(self, app: QApplication, manager: object) -> None:
        super().__init__(app)
        self._app = app
        self._manager = manager
        self._stopped = False
        self._recording = False
        self._failure_logged = False
        self._unexpected_event_logged = False
        self._last_input_identity: tuple | None = None
        self._last_input_receiver: weakref.ref | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(_HEARTBEAT_INTERVAL_MS)
        self._timer.timeout.connect(self.record_heartbeat)
        app.installEventFilter(self)
        app.aboutToQuit.connect(self.stop)
        self._record("gui.started", {})
        self.record_heartbeat()
        self._timer.start()

    def eventFilter(self, receiver: QObject, event: QEvent) -> bool:  # noqa: N802
        if self._stopped or self._recording or not isinstance(receiver, QWidget):
            return False
        if not isinstance(event, QEvent):
            # Qt/PySide can supply an unrelated wrapper during model/widget churn
            # (observed QStandardItem on Windows). Its type() is a different
            # native method and can access invalid memory. Check Python types
            # before making any call through a borrowed event wrapper.
            if not self._unexpected_event_logged:
                self._unexpected_event_logged = True
                logger.warning("GUI diagnostics ignored non-QEvent wrapper: %s", type(event).__name__)
            return False
        if not isinstance(event, (QMouseEvent, QKeyEvent, QShowEvent, QHideEvent, QCloseEvent)):
            return False
        self._recording = True
        try:
            event_type = event.type()
            if event_type in _MOUSE_EVENTS or event_type == QEvent.Type.KeyPress:
                # An ignored input event travels up the parent chain and this
                # application filter sees every hop (about six per click). Qt
                # keeps the type, timestamp and global position of each hop's
                # copy; record the first hop only - the deepest receiver. The
                # ancestor check keeps two real presses apart when a synthetic
                # source leaves the timestamp at zero.
                identity = self._input_identity(event_type, event)
                previous_ref = self._last_input_receiver
                previous = previous_ref() if previous_ref is not None else None
                self._last_input_receiver = weakref.ref(receiver)
                if (
                    identity == self._last_input_identity
                    and previous is not None
                    and isValid(previous)
                    and receiver.isAncestorOf(previous)
                ):
                    return False
                self._last_input_identity = identity
            if event_type in _MOUSE_EVENTS:
                self._record_mouse(_MOUSE_EVENTS[event_type], receiver, event)
            elif event_type in _WINDOW_EVENTS and receiver.isWindow():
                self._write_breadcrumb(
                    _WINDOW_EVENTS[event_type], _widget_context(receiver)
                )
            elif event_type == QEvent.Type.KeyPress:
                self._record_navigation_key(receiver, event)
        except Exception as error:
            self._log_failure_once("GUI crash diagnostic event capture failed", error)
        finally:
            self._recording = False
        return False

    @staticmethod
    def _input_identity(event_type, event: QEvent) -> tuple:
        if isinstance(event, QMouseEvent):
            position = event.globalPosition()
            return (
                event_type, event.timestamp(), event.button(),
                round(position.x(), 2), round(position.y(), 2),
            )
        return (event_type, event.timestamp(), getattr(event, "key", lambda: None)())

    def _record_mouse(self, kind: str, receiver: QWidget, event: QEvent) -> None:
        button = getattr(event, "button", lambda: Qt.MouseButton.NoButton)()
        position = getattr(event, "position", lambda: None)()
        context = _widget_context(receiver)
        context.update(
            {
                "button": getattr(button, "name", "") or "",
                "x": int(position.x()) if position is not None else 0,
                "y": int(position.y()) if position is not None else 0,
            }
        )
        self._write_breadcrumb(kind, context)

    def _record_navigation_key(self, receiver: QWidget, event: QEvent) -> None:
        key = getattr(event, "key", lambda: None)()
        key_name = _NAVIGATION_KEYS.get(key)
        if key_name is None:
            return
        context = _widget_context(receiver)
        context["key"] = key_name
        self._write_breadcrumb("gui.navigation_key", context)

    def _record(self, kind: str, context: dict[str, object]) -> None:
        if self._stopped or self._recording:
            return
        self._recording = True
        try:
            self._write_breadcrumb(kind, context)
        except Exception as error:
            self._log_failure_once("GUI crash breadcrumb recording failed", error)
        finally:
            self._recording = False

    def _write_breadcrumb(self, kind: str, context: dict[str, object]) -> None:
        """Write while the caller owns the recorder reentrancy guard."""

        recorder = getattr(self._manager, "record_breadcrumb", None)
        if callable(recorder):
            recorder(kind, context=context)

    def record_heartbeat(self) -> None:
        if self._stopped or self._recording:
            return
        self._recording = True
        try:
            recorder = getattr(self._manager, "record_runtime_snapshot", None)
            if callable(recorder):
                recorder(gui_state=self._gui_state())
        except Exception as error:
            self._log_failure_once("GUI crash snapshot recording failed", error)
        finally:
            self._recording = False

    def _gui_state(self) -> dict[str, object]:
        active_window = self._app.activeWindow()
        active_popup = self._app.activePopupWidget()
        active_modal = self._app.activeModalWidget()
        return {
            "active_window_class": type(active_window).__name__ if active_window else "",
            "active_window_object_name": _safe_object_name(active_window),
            "active_popup_class": type(active_popup).__name__ if active_popup else "",
            "active_popup_object_name": _safe_object_name(active_popup),
            "active_modal_class": type(active_modal).__name__ if active_modal else "",
            "active_modal_object_name": _safe_object_name(active_modal),
            "qt_platform": QGuiApplication.platformName(),
            "qt_version": qVersion(),
            "gui_thread_ident": threading.get_ident(),
        }

    def _log_failure_once(self, message: str, error: BaseException) -> None:
        if self._failure_logged:
            return
        self._failure_logged = True
        logger.warning("%s: %s", message, error)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._timer.stop()
        try:
            self._app.removeEventFilter(self)
        except Exception as error:
            self._log_failure_once("GUI crash diagnostic filter removal failed", error)
        self._recording = True
        try:
            self._write_breadcrumb("gui.stopping", {})
        except Exception as error:
            self._log_failure_once("GUI crash stopping breadcrumb failed", error)
        finally:
            self._recording = False


def _detailed_level_active(manager: object) -> bool:
    state = getattr(manager, "detailed_diagnostics", None)
    # A manager without levels (test doubles, explicit probes) records.
    return True if state is None else bool(getattr(state, "active", False))


def install_gui_crash_diagnostics(
    app: QApplication | None,
    manager: object | None,
) -> GuiCrashDiagnosticsRecorder | None:
    """Make *app*'s single recorder match *manager*'s detailed level.

    Installs the recorder while the detailed level is active and stops a
    running one otherwise (or without a manager).
    """

    if app is None:
        return None
    existing = getattr(app, _RECORDER_ATTRIBUTE, None)
    running = (
        existing
        if isinstance(existing, GuiCrashDiagnosticsRecorder) and not existing._stopped
        else None
    )
    if manager is None or not _detailed_level_active(manager):
        if running is not None:
            running.stop()
        return None
    if running is not None:
        if running._manager is manager:
            return running
        running.stop()
    recorder = GuiCrashDiagnosticsRecorder(app, manager)
    setattr(app, _RECORDER_ATTRIBUTE, recorder)
    return recorder


def sync_gui_crash_diagnostics(
    settings_manager=None,
    app: QApplication | None = None,
) -> GuiCrashDiagnosticsRecorder | None:
    """Apply a changed detailed-diagnostics preference without a restart."""

    from utils.crash_reporting import (
        apply_detailed_crash_diagnostics_preference,
        get_crash_report_manager,
    )

    if settings_manager is not None:
        apply_detailed_crash_diagnostics_preference(settings_manager)
    return install_gui_crash_diagnostics(
        app if app is not None else QApplication.instance(),
        get_crash_report_manager(),
    )


__all__ = [
    "GuiCrashDiagnosticsRecorder",
    "install_gui_crash_diagnostics",
    "sync_gui_crash_diagnostics",
]
