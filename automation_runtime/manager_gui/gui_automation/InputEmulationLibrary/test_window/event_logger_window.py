#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Fullscreen Qt window that records input events to a fresh JSONL log."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QWidget, QVBoxLayout


MODULE_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_PATH = MODULE_DIR / "window_events.jsonl"


EVENT_NAMES = {
    QEvent.Type.Close: "close",
    QEvent.Type.Enter: "enter",
    QEvent.Type.FocusIn: "focus_in",
    QEvent.Type.FocusOut: "focus_out",
    QEvent.Type.Hide: "hide",
    QEvent.Type.KeyPress: "key_press",
    QEvent.Type.KeyRelease: "key_release",
    QEvent.Type.Leave: "leave",
    QEvent.Type.MouseButtonDblClick: "mouse_button_double_click",
    QEvent.Type.MouseButtonPress: "mouse_button_press",
    QEvent.Type.MouseButtonRelease: "mouse_button_release",
    QEvent.Type.MouseMove: "mouse_move",
    QEvent.Type.Move: "move",
    QEvent.Type.Resize: "resize",
    QEvent.Type.Show: "show",
    QEvent.Type.Wheel: "wheel",
    QEvent.Type.WindowActivate: "window_activate",
    QEvent.Type.WindowDeactivate: "window_deactivate",
}


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _point_payload(point: QPoint) -> dict[str, int]:
    return {"x": int(point.x()), "y": int(point.y())}


def _buttons_payload(buttons: Qt.MouseButton | Qt.MouseButtons) -> list[str]:
    result: list[str] = []
    mapping = (
        (Qt.MouseButton.LeftButton, "left"),
        (Qt.MouseButton.RightButton, "right"),
        (Qt.MouseButton.MiddleButton, "middle"),
        (Qt.MouseButton.BackButton, "back"),
        (Qt.MouseButton.ForwardButton, "forward"),
    )
    for flag, name in mapping:
        if buttons & flag:
            result.append(name)
    return result


def _event_payload(event: QEvent) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if isinstance(event, QMouseEvent):
        payload.update(
            {
                "button": _buttons_payload(event.button()),
                "buttons": _buttons_payload(event.buttons()),
                "position": {
                    "x": round(float(event.position().x()), 3),
                    "y": round(float(event.position().y()), 3),
                },
                "global_position": {
                    "x": round(float(event.globalPosition().x()), 3),
                    "y": round(float(event.globalPosition().y()), 3),
                },
            }
        )
    elif isinstance(event, QWheelEvent):
        payload.update(
            {
                "angle_delta": _point_payload(event.angleDelta()),
                "pixel_delta": _point_payload(event.pixelDelta()),
                "position": {
                    "x": round(float(event.position().x()), 3),
                    "y": round(float(event.position().y()), 3),
                },
                "global_position": {
                    "x": round(float(event.globalPosition().x()), 3),
                    "y": round(float(event.globalPosition().y()), 3),
                },
            }
        )
    elif isinstance(event, QKeyEvent):
        payload.update(
            {
                "key": int(event.key()),
                "text": event.text(),
                "autorepeat": event.isAutoRepeat(),
                "modifiers": int(event.modifiers().value),
            }
        )
    return payload


class EventLoggerWindow(QMainWindow):
    """A fullscreen Qt target that logs every relevant action on itself."""

    def __init__(self, log_path: Path = DEFAULT_LOG_PATH) -> None:
        super().__init__()
        self.log_path = log_path
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_file = self.log_path.open("w", encoding="utf-8")
        self._closed = False

        self.setWindowTitle(self.tr("Журнал событий эмуляции ввода"))
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)

        central = QWidget(self)
        central.setObjectName("event_logger_target")
        central.setMouseTracking(True)
        central.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(48, 48, 48, 48)

        label = QLabel(self.tr("Тестовая область эмуляции ввода"), central)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMouseTracking(True)
        label.setStyleSheet(
            "font-size: 34px; font-weight: 700; color: palette(window-text);"
        )
        layout.addWidget(label, 1)

        central.setStyleSheet("background: palette(window);")
        self.setCentralWidget(central)

        QApplication.instance().installEventFilter(self)
        self._write_event("logger_started", {"log_path": str(self.log_path)})

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        if self._belongs_to_window(watched) and event.type() in EVENT_NAMES:
            self._write_qevent(watched, event)
        return super().eventFilter(watched, event)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._write_event("logger_stopped", {})
        self._closed = True
        self._log_file.close()
        super().closeEvent(event)

    def _belongs_to_window(self, watched: object) -> bool:
        if watched is self:
            return True
        if isinstance(watched, QWidget):
            return watched.window() is self
        return False

    def _write_qevent(self, watched: object, event: QEvent) -> None:
        event_name = EVENT_NAMES.get(event.type(), f"event_{int(event.type())}")
        payload = {
            "watched": getattr(watched, "objectName", lambda: "")()
            or watched.__class__.__name__,
            "qt_type": int(event.type()),
        }
        payload.update(_event_payload(event))
        self._write_event(event_name, payload)

    def _write_event(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        record = {"time": _iso_now(), "event": event_name, **payload}
        self._log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._log_file.flush()


def run(log_path: Path = DEFAULT_LOG_PATH, auto_close_ms: int = 0) -> int:
    app = QApplication(sys.argv[:1])
    window = EventLoggerWindow(log_path)
    screen = app.primaryScreen()
    if screen is None:
        raise RuntimeError('No primary screen for the input test window')
    window.setScreen(screen)
    window.setGeometry(screen.geometry())
    if auto_close_ms > 0:
        QTimer.singleShot(auto_close_ms, window.close)
    window.showFullScreen()
    window.raise_()
    window.activateWindow()
    print('EVENT_LOGGER_READY ' + json.dumps({'hwnd': int(window.winId()), 'pid': os.getpid(), 'log_path': str(log_path)}), flush=True)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-path", type=Path, default=DEFAULT_LOG_PATH)
    parser.add_argument("--auto-close-ms", type=int, default=0)
    args = parser.parse_args(argv)
    return run(args.log_path, args.auto_close_ms)


if __name__ == "__main__":
    raise SystemExit(main())
