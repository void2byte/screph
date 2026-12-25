"""Borrowing preserves the actual button and its owning layout contract."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRect, Qt
from PySide6.QtWidgets import (QFormLayout, QGridLayout, QHBoxLayout, QPushButton,
                               QVBoxLayout, QWidget)
from shiboken6 import delete, isValid

from screph_character.demos.borrowed_control import BorrowedControl
from screph_character.demos.showcase_director import CharacterDirector
from application_test_lab.guided_tour.clock import ActiveClock
from screen_selector.cv.widgets.flow_layout import FlowLayout


@pytest.mark.parametrize("layout_type", [QHBoxLayout, QVBoxLayout])
def test_box_slot_settings_and_actual_click_survive_borrow(qtbot, layout_type):
    window = QWidget()
    qtbot.addWidget(window)
    layout = layout_type(window)
    before, button, after = [QPushButton(name) for name in ("Before", "Borrow", "After")]
    layout.addWidget(before, 2)
    layout.addWidget(button, 3, Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(after, 4)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setMinimumSize(80, 30)
    button.setMaximumSize(240, 60)
    button.setProperty("retained", "value")
    window.resize(500, 300)
    window.show()
    QCoreApplication.processEvents()
    geometry = button.geometry()
    settings = (button.minimumSize(), button.maximumSize(), button.sizePolicy(), button.focusPolicy())
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))

    borrowed = BorrowedControl(button)
    QCoreApplication.processEvents()
    assert layout.itemAt(1).widget() is borrowed.host
    assert [layout.stretch(i) for i in range(3)] == [2, 3, 4]
    assert borrowed.host.focusProxy() is button
    before.setFocus()
    qtbot.mouseMove(before)
    assert borrowed.host.push(QPointF(8, 3))
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]
    borrowed.close()
    borrowed.close()
    QCoreApplication.processEvents()
    assert button.parentWidget() is window
    assert [layout.itemAt(i).widget() for i in range(3)] == [before, button, after]
    assert [layout.stretch(i) for i in range(3)] == [2, 3, 4]
    assert layout.itemAt(1).alignment() == Qt.AlignmentFlag.AlignCenter
    assert button.geometry() == geometry
    assert (button.minimumSize(), button.maximumSize(), button.sizePolicy(), button.focusPolicy()) == settings
    assert button.property("retained") == "value"
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True, True]


def test_nested_grid_position_span_hidden_and_focus_proxy(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    root = QVBoxLayout(window)
    grid = QGridLayout()
    root.addLayout(grid)
    button = QPushButton("Borrow")
    proxy = QPushButton("Proxy", window)
    button.setFocusProxy(proxy)
    grid.addWidget(button, 2, 3, 2, 4, Qt.AlignmentFlag.AlignRight)
    button.hide()
    borrowed = BorrowedControl(button)
    assert grid.getItemPosition(grid.indexOf(borrowed.host)) == (2, 3, 2, 4)
    borrowed.host.close()
    assert button.parentWidget() is window
    assert grid.getItemPosition(grid.indexOf(button)) == (2, 3, 2, 4)
    assert grid.itemAt(grid.indexOf(button)).alignment() == Qt.AlignmentFlag.AlignRight
    assert button.isHidden()
    assert button.focusProxy() is proxy
    borrowed.close()


@pytest.mark.parametrize("target", ["control", "host", "window", "deferred_host"])
def test_deleted_participants_are_safe(qtbot, target):
    window = QWidget()
    layout = QHBoxLayout(window)
    button = QPushButton("Borrow")
    layout.addWidget(button)
    borrowed = BorrowedControl(button)
    if target == "deferred_host":
        borrowed.host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert isValid(button)
        assert button.parentWidget() is window
        assert layout.itemAt(0).widget() is button
    else:
        delete({"control": button, "host": borrowed.host, "window": window}[target])
    borrowed.close()
    borrowed.close()
    if isValid(window):
        delete(window)


def test_unsupported_layout_is_rejected_before_mutation(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    layout = QFormLayout(window)
    button = QPushButton("Borrow")
    layout.addRow(button)
    with pytest.raises(ValueError, match="box, grid or CV FlowLayout"):
        BorrowedControl(button)
    assert button.parentWidget() is window
    assert layout.itemAt(0).widget() is button


def test_actual_cv_flow_restores_order_alignment_input_and_style_reflow(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    root = QVBoxLayout(window)
    flow = FlowLayout()
    root.addLayout(flow)
    buttons = [QPushButton(name) for name in ("Before", "Apply", "After")]
    before, button, after = buttons
    for child in buttons:
        flow.addWidget(child)
    flow.setAlignment(button, Qt.AlignmentFlag.AlignVCenter)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    window.resize(440, 180)
    window.show()
    QCoreApplication.processEvents()
    geometries = [child.geometry() for child in buttons]
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))

    borrowed = BorrowedControl(button)
    QCoreApplication.processEvents()
    assert [flow.itemAt(i).widget() for i in range(3)] == [before, borrowed.host, after]
    assert flow.itemAt(1).alignment() == Qt.AlignmentFlag.AlignVCenter
    before.setFocus()
    qtbot.mouseMove(before)
    assert borrowed.host.push(QPointF(8, 3))
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]
    borrowed.close()
    QCoreApplication.processEvents()
    assert [flow.itemAt(i).widget() for i in range(3)] == buttons
    assert flow.itemAt(1).alignment() == Qt.AlignmentFlag.AlignVCenter
    assert [child.geometry() for child in buttons] == geometries
    assert button.parentWidget() is window
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True, True]

    # The restored button and tail both must still receive FlowLayout's style
    # filter: its queued reflow returns deliberately displaced item geometry.
    for child in (button, after):
        expected = child.geometry()
        child.setGeometry(QRect(300, 120, expected.width(), expected.height()))
        QCoreApplication.sendEvent(child, QEvent(QEvent.Type.StyleChange))
        qtbot.waitUntil(lambda: child.geometry() == expected)


def test_director_presents_then_pushes_borrowed_actual_flow_button(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(1000, 700)
    row = QWidget(window)
    row.setGeometry(320, 230, 440, 100)
    root = QVBoxLayout(row)
    flow = FlowLayout()
    root.addLayout(flow)
    buttons = [QPushButton(name) for name in ("Before", "Apply", "After")]
    before, button, after = buttons
    button.setObjectName("CVApplyNowButton")
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    for child in buttons:
        flow.addWidget(child)
    flow.setAlignment(button, Qt.AlignmentFlag.AlignVCenter)
    window.show()
    qtbot.waitExposed(window)
    QCoreApplication.processEvents()
    geometry = button.geometry()
    settings = (button.minimumSize(), button.maximumSize(), button.sizePolicy(), button.focusPolicy())
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicked == [True]

    borrowed = BorrowedControl(button)
    QCoreApplication.processEvents()
    resting = button.geometry()
    before.setFocus()
    qtbot.mouseMove(before)
    now = [0.0]
    director = CharacterDirector(SimpleNamespace(clock=ActiveClock(lambda: now[0])))

    def advance_until(predicate):
        for _ in range(200):
            if predicate():
                return
            now[0] += .05
            director.advance()
        pytest.fail("Character cue did not reach its expected phase within 10 active seconds")

    try:
        assert director.set_host(window)
        advance_until(lambda: director.active is None)
        present = director.cue("present", button, hold=1.2, scale=2.6)
        assert present["accepted"]
        advance_until(lambda: director.actor.presentation.state == "hold")
        assert director.actor.robot.holding
        assert director.actor.presentation.item.isVisible()
        assert present["max_zoom"] > 2
        assert present["target"]["object_name"] == "CVApplyNowButton"
        assert button.parentWidget() is borrowed.host
        assert button.geometry() == resting
        advance_until(lambda: present["completed"] or present["interrupted"])
        assert present["completed"] and not present["interrupted"]
        assert director.actor.presentation.item is None
        assert not director.actor.robot.holding
        assert button.geometry() == resting

        push = director.cue("push", button)
        assert push["accepted"]
        advance_until(lambda: push.get("max_push_offset", 0) > 0)
        assert borrowed.host.busy and not borrowed.host.offset.isNull()
        assert button.geometry() != resting
        advance_until(lambda: push["completed"] or push["interrupted"])
        assert push["completed"] and not push["interrupted"]
        assert push["push_restored"] and push["push_offset"] == 0
        assert not borrowed.host.busy and button.geometry() == resting
        assert clicked == [True]
    finally:
        director.close()
        borrowed.close()
    QCoreApplication.processEvents()
    assert button.parentWidget() is row
    assert [flow.itemAt(i).widget() for i in range(3)] == buttons
    assert flow.itemAt(1).alignment() == Qt.AlignmentFlag.AlignVCenter
    assert button.geometry() == geometry
    assert (button.minimumSize(), button.maximumSize(), button.sizePolicy(), button.focusPolicy()) == settings
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicked == [True, True]
