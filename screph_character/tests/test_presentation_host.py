"""Presentation movement preserves real controls and layout ownership."""
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QMenu, QPushButton, QWidget)
from shiboken6 import isValid

from screph_character.presentation.host import PresentationHost


def surface(qtbot, *, focus=False):
    if QApplication.platformName() != "offscreen":
        pytest.skip("moves the system cursor")
    window = QWidget()
    qtbot.addWidget(window)
    layout = QHBoxLayout(window)
    button = QPushButton("Pushable")
    if not focus:
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    host = PresentationHost(button)
    neighbor = QPushButton("Neighbor")
    layout.addWidget(host)
    layout.addWidget(neighbor)
    window.resize(480, 180)
    window.show()
    window.raise_()
    window.activateWindow()
    qtbot.waitExposed(window)
    qtbot.waitUntil(lambda: window.isActiveWindow())
    QCursor.setPos(window.mapToGlobal(QPoint(-100, -100)))
    neighbor.setFocus()
    QCoreApplication.processEvents()
    return window, host, button, neighbor


def test_push_returns_exactly_and_preserves_layout_clicks_effect(qtbot):
    window, host, button, neighbor = surface(qtbot)
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    effect = QGraphicsOpacityEffect(button)
    button.setGraphicsEffect(effect)
    base = host.resting_rect
    neighbor_geometry = neighbor.geometry()
    host_geometry = host.geometry()
    assert host.push(QPointF(100, -100))
    assert host.offset == QPointF(12, -12)
    assert button.geometry() != base
    for _ in range(75):
        host.advance(.02)
        assert neighbor.geometry() == neighbor_geometry
        assert host.geometry() == host_geometry
    assert not host.busy and host.offset == QPointF()
    assert button.geometry() == base
    assert clicks == [] and button.graphicsEffect() is effect
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]
    assert host.property("robotObstacle") is False
    assert button.property("robotObstacle") is None


def test_interaction_rejects_push_and_resets_active_motion(qtbot):
    window, host, button, neighbor = surface(qtbot, focus=True)
    assert host.push(QPointF(9, 0))
    button.setFocus()
    QCoreApplication.processEvents()
    assert not host.busy and button.geometry() == host.resting_rect
    assert not host.push(QPointF(9, 0))
    neighbor.setFocus()
    button.setDown(True)
    assert not host.push(QPointF(9, 0))
    button.setDown(False)
    button.setEnabled(False)
    assert not host.push(QPointF(9, 0))
    button.setEnabled(True)
    button.hide()
    assert not host.push(QPointF(9, 0))
    button.show()
    QCoreApplication.processEvents()
    window.raise_()
    window.activateWindow()
    qtbot.waitUntil(lambda: QApplication.widgetAt(button.mapToGlobal(button.rect().center())) is button)
    qtbot.mouseMove(button, button.rect().center())
    qtbot.waitUntil(button.underMouse)
    assert not host.push(QPointF(9, 0))
    QCursor.setPos(window.mapToGlobal(QPoint(-100, -100)))


def test_resize_updates_base_and_sizing_contract(qtbot):
    window, host, button, neighbor = surface(qtbot)
    assert host.sizeHint() == button.sizeHint() + host.minimumSize()
    assert host.sizePolicy() == button.sizePolicy()
    assert host.focusProxy() is button
    old_base = host.resting_rect
    assert host.push(QPointF(8, 3))
    window.resize(650, 220)
    QCoreApplication.processEvents()
    assert host.resting_rect != old_base
    assert button.geometry().topLeft() == host.resting_rect.topLeft() + QPoint(8, 3)
    host.advance(2)
    assert button.geometry() == host.resting_rect


def test_spring_is_independent_of_advance_partition(qtbot):
    window, host, button, neighbor = surface(qtbot)
    assert host.push(QPointF(10, 4))
    host.advance(.3)
    expected = host.offset
    host.reset()
    assert host.push(QPointF(10, 4))
    for _ in range(30):
        host.advance(.01)
    assert host.offset.x() == pytest.approx(expected.x())
    assert host.offset.y() == pytest.approx(expected.y())


def test_popup_close_and_deleted_control_cleanup(qtbot):
    window, host, button, neighbor = surface(qtbot)
    assert host.push(QPointF(9, 0))
    menu = QMenu(window)
    menu.addAction("Action")
    menu.popup(window.mapToGlobal(QPoint(20, 20)))
    QCoreApplication.processEvents()
    assert not host.busy and not host.push(QPointF(9, 0))
    menu.close()
    QCursor.setPos(window.mapToGlobal(QPoint(-100, -100)))
    neighbor.setFocus()
    QCoreApplication.processEvents()
    assert host.push(QPointF(9, 0))
    host.close()
    assert not host.busy and button.geometry() == host.resting_rect
    assert not host.push(QPointF(9, 0))
    button.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(button)
    host.advance(2)
    host.reset()
    assert not host.push(QPointF(9, 0))


def test_height_for_width_and_fixed_constraints(qtbot):
    label = QLabel("A wrapped label " * 10)
    label.setWordWrap(True)
    label.setMinimumWidth(50)
    label.setMaximumWidth(200)
    host = PresentationHost(label, margin=7)
    qtbot.addWidget(host)
    host.show()
    QCoreApplication.processEvents()
    assert host.hasHeightForWidth()
    assert host.heightForWidth(120) == label.heightForWidth(106) + 14
    assert host.minimumWidth() == 64 and host.maximumWidth() == 214
    label.setFixedHeight(40)
    QCoreApplication.processEvents()
    # The size update posts a layout request to its immediate parent.
    assert host.minimumHeight() == host.maximumHeight() == 54


def test_deleted_host_during_motion_is_safe_to_advance(qtbot):
    window, host, button, neighbor = surface(qtbot)
    assert host.push(QPointF(9, 0))
    host.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(host) and not isValid(button)
    host.advance(.1)
    assert not host.busy and host.offset == QPointF()
