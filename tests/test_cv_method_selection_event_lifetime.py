import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QComboBox, QWidget
from shiboken6 import delete, isValid

from screen_selector.cv.panel.method_selection import MethodSelectionController
from screen_selector.cv.panel.method_picker import _PopupKeys


@pytest.fixture
def controller(qapp, qtbot):
    panel = QWidget()
    controller = MethodSelectionController.__new__(MethodSelectionController)
    QObject.__init__(controller, panel)
    controller.panel = panel
    controller.picker = QComboBox(panel)
    controller.workspace = QWidget(panel)
    controller.workspace.linear_editor = QWidget(controller.workspace)
    controller.workspace.linear_editor.steps_list = QWidget(controller.workspace.linear_editor)
    controller.workspace.linear_editor._step_settings_windows = {}
    controller.workspace.graph_host = QWidget(controller.workspace)
    controller._mutating = False
    yield controller
    if isValid(panel):
        delete(panel)


def test_unrelated_and_deleted_event_wrappers_are_ignored(controller):
    for event_type in (QEvent.Type.LanguageChange, QEvent.Type.Destroy, QEvent.Type.DeferredDelete):
        assert not controller.eventFilter(controller.panel, QEvent(event_type))
    assert not controller.eventFilter(QObject(), QFocusEvent(QEvent.Type.FocusIn))
    event = QFocusEvent(QEvent.Type.FocusIn)
    delete(event)
    assert not controller.eventFilter(controller.panel, event)
    receiver = QWidget()
    delete(receiver)
    assert not controller.eventFilter(receiver, QFocusEvent(QEvent.Type.FocusIn))


@pytest.mark.parametrize("attribute", ("picker", "workspace", "panel"))
def test_partially_destroyed_panel_is_ignored(controller, attribute):
    receiver = QWidget()
    try:
        delete(getattr(controller, attribute))
        assert not controller.eventFilter(receiver, QFocusEvent(QEvent.Type.FocusIn))
    finally:
        delete(receiver)


def test_deleted_settings_window_does_not_block_live_step_focus(controller):
    editor = controller.workspace.linear_editor
    stale = QWidget()
    editor._step_settings_windows["stale"] = stale
    delete(stale)
    assert not controller.eventFilter(editor.steps_list, QFocusEvent(QEvent.Type.FocusIn))
    assert controller._step_region_active
    assert controller._settings_step_id == ""


def test_popup_keys_ignore_foreign_and_deleted_wrappers(qapp, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent

    picker = QComboBox()
    observer = _PopupKeys(picker)
    assert not observer.eventFilter(QObject(), QEvent(QEvent.Type.LanguageChange))
    assert not observer.eventFilter(picker, QFocusEvent(QEvent.Type.FocusIn))
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    delete(event)
    assert not observer.eventFilter(picker, event)
    receiver = QWidget()
    delete(receiver)
    live_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    assert not observer.eventFilter(receiver, live_event)
    delete(picker)
    assert not observer.eventFilter(QObject(), live_event)
