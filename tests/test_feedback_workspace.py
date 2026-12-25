"""Composition checks for the actual local feedback route, without network."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow, QPushButton, QWidget

from feedback.draft import MAX_TEXT
from feedback.store import FeedbackStore
from feedback.text_references import reference_ids
from gui.feedback.composition import install_feedback
from gui.feedback.workspace import FeedbackWorkspace


@pytest.fixture
def feedback_window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    window = QMainWindow()
    window.resize(720, 480)
    button = QPushButton("Private button caption")
    window.setCentralWidget(button)
    qtbot.addWidget(window)
    workspace = install_feedback(window, settings, surface_id="test")
    workspace.picker.register_component(button, "test.command", "Command")
    window.show()
    qtbot.waitExposed(window)
    try:
        yield window, button, workspace
    finally:
        workspace.cleanup()


def test_real_action_collects_previews_exports_and_restores(feedback_window, qtbot, monkeypatch, tmp_path):
    window, button, workspace = feedback_window
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    binding = window._feedback_binding
    assert binding.attach_action.shortcut().toString() == "Ctrl+Alt+F"
    binding.attach_action.trigger()
    assert workspace.picker.state == "selecting"
    assert workspace._session is None
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    QTest.keyClick(button, Qt.Key.Key_Return)
    assert clicks == []
    assert workspace.picker.state == "idle"
    assert len(workspace.draft.observations) == 1
    dialog = workspace._dialog
    assert dialog.isVisible() and not dialog.isModal()
    observation = workspace.draft.observations[0]
    assert reference_ids(workspace.draft.text) == {observation.id}
    expected = workspace.draft.delivery_context.to_dict()
    raw_context = workspace.draft.context.to_dict()
    assert dialog.review.details_for(observation.id)["observation"] == expected["observations"][0]
    output = tmp_path / "export.json"
    monkeypatch.setattr("gui.feedback.review.QFileDialog.getSaveFileName", lambda *_: (str(output), ""))
    menu = dialog.review.menu_for(observation.id)
    menu.findChild(QAction, "feedbackExportContext").trigger()
    assert json.loads(output.read_text(encoding="utf-8")) == expected
    assert "Private button caption" not in output.read_text(encoding="utf-8")
    dialog.editor.setPlainText("Please inspect this command")
    dialog.close()
    assert workspace.draft.text == "Please inspect this command"
    workspace.cleanup()  # Flushes pending debounce before QApplication exits.
    restored = workspace.store.load()
    assert restored.context.to_dict() == raw_context
    assert restored.text == "Please inspect this command"


def test_picker_entry_is_local_even_when_support_is_available(feedback_window, monkeypatch):
    window, _button, workspace = feedback_window
    workspace.configure_support(object(), available=True)
    monkeypatch.setattr(workspace, "support_session", lambda: pytest.fail("Picker constructed network chat"))
    assert workspace.begin(window)
    workspace.picker.cancel()
    assert workspace._dialog is None and workspace._session is None


def test_the_first_object_fixes_the_facts_about_the_computer(feedback_window, monkeypatch):
    from dataclasses import replace
    import gui.feedback.workspace as module

    window, button, workspace = feedback_window
    facts = module.collect_runtime_identity()
    monkeypatch.setattr(module, "collect_runtime_identity", lambda: replace(facts, theme="dark"))
    assert workspace.begin(window)
    workspace.picker.cancel()
    assert workspace.draft.context.runtime.theme == "dark"
    assert workspace.begin(window)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    QTest.keyClick(button, Qt.Key.Key_Return)
    assert workspace.draft.observations
    monkeypatch.setattr(module, "collect_runtime_identity", lambda: replace(facts, theme="light"))
    assert workspace.begin(window)
    workspace.picker.cancel()
    assert workspace.draft.context.runtime.theme == "dark"


def test_failed_reentry_keeps_review_and_existing_draft(feedback_window):
    window, _button, workspace = feedback_window
    workspace.show_review(window)
    workspace.draft.set_text("Keep existing draft")
    workspace.register_surface(window, "test", can_start=lambda: False)
    assert not workspace.begin(window)
    assert workspace._dialog.isVisible()
    assert workspace.draft.text == "Keep existing draft"


def test_real_region_button_uses_last_window_not_clicked_boolean(feedback_window, qtbot):
    window, _button, workspace = feedback_window
    workspace.show_review(window)
    dialog = workspace._dialog
    qtbot.waitUntil(lambda: dialog.local.region_button.isVisible())
    QTest.mouseClick(dialog.local.region_button, Qt.MouseButton.LeftButton)
    assert workspace.media_capture.region.active
    assert workspace._last_window() is window
    assert not dialog.isVisible()
    workspace.media_capture.cancel()


def test_rejected_paste_reports_limit_without_silent_truncation(feedback_window):
    window, _button, workspace = feedback_window
    workspace.draft.set_text("Original")
    workspace.show_review(window)
    workspace._dialog.editor.setPlainText("x" * (MAX_TEXT + 1))
    assert workspace.draft.text == workspace._dialog.editor.toPlainText() == "Original"
    assert str(MAX_TEXT) in workspace._dialog.status_label.text()


def test_corrupt_store_is_not_overwritten(qtbot, tmp_path):
    path = tmp_path / "draft.json"
    content = b'{"schema":"unknown"}'
    path.write_bytes(content)
    workspace = FeedbackWorkspace(None, store=FeedbackStore(path))
    workspace.draft.set_text("Recovered work")
    workspace.save()
    workspace.cleanup()
    assert path.read_bytes() == content
    assert workspace.draft.text == "Recovered work"


def test_settings_and_selector_bindings_share_draft_and_picker(feedback_window, qtbot):
    window, _button, workspace = feedback_window
    other = QMainWindow()
    qtbot.addWidget(other)
    same = install_feedback(other, None, surface_id="selector")
    assert same is workspace
    assert same.picker is workspace.picker
    assert install_feedback(window, workspace.settings_manager, surface_id="ignored") is workspace
    assert sum(action.isVisible() for action in window.menuBar().actions()) == 1


def test_account_and_feedback_window_use_the_same_real_support_owner(feedback_window, monkeypatch):
    from gui.account_page import AccountPage
    from gui.feedback.composition import install_account_feedback

    window, _button, workspace = feedback_window
    window.settings_manager = workspace.settings_manager
    window.auth_manager = None
    window.nav_list = QWidget(window)
    window.search_widget = QWidget(window)
    monkeypatch.setattr("gui.account_page.AccountUpdatesWidget", lambda _settings, parent, **_: QWidget(parent))
    window.account_page = AccountPage(QWidget(), workspace.settings_manager, support_available=True, parent=window)
    assert install_account_feedback(window) is workspace
    assert workspace._session is None
    session = workspace.support_session()
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    try:
        window.account_page.open_section("support")
        account_chat = window.account_page.support_widget
        workspace.show_review(window)
        workspace._dialog.set_recipient("support")
        floating_chat = workspace._dialog.chat
        assert account_chat.session is floating_chat.session is session
        assert account_chat.controller is floating_chat.controller
        account_chat.message_edit.setPlainText("Shared support draft")
        assert workspace.draft.text == floating_chat.message_edit.toPlainText() == "Shared support draft"
        assert session.controller._process is None
        workspace._dialog.close()
        assert not session._closed
        assert account_chat.message_edit.toPlainText() == "Shared support draft"
    finally:
        window.account_page.cleanup()


def test_window_binding_ignores_foreign_and_deleted_event_wrappers(feedback_window, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QStandardItem
    from shiboken6 import delete

    window, _button, _workspace = feedback_window
    binding = window._feedback_binding
    translated = []
    monkeypatch.setattr(binding, "retranslate_ui", lambda: translated.append(True))

    class ForeignItem(QStandardItem):
        def type(self):
            raise AssertionError("Foreign native wrapper must never be dereferenced")

    assert binding.eventFilter(window, ForeignItem()) is False
    expired = QEvent(QEvent.Type.LanguageChange)
    delete(expired)
    assert binding.eventFilter(window, expired) is False
    assert translated == []
    assert binding.eventFilter(window, QEvent(QEvent.Type.LanguageChange)) is False
    assert translated == [True]
