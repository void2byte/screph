"""Picker completion returns to the exact support composer that started it."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow, QPushButton, QToolButton, QWidget

from feedback.draft import MAX_TEXT
from gui.account_page import AccountPage
from gui.feedback.composition import install_account_feedback


@pytest.fixture
def embedded_chat(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        "gui.account_page.AccountUpdatesWidget",
        lambda _settings, parent, **_: QWidget(parent),
    )
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    owner = QMainWindow()
    owner.resize(740, 590)
    owner.settings_manager = settings
    owner.auth_manager = None
    owner.nav_list = QWidget(owner)
    owner.search_widget = QWidget(owner)
    owner.account_page = AccountPage(
        QWidget(), settings, support_available=True, parent=owner,
    )
    owner.setCentralWidget(owner.account_page)
    qtbot.addWidget(owner)
    workspace = install_account_feedback(owner)
    session = workspace.support_session()
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    owner.show()
    qtbot.waitExposed(owner)
    assert owner.account_page.open_section("support")
    chat = owner.account_page.support_widget
    assert chat is not None

    target = QMainWindow()
    target.resize(250, 180)
    button = QPushButton("Selectable target")
    target.setCentralWidget(button)
    qtbot.addWidget(target)
    workspace.register_surface(target, "test-target")
    workspace.picker.register_component(button, "target.button", "Target button")
    target.show()
    qtbot.waitExposed(target)
    try:
        yield owner, chat, target, button, workspace
    finally:
        workspace.cleanup()
        owner.account_page.cleanup()


def _select_target(chat, button, workspace):
    chat.context_button.click()
    assert workspace.picker.state == "selecting"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(workspace.picker.observations) == 1


def test_embedded_chat_selection_returns_without_floating_chat(embedded_chat):
    owner, chat, _target, button, workspace = embedded_chat
    chat.message_edit.setPlainText("Before after")
    cursor = chat.message_edit.textCursor()
    cursor.setPosition(len("Before "))
    chat.message_edit.setTextCursor(cursor)

    _select_target(chat, button, workspace)
    workspace.picker.finish()

    assert workspace.picker.state == "idle"
    assert len(workspace.draft.observations) == 1
    assert workspace._dialog is None
    assert owner.account_page.support_widget is chat
    assert owner.account_page.tabs.currentWidget() is chat
    assert chat.isVisible()
    assert "Before " in workspace.draft.text
    assert "after" in workspace.draft.text
    assert workspace.draft.text != "Before after"


def test_closed_origin_falls_back_to_one_standalone_composer(embedded_chat):
    owner, chat, _target, button, workspace = embedded_chat
    chat.message_edit.setPlainText("Original message")

    _select_target(chat, button, workspace)
    # The source can disappear after picker snapshotting, before delivery.
    workspace.picker.finished.disconnect(workspace._collected)
    workspace.picker.finished.connect(owner.close)
    workspace.picker.finished.connect(workspace._collected)
    workspace.picker.finish()

    assert len(workspace.draft.observations) == 1
    assert workspace._dialog is not None
    assert workspace._dialog.isVisible()
    assert workspace.draft.text != "Original message"
    dialog = workspace._dialog
    workspace.show_review()
    assert workspace._dialog is dialog


def test_cancel_returns_to_embedded_composer_without_attachment(embedded_chat):
    _owner, chat, _target, _button, workspace = embedded_chat
    chat.message_edit.setPlainText("Keep this draft")
    chat.context_button.click()
    assert workspace.picker.state == "selecting"

    workspace.picker.cancel()

    assert workspace.picker.state == "idle"
    assert workspace._dialog is None
    assert chat.isVisible()
    assert workspace.draft.text == "Keep this draft"
    assert not workspace.draft.observations


def test_region_cancel_returns_to_embedded_composer(embedded_chat):
    _owner, chat, _target, _button, workspace = embedded_chat
    chat.message_edit.setPlainText("Image context")
    chat.context_review.region_requested.emit()
    assert workspace.media_capture.region.active

    workspace.media_capture.region.cancel()

    assert not workspace.media_capture.region.active
    assert workspace._dialog is None
    assert chat.isVisible()
    assert workspace.draft.text == "Image context"


def test_object_that_does_not_fit_the_text_stays_attached_without_extra_window(embedded_chat):
    _owner, chat, _target, button, workspace = embedded_chat
    _select_target(chat, button, workspace)
    workspace.picker.finish()
    nearly_full = "x" * (MAX_TEXT - 5)
    chat.message_edit.setPlainText(nearly_full)
    assert workspace.draft.text == nearly_full
    _select_target(chat, button, workspace)
    workspace.picker.finish()

    assert workspace.draft.text == nearly_full
    assert [item.number for item in workspace.draft.objects] == [1]
    assert workspace._dialog is None
    assert "не вставлены в текст" in chat.status_label.text()


def test_header_from_another_window_reuses_open_chat_and_its_caret(embedded_chat):
    _owner, chat, target, button, workspace = embedded_chat
    from gui.feedback.header_controls import install_feedback_header

    target.menuBar().addMenu("Menu")
    install_feedback_header(target, workspace.quick_feedback)
    chat.message_edit.setPlainText("Before after")
    cursor = chat.message_edit.textCursor()
    cursor.setPosition(len("Before "))
    chat.message_edit.setTextCursor(cursor)
    target.menuWidget().findChild(QToolButton, "feedbackQuickButton").click()
    assert workspace.picker.state == "selecting"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    workspace.picker.finish()
    assert workspace._dialog is None
    assert chat.isVisible()
    assert workspace.draft.text.startswith("Before [")
    assert workspace.draft.text.endswith("after")


def test_external_attachment_returns_to_open_account_chat(embedded_chat):
    _owner, chat, _target, button, workspace = embedded_chat
    _select_target(chat, button, workspace)
    captured = workspace.picker.observations
    workspace.picker.cancel()
    workspace.draft.add_observations(captured)
    assert workspace.present_observations(tuple(item.id for item in captured))
    assert workspace._dialog is None
    assert chat.isVisible()
    assert "screph-context:" in workspace.draft.text
