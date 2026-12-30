"""Workspace-level affordances of the Selector shell around the Canvas."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QLineEdit, QMainWindow, QWidget
from shiboken6 import isValid

from screen_selector.selector.ui.canvas.workspace.authoring_status_bar import IntentLabel
from screen_selector.selector.ui.canvas.workspace.pane_widget import PaneTitleEdit
from screen_selector.selector.ui.shell import dock_corners, window_state
from screen_selector.selector.ui.shell.panel_toggles import PanelToggles


def _window(qtbot, *, closable=True, show=True):
    window = QMainWindow()
    qtbot.addWidget(window)
    pane = QWidget(window)
    pane.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    window.setCentralWidget(pane)
    window.canvas_workspace = SimpleNamespace(active_pane=lambda: pane)
    features = QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable
    if closable:
        features |= QDockWidget.DockWidgetFeature.DockWidgetClosable
    for name, area, text, key in (
        ("tools", Qt.DockWidgetArea.LeftDockWidgetArea, "Панель инструментов", "Ctrl+T"),
        ("info", Qt.DockWidgetArea.RightDockWidgetArea, "Информационная панель", "Ctrl+I"),
        ("capture", Qt.DockWidgetArea.BottomDockWidgetArea, "Панель захвата экрана", "Ctrl+Shift+C"),
    ):
        dock = QDockWidget(name, window)
        dock.setObjectName(name + "_dock")
        dock.setFeatures(features)
        dock.setWidget(QLineEdit(dock))
        window.addDockWidget(area, dock)
        action = dock.toggleViewAction()
        action.setText(text)
        action.setShortcut(QKeySequence(key))
        setattr(window, name + "_dock", dock)
        setattr(window, f"_selector_{name}_dock_action", action)
    window.resize(900, 600)
    if show:
        window.show()
        qtbot.waitExposed(window)
    return window, pane


def test_panel_switches_hide_and_show_docks_through_their_view_actions(qtbot):
    window, _pane = _window(qtbot)
    toggles = PanelToggles(window)
    button = toggles.buttons["info"]

    assert button.isChecked() and button.isEnabled()
    assert button.accessibleName() == "Информационная панель"
    assert "Ctrl+I" in button.toolTip()

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert window.info_dock.isHidden()
    assert not button.isChecked()
    assert not window._selector_info_dock_action.isChecked()

    # The menu action and the switch are one state, whoever changes it.
    window._selector_info_dock_action.trigger()
    assert not window.info_dock.isHidden()
    assert button.isChecked()


def test_switch_is_disabled_when_qt_refuses_to_hide_the_dock(qtbot):
    """Qt disables the view action of a dock without the closable feature."""
    window, _pane = _window(qtbot, closable=False)
    toggles = PanelToggles(window)

    assert not window._selector_tools_dock_action.isEnabled()
    assert not toggles.buttons["tools"].isEnabled()


def test_hiding_a_panel_returns_keyboard_focus_to_the_canvas(qtbot):
    window, pane = _window(qtbot)
    PanelToggles(window)
    window.activateWindow()
    editor = window.info_dock.widget()
    editor.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is editor)

    window._selector_info_dock_action.trigger()

    qtbot.waitUntil(lambda: QApplication.focusWidget() is pane)


def test_hiding_a_panel_leaves_focus_that_is_elsewhere(qtbot):
    window, _pane = _window(qtbot)
    PanelToggles(window)
    window.activateWindow()
    editor = window.capture_dock.widget()
    editor.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is editor)

    window._selector_info_dock_action.trigger()

    assert QApplication.focusWidget() is editor


def test_switch_icon_follows_the_side_of_its_dock(qtbot):
    window, _pane = _window(qtbot)
    toggles = PanelToggles(window)

    assert [toggles.buttons[key].glyph for key in ("tools", "capture", "info")] == [
        "panel_left", "panel_bottom", "panel_right"]

    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, window.tools_dock)
    assert toggles.buttons["tools"].glyph == "panel_right"

    window.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, window.capture_dock)
    assert toggles.buttons["capture"].glyph == "panel_top"


def test_switches_survive_their_window_being_closed(qtbot):
    window, _pane = _window(qtbot)
    toggles = PanelToggles(window)
    action = window._selector_info_dock_action
    toggles.deleteLater()
    qtbot.waitUntil(lambda: not isValid(toggles))

    action.trigger()  # no receiver is left behind for a deleted switch

    assert window.info_dock.isHidden()


def test_the_lower_panel_lies_between_the_side_panels(qtbot):
    window, _pane = _window(qtbot)
    saved = window.saveState()  # Qt's default corners: the lower panel owns both.
    dock_corners.apply(window)
    assert window.restoreState(saved)
    dock_corners.apply(window)  # a layout saved before the rule follows it too

    tools, info, capture = window.tools_dock, window.info_dock, window.capture_dock
    qtbot.waitUntil(lambda: tools.geometry().right() < capture.x() and capture.geometry().right() < info.x())

    info.hide()  # its room goes to the lower panel
    qtbot.waitUntil(lambda: capture.geometry().right() == window.width() - 1)


def test_maximized_startup_keeps_the_lower_panel_between_both_sides(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    previous, _ = _window(qtbot, show=False)
    previous.showMaximized()
    qtbot.waitExposed(previous)
    window_state.SelectorLocalStateService().save_window_layout_state(
        window_state.SelectorWindowLayoutState(
            geometry=bytes(previous.saveGeometry()),
            state=bytes(previous.saveState()),  # Qt's default: the bottom dock owns both corners.
            version=window_state._LAYOUT_VERSION,
        )
    )
    previous.close()

    window, _ = _window(qtbot, show=False)
    dock_corners.apply(window)
    window_state.load_window_state(window)
    window.show()
    window_state.finalize_window_state_after_show(window)
    qtbot.waitExposed(window)

    assert window.isMaximized()
    assert window.corner(Qt.Corner.BottomLeftCorner) == Qt.DockWidgetArea.LeftDockWidgetArea
    assert window.corner(Qt.Corner.BottomRightCorner) == Qt.DockWidgetArea.RightDockWidgetArea
    assert window.capture_dock.geometry().left() == window.centralWidget().geometry().left()
    assert window.capture_dock.geometry().right() == window.centralWidget().geometry().right()


def test_status_hint_takes_only_free_room_and_hides_when_too_narrow(qtbot):
    # The hint shares the header row with commands: its preferred width is its
    # minimum (a toolbar never folds commands away for it), its text is elided
    # to the width it gets and hidden below a readable width.
    from screen_selector.selector.ui.shell.header_strip import HINT_MIN_WIDTH

    label = IntentLabel()
    qtbot.addWidget(label)
    label.setMinimumWidth(0)
    label.show()
    qtbot.waitExposed(label)
    full = "Выберите элемент на холсте или создайте его: «Создать» → «Элемент», затем протяните рамку."
    label.resize(HINT_MIN_WIDTH + 60, 20)
    label.set_full_text(full)

    assert label.sizeHint().width() == 0
    assert label.text() != full and label.text()  # elided to the current width
    assert label.toolTip() == full

    label.resize(HINT_MIN_WIDTH - 20, 20)
    qtbot.waitUntil(lambda: label.text() == "")
    assert label.toolTip() == full

    label.resize(label.fontMetrics().horizontalAdvance(full) + 40, 20)
    qtbot.waitUntil(lambda: label.text() == full)


def test_status_hint_keeps_its_minimum_for_a_short_text(qtbot):
    label = IntentLabel()
    qtbot.addWidget(label)
    label.setMinimumWidth(120)

    label.set_full_text("OK")

    assert label.sizeHint().width() == 120


def test_pane_name_is_wide_enough_and_starts_from_its_first_letter(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    title = PaneTitleEdit("View A", host)
    title.setMaximumWidth(140)

    title.setText("Представление A")

    needed = title.fontMetrics().horizontalAdvance("Представление A")
    assert title.cursorPosition() == 0
    assert title.minimumWidth() >= min(140, needed)

    title.setText("Очень длинное название окна сравнения результатов обработки")
    assert title.minimumWidth() == 140
    assert title.cursorPosition() == 0  # the beginning, not the tail


def test_pane_name_keeps_the_cursor_while_the_user_edits(qtbot):
    host = QLabel()
    qtbot.addWidget(host)
    host.resize(300, 60)
    title = PaneTitleEdit("View A", host)
    host.show()
    qtbot.waitExposed(host)
    host.activateWindow()
    title.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(title.hasFocus)
    title.end(False)

    qtbot.keyClicks(title, " copy")

    assert title.text() == "View A copy"
    assert title.cursorPosition() == len(title.text())

    title.setText("Renamed by code")  # an owner update must not move the user's cursor
    assert title.cursorPosition() == len(title.text())
