"""Qt helpers shared inside the standalone Windows native-input laboratory."""

from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRunnable, Qt, Signal, Slot
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QVBoxLayout, QWidget


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class JsonlSessionLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.session_id = uuid.uuid4().hex
        self._file = self.path.open("a", encoding="utf-8")
        self._lock = threading.Lock()
        self._closed = False

    def write(self, level: str, event: str, **details: Any) -> dict[str, Any]:
        record = {
            "time": iso_now(),
            "session_id": self.session_id,
            "level": str(level).upper(),
            "event": str(event),
            "details": details,
        }
        with self._lock:
            if not self._closed:
                self._file.write(
                    json.dumps(record, ensure_ascii=False, default=str) + "\n"
                )
                self._file.flush()
        return record

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._file.close()


class InputTarget(QFrame):
    event_captured = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._last_move_log = 0.0
        self.setObjectName("nativeInputTarget")
        layout = QVBoxLayout(self)
        title = QLabel(self.tr("Область приёма Windows-событий"))
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(title)

        self.mouse_pad = QFrame(self)
        self.mouse_pad.setObjectName("nativeMousePad")
        self.mouse_pad.setMinimumHeight(180)
        self.mouse_pad.setMouseTracking(True)
        self.mouse_pad.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        mouse_layout = QVBoxLayout(self.mouse_pad)
        label = QLabel(self.tr("ЦЕЛЬ МЫШИ\nдвижение · клик · двойной клик · колесо"))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        mouse_layout.addWidget(label)
        layout.addWidget(self.mouse_pad, 1)

        layout.addWidget(QLabel(self.tr("Цель клавиатуры:")))
        self.keyboard_target = QLineEdit(self)
        self.keyboard_target.setObjectName("nativeKeyboardTarget")
        self.keyboard_target.setPlaceholderText(self.tr("Сюда будет напечатана тестовая строка"))
        layout.addWidget(self.keyboard_target)

        self.mouse_pad.installEventFilter(self)
        self.keyboard_target.installEventFilter(self)

    def mouse_target_center(self) -> tuple[int, int]:
        point = self.mouse_pad.mapToGlobal(self.mouse_pad.rect().center())
        return int(point.x()), int(point.y())

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        name = ""
        payload: dict[str, Any] = {
            "target": getattr(watched, "objectName", lambda: "")()
            or watched.__class__.__name__
        }
        event_type = event.type()
        if isinstance(event, QMouseEvent):
            name = {
                QEvent.Type.MouseButtonPress: "mouse_press",
                QEvent.Type.MouseButtonRelease: "mouse_release",
                QEvent.Type.MouseButtonDblClick: "mouse_double_click",
                QEvent.Type.MouseMove: "mouse_move",
            }.get(event_type, "")
            if name == "mouse_move":
                now = time.monotonic()
                if now - self._last_move_log < 0.1:
                    return super().eventFilter(watched, event)
                self._last_move_log = now
            if name:
                payload.update(
                    {
                        "button": int(event.button().value),
                        "buttons": int(event.buttons().value),
                        "x": round(float(event.position().x()), 2),
                        "y": round(float(event.position().y()), 2),
                        "global_x": round(float(event.globalPosition().x()), 2),
                        "global_y": round(float(event.globalPosition().y()), 2),
                    }
                )
        elif isinstance(event, QWheelEvent):
            name = "wheel"
            payload.update(
                {
                    "angle_x": int(event.angleDelta().x()),
                    "angle_y": int(event.angleDelta().y()),
                }
            )
        elif isinstance(event, QKeyEvent):
            name = {
                QEvent.Type.KeyPress: "key_press",
                QEvent.Type.KeyRelease: "key_release",
            }.get(event_type, "")
            if name:
                payload.update(
                    {
                        "key": int(event.key()),
                        "text": event.text(),
                        "autorepeat": bool(event.isAutoRepeat()),
                        "modifiers": int(event.modifiers().value),
                    }
                )
        elif event_type == QEvent.Type.FocusIn:
            name = "focus_in"
        elif event_type == QEvent.Type.FocusOut:
            name = "focus_out"
        elif event_type == QEvent.Type.Enter:
            name = "pointer_enter"
        elif event_type == QEvent.Type.Leave:
            name = "pointer_leave"
        if name:
            self.event_captured.emit(name, payload)
        return super().eventFilter(watched, event)


class WorkerSignals(QObject):
    """Owned by the application, so that the worker thread, which may drop the
    last reference to the job, never destroys an object of the GUI thread."""

    result = Signal(str, object)
    failed = Signal(str, str, str)
    finished = Signal(str)

    def __init__(self) -> None:
        super().__init__(QCoreApplication.instance())


class ActionWorker(QRunnable):
    def __init__(self, action: str, operation: Callable[[], Any]) -> None:
        super().__init__()
        self.action = action
        self.operation = operation
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            result = self.operation()
        except Exception as exc:
            self.signals.failed.emit(self.action, str(exc), traceback.format_exc())
        else:
            self.signals.result.emit(self.action, result)
        finally:
            self.signals.finished.emit(self.action)
            # Thread-safe: the GUI thread deletes it after the signals above.
            self.signals.deleteLater()


__all__ = ["ActionWorker", "InputTarget", "JsonlSessionLog", "iso_now"]
