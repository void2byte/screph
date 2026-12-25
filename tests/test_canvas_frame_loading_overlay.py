from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from screen_selector.selector.ui.canvas.widgets.frame_loading_overlay import (
    CanvasFrameLoadingOverlay,
)


class _CanvasParent(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.pointer_events = 0

    def event(self, event) -> bool:
        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Wheel,
            QEvent.Type.ContextMenu,
        ):
            self.pointer_events += 1
        return super().event(event)


def test_loading_overlay_covers_parent_blocks_pointer_and_preserves_focus(qtbot) -> None:
    parent = _CanvasParent()
    parent.resize(320, 180)
    qtbot.addWidget(parent)
    focus_target = QLineEdit(parent)
    focus_target.move(5, 5)
    overlay = CanvasFrameLoadingOverlay(parent)
    parent.show()
    focus_target.setFocus()
    qtbot.waitUntil(focus_target.hasFocus)

    overlay.set_loading_frame(4)
    assert overlay.objectName() == "canvasFrameLoadingOverlay"
    assert overlay.geometry() == parent.rect()
    assert overlay.isVisible()
    assert overlay._timer.isActive()
    assert overlay.accessibleName() == "Загрузка кадра 5…"
    assert focus_target.hasFocus()

    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton)
    pos = QPoint(100, 70)
    QApplication.sendEvent(
        overlay,
        QWheelEvent(pos, overlay.mapToGlobal(pos), QPoint(), QPoint(0, 120),
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.ScrollUpdate, False),
    )
    QApplication.sendEvent(
        overlay,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, overlay.mapToGlobal(pos)),
    )
    assert parent.pointer_events == 0
    assert focus_target.hasFocus()

    parent.resize(410, 220)
    assert overlay.geometry() == parent.rect()
    overlay.set_loading_frame(None)
    assert not overlay.isVisible()
    assert not overlay._timer.isActive()
    assert overlay.accessibleName() == ""


def test_overlay_stops_animation_on_error_hide_and_close(qtbot) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    overlay = CanvasFrameLoadingOverlay(parent)
    parent.show()

    overlay.set_loading_frame(0)
    assert overlay._timer.isActive()
    overlay.set_error(0, "Файл недоступен")
    assert overlay.isVisible()
    assert not overlay._timer.isActive()
    assert overlay.accessibleName() == "Не удалось загрузить кадр 1: Файл недоступен"

    overlay.set_loading_frame(1)
    assert overlay._timer.isActive()
    overlay.hide()
    assert not overlay._timer.isActive()
    overlay.set_loading_frame(2)
    assert overlay._timer.isActive()
    overlay.close()
    assert not overlay._timer.isActive()


def test_hidden_parent_never_runs_spinner(qtbot) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    overlay = CanvasFrameLoadingOverlay(parent)
    overlay.set_loading_frame(0)
    assert not overlay.isVisible()
    assert not overlay._timer.isActive()
    parent.show()
    assert overlay.isVisible()
    assert overlay._timer.isActive()
    parent.hide()
    assert not overlay._timer.isActive()
