"""Real Qt input checks for read-only context selection."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAction, QInputMethodEvent, QMouseEvent, QShortcut, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMainWindow, QMenu, QPushButton, QTabWidget, QVBoxLayout, QWidget

from ui_common.context_picker.picker import ContextPicker


def _surface(qtbot):
    window = QWidget()
    window.resize(520, 260)
    layout = QVBoxLayout(window)
    button = QPushButton("Private button text", window)
    disabled = QPushButton("Private disabled text", window)
    disabled.setEnabled(False)
    layout.addWidget(button)
    layout.addWidget(disabled)
    layout.addStretch()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    picker.register_component(button, "save-button", "Save control")
    return window, button, disabled, picker


def test_button_selection_blocks_actions_and_freezes_snapshot(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    clicks = []
    button.clicked.connect(lambda: clicks.append("button"))
    assert picker.start()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == []
    assert len(picker.observations) == 1
    observation = picker.observations[0]
    assert observation.target.key == "save-button"
    assert observation.label == "Save control"
    assert "Private button text" not in observation.properties_json
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert picker.observations == ()
    QTest.mouseClick(disabled, Qt.MouseButton.LeftButton)
    assert clicks == []
    assert len(picker.observations) == 1
    assert '"enabled":false' in picker.observations[0].properties_json
    captured = picker.observations[0]
    disabled.deleteLater()
    qtbot.waitUntil(lambda: disabled not in window.findChildren(QPushButton))
    assert picker.observations == (captured,)
    with qtbot.waitSignal(picker.finished) as emitted:
        QTest.keyClick(button, Qt.Key.Key_Return)
    assert emitted.args[0] == (captured,)
    assert picker.state == "idle"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == ["button"]


def test_cancel_and_pause_restore_normal_input(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    assert picker.start()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert picker.observations
    picker.suspend()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [1]
    assert picker.resume()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [1]
    assert picker.observations == ()
    with qtbot.waitSignal(picker.cancelled):
        QTest.keyClick(button, Qt.Key.Key_Escape)
    assert picker.state == "idle"
    assert picker.observations == ()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [1, 1]


def test_tab_candidate_does_not_navigate(qtbot):
    window = QWidget()
    window.resize(520, 260)
    tabs = QTabWidget(window)
    tabs.setGeometry(12, 12, 480, 220)
    tabs.addTab(QWidget(), "Secret first")
    tabs.addTab(QWidget(), "Secret second")
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    picker.register_tab(tabs, 1, "settings-tab", "Settings tab")
    assert picker.start()
    bar = tabs.tabBar()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
    assert tabs.currentIndex() == 0
    assert picker.observations[0].target.key == "settings-tab"
    picker.cancel()


def test_menu_action_is_selected_without_trigger(qtbot):
    window = QWidget()
    window.resize(520, 260)
    menu = QMenu(window)
    action = QAction("Private menu command", menu)
    menu.addAction(action)
    hits = []
    action.triggered.connect(lambda: hits.append(1))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    picker.register_action(action, "delete-action", "Delete action")
    menu.popup(window.mapToGlobal(QPoint(40, 60)))
    qtbot.waitExposed(menu)
    # Popup mouse grab is already active; start before opening menus in normal use.
    menu.hide()
    assert picker.start()
    menu.popup(window.mapToGlobal(QPoint(40, 60)))
    qtbot.waitExposed(menu)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    assert hits == []
    assert picker.observations[0].target.key == "delete-action"
    picker.cancel()
    menu.hide()


def test_entry_guard_refuses_active_owner_gesture(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    picker.register_surface(window, "main", can_start=lambda: False)
    assert not picker.start()
    assert picker.state == "idle"


def test_resume_rechecks_owner_gesture_and_capacity(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    ready = [True]
    picker.register_surface(window, "main", can_start=lambda: ready[0])
    assert picker.start(max_observations=1)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(picker.observations) == 1
    QTest.mouseClick(disabled, Qt.MouseButton.LeftButton)
    assert len(picker.observations) == 1
    picker.suspend()
    ready[0] = False
    assert not picker.resume()
    assert picker.state == "suspended"
    ready[0] = True
    assert picker.resume()
    picker.cancel()


def test_keyboard_parent_candidate_and_close_cleanup(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    picker.register_component(window, "main-window", "Main window")
    assert picker.start()
    point = button.rect().center()
    QApplication.sendEvent(button, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(point), QPointF(button.mapToGlobal(point)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    ))
    qtbot.waitUntil(lambda: picker._current_candidate() is not None)
    QTest.keyClick(button, Qt.Key.Key_Tab)
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert picker.observations[0].target.key == "main-window"
    with qtbot.waitSignal(picker.cancelled):
        window.close()
    assert picker.state == "idle"


def test_input_method_commit_suspends_and_reaches_owner(qtbot):
    window = QWidget()
    field = QLineEdit(window)
    field.setGeometry(20, 20, 200, 30)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    assert picker.start()
    commit = QInputMethodEvent("", [])
    commit.setCommitString("typed")
    QApplication.sendEvent(field, commit)
    assert picker.state == "suspended"
    assert field.text() == "typed"
    picker.cancel()


def test_second_registered_window_is_selectable(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    second = QWidget()
    second.resize(320, 180)
    other_button = QPushButton("Private second window", second)
    other_button.move(24, 24)
    qtbot.addWidget(second)
    second.show()
    qtbot.waitExposed(second)
    picker.register_surface(second, "secondary")
    picker.register_component(other_button, "other-button", "Other control")
    hits = []
    other_button.clicked.connect(lambda: hits.append(1))
    assert picker.start()
    QTest.mouseClick(other_button, Qt.MouseButton.LeftButton)
    assert hits == []
    assert picker.observations[0].surface_id == "secondary"
    with qtbot.waitSignal(picker.finished) as emitted:
        QTest.keyClick(other_button, Qt.Key.Key_Return)
    assert emitted.args[0][0].target.key == "other-button"


def test_controls_fit_narrow_surface(qtbot):
    window = QWidget()
    window.resize(300, 240)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    assert picker.start()
    panel = picker._panel
    assert panel is not None
    assert panel.geometry().right() <= window.width()
    assert panel.cancel_button.geometry().right() <= panel.width()
    picker.cancel()


def test_shortcut_is_blocked_only_during_selection(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    shortcut = QShortcut(QKeySequence("Ctrl+K"), window)
    hits = []
    shortcut.activated.connect(lambda: hits.append(1))
    assert picker.start()
    QTest.keyClick(button, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert hits == []
    picker.cancel()
    window.activateWindow()
    button.setFocus()
    QApplication.processEvents()
    QTest.keyClick(button, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert hits == [1]


def test_decorative_button_child_selects_button_without_trigger(qtbot):
    window, button, disabled, picker = _surface(qtbot)
    label = QLabel("Private decoration", button)
    label.setGeometry(12, 2, 100, 18)
    label.show()
    hits = []
    button.clicked.connect(lambda: hits.append(1))
    assert picker.start()
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)
    assert hits == []
    assert picker.observations[0].target.key == "save-button"
    picker.cancel()


def test_primary_surface_hosts_controls_and_hide_cancels(qtbot):
    first, button, disabled, picker = _surface(qtbot)
    second = QWidget()
    second.resize(520, 260)
    qtbot.addWidget(second)
    second.show()
    qtbot.waitExposed(second)
    picker.register_surface(second, "second")
    assert picker.start(primary_surface=second)
    assert picker._panel.parentWidget() is second
    with qtbot.waitSignal(picker.cancelled):
        second.hide()
    assert picker.state == "idle"
    hits = []
    button.clicked.connect(lambda: hits.append(1))
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert hits == [1]


def test_primary_surface_destroyed_cancels_with_other_surface_alive(qtbot):
    first = QWidget()
    first.resize(520, 260)
    second = QWidget()
    second.resize(520, 260)
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    first.show()
    second.show()
    qtbot.waitExposed(first)
    qtbot.waitExposed(second)
    picker = ContextPicker(second)
    picker.register_surface(first, "first")
    picker.register_surface(second, "second")
    assert picker.start(primary_surface=first)
    with qtbot.waitSignal(picker.cancelled):
        first.deleteLater()
    assert picker.state == "idle"


def test_menu_command_starts_selection_after_popup_grab_releases(qtbot):
    window = QMainWindow()
    window.resize(520, 260)
    menu = window.menuBar().addMenu("Feedback")
    action = menu.addAction("Attach context")
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    starts = []
    action.triggered.connect(lambda: starts.append(picker.start(primary_surface=window)))
    QTest.mouseClick(window.menuBar(), Qt.MouseButton.LeftButton,
                     pos=window.menuBar().actionGeometry(menu.menuAction()).center())
    qtbot.waitUntil(menu.isVisible)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    assert starts == [True]
    assert picker.state == "selecting"
    picker.cancel()


def test_ordinary_control_is_named_by_its_place_and_not_by_its_caption(qtbot):
    window = QWidget()
    window.setObjectName("main_window")
    window.resize(520, 260)
    layout = QVBoxLayout(window)
    panel = QWidget(window)
    panel.setObjectName("timelineHeader")
    layout.addWidget(panel)
    row = QVBoxLayout(panel)
    names = {"compact": "compactViewButton", "first": "", "second": "",
             "unsafe": "C:/Users/Private name", "same_a": "sameName", "same_b": "sameName"}
    buttons = {}
    for key, name in names.items():
        buttons[key] = QPushButton("Private caption", panel)
        buttons[key].setObjectName(name)
        row.addWidget(buttons[key])
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")

    def keys():
        assert picker.start()
        for button in buttons.values():
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        found = [item.target.key for item in picker.observations]
        assert all("Private" not in item.label + item.properties_json for item in picker.observations)
        picker.cancel()
        return found

    root = "object:main_window/timelineHeader/"
    expected = [root + name for name in (
        "compactViewButton", "QPushButton[1]", "QPushButton[2]", "QPushButton[3]",
        "sameName", "sameName#2")]
    assert keys() == expected
    # The names do not depend on the picker session, unlike random numbers.
    assert keys() == expected
