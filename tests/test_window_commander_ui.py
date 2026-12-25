import threading
from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt, QTimer
from shiboken6 import isValid

from ide_interaction.window_commander.ui.interaction_tab import InteractionTab
from tests.test_window_commander_input import manager
from tests.test_window_commander_settings_fallback import _FakeSettingsManager


def test_countdown_cancel_keeps_whitespace_and_sends_nothing(manager, qtbot):
    widget = InteractionTab(manager.logger, manager)
    qtbot.addWidget(widget)
    widget.text_input.setPlainText("  \n  ")
    qtbot.mouseClick(widget.send_button, Qt.MouseButton.LeftButton)
    assert widget.busy and widget.cancel_button.isEnabled()
    qtbot.mouseClick(widget.cancel_button, Qt.MouseButton.LeftButton)
    assert not widget.busy and not widget.timer.isActive()
    assert widget.text_input.toPlainText() == "  \n  "
    assert manager.native.messages == []


def test_real_worker_keeps_gui_responsive_and_partial_text_on_cancel(manager, qtbot):
    widget = InteractionTab(manager.logger, manager)
    qtbot.addWidget(widget)
    widget.delay_spin.setValue(1)
    widget.clear_after_send.setChecked(True)
    widget.text_input.setPlainText("original text")
    entered, release = threading.Event(), threading.Event()
    thread_ids = []

    def send(message):
        thread_ids.append(threading.get_ident())
        entered.set()
        release.wait(2)

    manager.native.on_send = send
    qtbot.mouseClick(widget.send_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(entered.is_set, timeout=2000)
        heartbeat = []
        QTimer.singleShot(0, lambda: heartbeat.append(True))
        qtbot.waitUntil(lambda: bool(heartbeat), timeout=500)
        qtbot.mouseClick(widget.cancel_button, Qt.MouseButton.LeftButton)
        assert widget.busy
    finally:
        release.set()
    qtbot.waitUntil(lambda: not widget.busy)
    assert thread_ids == [thread_ids[0]] and thread_ids[0] != threading.get_ident()
    assert widget.text_input.toPlainText() == "original text"
    assert widget.send_button.isEnabled()


def test_destroyed_owner_cancels_and_releases_native_selection(manager, qtbot):
    widget = InteractionTab(manager.logger, manager)
    qtbot.addWidget(widget)
    entered, release = threading.Event(), threading.Event()
    manager.native.on_send = lambda message: (entered.set(), release.wait(2))
    controller = widget.controller
    assert controller.start(manager.prepare("text", "ab"))
    try:
        qtbot.waitUntil(entered.is_set)
        widget.deleteLater()
        qtbot.waitUntil(lambda: not isValid(widget))
        assert controller.cancel_event.is_set()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not isValid(controller))
    assert not manager.native.targets
    assert len(manager.native.messages) == 1


def test_window_close_waits_for_release_and_settings_are_applied(
    manager, qtbot, monkeypatch, tmp_path
):
    from ide_interaction.window_commander.ui import main_window

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(main_window, "WindowManager", lambda logger: manager)
    settings = _FakeSettingsManager()
    settings.values["window_commander.message_timeout_ms"] = 300
    window = main_window.MainWindow(manager.logger, settings)
    qtbot.addWidget(window)
    window.show()
    assert manager.settings["message_timeout_ms"] == 300
    entered, release = threading.Event(), threading.Event()
    manager.native.on_send = lambda message: (entered.set(), release.wait(2))
    tab = window.interaction_tab
    tab.delay_spin.setValue(1)
    tab.text_input.setPlainText("ab")
    qtbot.mouseClick(tab.send_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(entered.is_set, timeout=2000)
        assert not window.tab_widget.isTabEnabled(0)
        assert not window.close()
        assert isValid(window)
        assert tab.controller.cancel_event.is_set()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not isValid(window))
    assert not manager.native.targets


@pytest.mark.parametrize("finish", ["accept", "stale", "cancel"])
def test_picker_freezes_drop_target_and_cleans_up_rejected_selection(
    manager, qtbot, monkeypatch, finish
):
    from ide_interaction.window_commander.ui import window_selector_dialog

    manager.clear_window_info()
    cursor = [101]
    finder = SimpleNamespace(
        native=manager.native,
        get_window_under_cursor=lambda: cursor[0],
        get_window_info=lambda hwnd: {
            "hwnd": hwnd,
            "pid": 42,
            "class_name": "Edit",
            "title": "fixture",
        },
    )
    monkeypatch.setattr(window_selector_dialog, "WindowFinder", lambda logger: finder)
    dialog = window_selector_dialog.WindowSelectorDialog(manager.logger)
    qtbot.addWidget(dialog)
    qtbot.mousePress(dialog.target_frame, Qt.MouseButton.LeftButton)
    dialog.track_mouse()
    assert dialog.selected_window_info["hwnd"] == 101
    cursor[0] = 102
    qtbot.mouseRelease(dialog.target_frame, Qt.MouseButton.LeftButton)
    assert dialog.selected_target.hwnd == 102
    if finish == "stale":
        manager.native.targets.clear()
    if finish == "cancel":
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        qtbot.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    if finish == "accept":
        assert dialog.result() == dialog.DialogCode.Accepted
        manager.accept_selection(dialog.selected_window_info, dialog.selected_target)
        dialog.selected_target = None
        assert manager.prepare("text", "x").target.hwnd == 102
    else:
        assert dialog.result() != dialog.DialogCode.Accepted
        assert not manager.native.targets
