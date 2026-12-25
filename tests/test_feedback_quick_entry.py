"""Header entry points keep selection, the shared draft and return focus together."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDockWidget, QMainWindow, QPushButton, QToolButton, QWidget

from feedback.store import FeedbackStore
from gui.feedback.application_controls import FeedbackApplicationControls
from gui.feedback.header_controls import install_feedback_header
from gui.feedback.workspace import FeedbackWorkspace


@pytest.fixture
def quick_entry(qtbot, tmp_path):
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "draft.json"))
    window = QMainWindow()
    window.resize(640, 440)
    window.menuBar().addMenu("Menu")
    target = QPushButton("Target")
    window.setCentralWidget(target)
    qtbot.addWidget(window)
    workspace.register_surface(window, "quick-target")
    workspace.picker.register_component(target, "target", "Target")
    install_feedback_header(window, workspace.quick_feedback)
    window.show()
    qtbot.waitExposed(window)
    button = window.menuWidget().findChild(QToolButton, "feedbackQuickButton")
    try:
        yield workspace, window, target, button
    finally:
        workspace.cleanup()


def test_header_starts_picker_then_opens_one_composer(quick_entry, qtbot):
    workspace, window, target, button = quick_entry
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert workspace.picker.state == "selecting"
    assert workspace._dialog is None
    QTest.mouseClick(target, Qt.MouseButton.LeftButton)
    assert len(workspace.picker.observations) == 1
    workspace.picker.finish()
    dialog = workspace._dialog
    assert dialog is not None and dialog.isVisible()
    assert len(workspace.draft.observations) == 1
    assert "screph-context:" in workspace.draft.text
    dialog.close_button.click()
    assert not dialog.isVisible()
    assert window.isVisible()


def test_quick_cancel_opens_composer_without_changing_draft(quick_entry):
    workspace, _window, _target, button = quick_entry
    workspace.draft.set_text("A suggestion")
    button.click()
    assert workspace.picker.state == "selecting"
    workspace.picker.cancel()
    assert workspace._dialog.isVisible()
    assert workspace.draft.text == "A suggestion"
    assert not workspace.draft.observations


def test_explicit_agent_recipient_beats_another_visible_support_composer(quick_entry, qtbot):
    workspace, window, _target, _button = quick_entry
    support = QWidget()
    qtbot.addWidget(support)
    support.show()
    workspace.quick.register_composer(support, lambda ids: True)
    workspace.show_review(window)
    dialog = workspace._dialog
    assert not dialog.is_support_destination
    origin, _ = workspace.quick._destination()
    assert origin is dialog


def test_second_header_click_does_not_replace_active_selection(quick_entry):
    workspace, window, _target, button = quick_entry
    button.click()
    origin = workspace._selection_origin
    assert not workspace.quick_feedback(window)
    assert workspace._selection_origin is origin
    assert workspace.picker.state == "selecting"


def test_header_does_not_construct_support_until_selection_finishes(quick_entry, monkeypatch):
    workspace, _window, target, button = quick_entry
    workspace.configure_support(None, available=True)
    from auth.chat.controller import SupportChatController

    monkeypatch.setattr(SupportChatController, "start_polling", lambda self: None)
    button.click()
    assert workspace.picker.state == "selecting"
    assert workspace._dialog is None
    assert workspace._session is None
    QTest.mouseClick(target, Qt.MouseButton.LeftButton)
    workspace.picker.finish()
    assert workspace._dialog.chat is None
    assert workspace._session is None
    workspace._dialog.set_recipient("support")
    assert workspace._dialog.chat is not None
    assert workspace._dialog.isVisible()
    assert "screph-context:" in workspace.draft.text


def test_refused_selection_does_not_open_chat(quick_entry):
    workspace, window, _target, button = quick_entry
    workspace.register_surface(window, "quick-target", can_start=lambda: False)
    button.click()
    assert workspace.picker.state == "idle"
    assert workspace._dialog is None
    assert workspace._session is None


def test_floating_dock_gets_picker_overlay_and_panel(quick_entry, qtbot):
    workspace, window, _target, _button = quick_entry
    dock = QDockWidget("Floating", window)
    dock.setWidget(QPushButton("Dock object"))
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.setFloating(True)
    dock.resize(540, 410)
    dock.show()
    qtbot.waitExposed(dock)
    window._feedback_header_binding.refresh()
    button = dock.titleBarWidget().findChild(QToolButton, "feedbackQuickButton")
    button.click()
    assert workspace.picker.state == "selecting"
    assert workspace.picker._panel.parentWidget() is dock
    assert dock in [overlay.parentWidget() for overlay in workspace.picker._overlays]
    QTest.mouseClick(dock.widget(), Qt.MouseButton.LeftButton)
    assert len(workspace.picker.observations) == 1
    workspace.picker.finish()
    assert "screph-context:" in workspace.draft.text


def test_secondary_windows_discovered_without_new_workspace(quick_entry, qtbot):
    workspace, _window, _target, _button = quick_entry
    registry = FeedbackApplicationControls(workspace)
    workspace.application_controls = registry
    secondary = QMainWindow()
    secondary.setCentralWidget(QWidget())
    secondary.menuBar().addMenu("Tools")
    qtbot.addWidget(secondary)
    secondary.show()
    qtbot.waitUntil(lambda: getattr(secondary, "_feedback_header_binding", None) is not None)
    button = secondary.menuWidget().findChild(QToolButton, "feedbackQuickButton")
    button.click()
    assert workspace.picker.state == "selecting"
    assert workspace.picker._primary_surface() is secondary
    assert workspace._session is None  # Optional auth remains lazy/offline.


def test_codegen_window_keeps_its_process_bridge(quick_entry, qtbot):
    workspace, _window, _target, _button = quick_entry
    registry = FeedbackApplicationControls(workspace)
    workspace.application_controls = registry
    code = QMainWindow()
    qtbot.addWidget(code)
    code._code_feedback_binding = SimpleNamespace()
    code.menuBar().addMenu("Code")
    registry.install(code)
    assert not getattr(code, "_feedback_header_binding", None)
    with pytest.raises(ValueError):
        workspace.picker.surface_id(code)
