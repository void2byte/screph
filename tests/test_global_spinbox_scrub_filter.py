from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QSpinBox, QVBoxLayout, QWidget

from screen_selector.shared.widgets.scrub_spinbox import (
    NumericParamControl,
    install_global_spinbox_scrubbing,
)


@pytest.fixture(params=["global-int", "global-float", "managed-int", "managed-float"])
def numeric_field(qtbot, request):
    install_global_spinbox_scrubbing()
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    kind = "float" if request.param.endswith("float") else "int"
    if request.param.startswith("managed"):
        owner = NumericParamControl(SimpleNamespace(
            name="number", label="Number", kind=kind, default=12345,
            min_value=0, max_value=99999, step=1,
        ), 12345)
        spin = owner.primary_widget()
    else:
        owner = spin = QDoubleSpinBox() if kind == "float" else QSpinBox()
        spin.setRange(0, 99999)
        spin.setValue(12345)
    layout.addWidget(owner)
    host.resize(350, 120)
    host.show()
    qtbot.waitExposed(host)
    yield host, spin
    host.close()
    # Keep a failing cursor regression from contaminating later Qt tests.
    while QApplication.overrideCursor() is not None:
        QApplication.restoreOverrideCursor()


def send_mouse(target, event_type, point, *, button=Qt.MouseButton.NoButton,
               buttons=Qt.MouseButton.LeftButton):
    local = QPointF(point)
    global_pos = QPointF(target.mapToGlobal(point))
    QApplication.sendEvent(target, QMouseEvent(
        event_type, local, global_pos, button, buttons, Qt.KeyboardModifier.NoModifier,
    ))


def drag(spin):
    editor = spin.lineEdit()
    start = editor.rect().center()
    send_mouse(editor, QEvent.Type.MouseButtonPress, start, button=Qt.MouseButton.LeftButton)
    end = start + QPoint(24, 0)
    send_mouse(editor, QEvent.Type.MouseMove, end)
    return end


def test_click_after_scrub_places_caret_at_mouse(numeric_field, qtbot):
    _, spin = numeric_field
    editor = spin.lineEdit()
    end = drag(spin)
    send_mouse(editor, QEvent.Type.MouseButtonRelease, end,
               button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.NoButton)
    assert spin.value() > 12345
    # Click between digits, so both select-all and an end-of-text fallback fail.
    point = next(QPoint(x, editor.height() // 2) for x in range(editor.width())
                 if editor.cursorPositionAt(QPoint(x, editor.height() // 2)) == 2)
    qtbot.mouseClick(editor, Qt.MouseButton.LeftButton, pos=point)
    assert not editor.hasSelectedText()
    assert editor.cursorPosition() == 2
    assert editor.cursor().shape() == Qt.CursorShape.IBeamCursor
    before = editor.text()
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    assert editor.text() == before[:1] + before[2:]


def test_scrub_cursor_does_not_override_other_windows(numeric_field):
    _, spin = numeric_field
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    drag(spin)
    assert spin.lineEdit().cursor().shape() == Qt.CursorShape.SizeHorCursor
    assert QApplication.overrideCursor().shape() == Qt.CursorShape.WaitCursor


def test_release_outside_field_finishes_gesture(numeric_field):
    host, spin = numeric_field
    end = drag(spin)
    send_mouse(host, QEvent.Type.MouseButtonRelease, QPoint(300, 100),
               button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.NoButton)
    value = spin.value()
    assert QApplication.overrideCursor() is None
    assert spin.lineEdit().cursor().shape() == Qt.CursorShape.IBeamCursor
    send_mouse(spin.lineEdit(), QEvent.Type.MouseMove, end + QPoint(20, 0))
    assert spin.value() == value


def test_read_only_field_cannot_scrub(numeric_field):
    _, spin = numeric_field
    spin.setReadOnly(True)
    end = drag(spin)
    send_mouse(spin.lineEdit(), QEvent.Type.MouseButtonRelease, end,
               button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.NoButton)
    assert spin.value() == 12345
    assert QApplication.overrideCursor() is None


def test_release_delivered_to_window_clears_global_drag(qtbot):
    spin = QSpinBox()
    qtbot.addWidget(spin)
    scrub = install_global_spinbox_scrubbing()
    spin.show()
    qtbot.waitExposed(spin)
    drag(spin)
    assert scrub.active_spinbox is spin
    send_mouse(spin.windowHandle(), QEvent.Type.MouseButtonRelease, QPoint(-20, -20),
               button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.NoButton)
    assert scrub.active_spinbox is None


@pytest.mark.parametrize("interruption", ["hide", "deactivate", "focus-out", "delete"])
def test_interrupted_scrub_releases_cursor_and_timer(numeric_field, qtbot, interruption):
    host, spin = numeric_field
    editor = spin.lineEdit()
    drag(spin)
    if interruption == "hide":
        host.hide()
    elif interruption == "deactivate":
        QApplication.instance().applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)
    elif interruption == "focus-out":
        QApplication.sendEvent(editor, QFocusEvent(QEvent.Type.FocusOut))
    else:
        spin.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert QApplication.overrideCursor() is None
    assert install_global_spinbox_scrubbing().active_spinbox is None
    if interruption != "delete":
        assert editor.cursor().shape() == Qt.CursorShape.IBeamCursor
        value = spin.value()
        qtbot.wait(80)  # More than two auto-repeat ticks after cancellation.
        assert spin.value() == value


def test_double_click_selects_number_without_starting_scrub(numeric_field, qtbot):
    _, spin = numeric_field
    editor = spin.lineEdit()
    qtbot.mouseDClick(editor, Qt.MouseButton.LeftButton, pos=editor.rect().center())
    assert editor.selectedText() == editor.text()
    assert editor.cursor().shape() == Qt.CursorShape.IBeamCursor
    assert QApplication.overrideCursor() is None
    value = spin.value()
    send_mouse(editor, QEvent.Type.MouseMove, editor.rect().center() + QPoint(30, 0))
    assert spin.value() == value


def test_other_button_release_does_not_finish_left_drag(numeric_field):
    _, spin = numeric_field
    editor = spin.lineEdit()
    end = drag(spin)
    send_mouse(editor, QEvent.Type.MouseButtonRelease, end, button=Qt.MouseButton.RightButton)
    value = spin.value()
    send_mouse(editor, QEvent.Type.MouseMove, end + QPoint(10, 0))
    assert spin.value() > value
    send_mouse(editor, QEvent.Type.MouseButtonRelease, end + QPoint(10, 0),
               button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.NoButton)
    assert editor.cursor().shape() == Qt.CursorShape.IBeamCursor


def test_global_scrub_filter_ignores_language_change_on_spinbox_editor(qtbot):
    app = QApplication.instance()
    assert app is not None
    install_global_spinbox_scrubbing(app)
    spin = QSpinBox()
    qtbot.addWidget(spin)
    spin.show()

    QApplication.sendEvent(spin.lineEdit(), QEvent(QEvent.Type.LanguageChange))

    assert spin.isVisible()


def test_global_scrub_filter_does_not_inspect_unrelated_event_objects(qtbot):
    app = QApplication.instance()
    assert app is not None
    scrub_filter = install_global_spinbox_scrubbing(app)
    spin = QSpinBox()
    qtbot.addWidget(spin)

    class UnrelatedEvent:
        def type(self):
            raise AssertionError("unrelated events must not be inspected")

    assert scrub_filter.eventFilter(spin.lineEdit(), UnrelatedEvent()) is False
