"""Inline references keep sentence placement and control the actual payload."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QInputMethodEvent, QKeyEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QListWidget, QMenu, QPlainTextEdit

from feedback.draft import MAX_TEXT, FeedbackDraft
from feedback.store import FeedbackStore
from feedback.text_references import link_text, links, message_html, observation_url, reference_ids
from gui.feedback.review import ContextReview
from gui.feedback.workspace import FeedbackWorkspace
from ui_common.context_picker.contracts import Observation, Rect, TargetRef
from ui_common.support_message_edit import SupportMessageEdit


def observation(identity, *, checked=True):
    properties = {"kind": "tab", "enabled": True}
    if checked is not None:
        properties["checked"] = checked
    return Observation(identity, TargetRef("ui", "selector", identity), "selector", "2026-09-26T12:34:56Z",
                       "Selector " + identity, Rect(15, 25, 640, 480), json.dumps(properties))


def test_links_roundtrip_unicode_escaping_and_safe_rendering():
    label = "Таб [1] \\ 🔎 <script>"
    marker = link_text(label, observation_url("id/with spaces"))
    text = "До " + marker + " после"
    assert links(text)[0].label == label
    assert reference_ids(text) == {"id/with spaces"}
    rendered = message_html(text + " <img src=x> [unsafe](javascript:alert)")
    assert "<script>" not in rendered and "<img" not in rendered
    assert "&lt;script&gt;" in rendered
    assert 'href="javascript:' not in rendered


def test_saved_caret_inserts_multiple_links_inside_sentence_and_serializes(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.setPlainText("Before after")
    cursor = editor.textCursor()
    cursor.setPosition(len("Before "))
    editor.setTextCursor(cursor)
    editor.capture_context_cursor()
    editor.moveCursor(QTextCursor.MoveOperation.End)  # Focus/selection can move elsewhere.
    first, second = observation("one"), observation("two")
    assert editor.insert_context_references((first, second))
    assert editor.toPlainText() == "Before Selector one Selector twoafter"
    wire_text = editor.message_text()
    assert wire_text == ("Before " + link_text(first.label, observation_url(first.id)) + " " +
                         link_text(second.label, observation_url(second.id)) + "after")
    restored = SupportMessageEdit()
    qtbot.addWidget(restored)
    restored.set_message_text(wire_text)
    assert restored.toPlainText() == editor.toPlainText()
    assert restored.message_text() == wire_text
    qtbot.keyClicks(editor, " next ")
    assert "next" not in links(editor.message_text())[-1].label


@pytest.mark.parametrize("method", ("keyboard", "clipboard", "plain", "ime"))
@pytest.mark.parametrize("position", (0, 4, 8))
def test_text_at_link_edges_never_inherits_anchor(qtbot, method, position):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.show()
    original = "[Left](https://example.org/left)[Next](https://example.org/right)"
    editor.set_message_text(original)
    cursor = editor.textCursor()
    cursor.setPosition(position)
    editor.setTextCursor(cursor)
    if method == "keyboard":
        qtbot.keyClicks(editor, "text")
    elif method == "clipboard":
        mime = QMimeData()
        mime.setText("text")
        mime.setHtml('<a href="https://untrusted.invalid">text</a>')
        editor.insertFromMimeData(mime)
    elif method == "plain":
        editor.insertPlainText("text")
    else:
        event = QInputMethodEvent()
        event.setCommitString("text")
        QApplication.sendEvent(editor, event)
    result = editor.message_text()
    expected = {0: "text" + original,
                4: "[Left](https://example.org/left)text[Next](https://example.org/right)",
                8: original + "text"}[position]
    assert result == expected
    cursor.setPosition(position)
    cursor.setPosition(position + 4, QTextCursor.MoveMode.KeepAnchor)
    assert not cursor.charFormat().isAnchor()
    assert not cursor.charFormat().fontUnderline()
    assert cursor.charFormat().foreground() == QTextCharFormat().foreground()
    editor.undo()
    assert editor.message_text() == original


def test_typing_inside_link_can_edit_its_label(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.set_message_text("[Label](https://example.org)")
    cursor = editor.textCursor()
    cursor.setPosition(2)
    editor.setTextCursor(cursor)
    qtbot.keyClicks(editor, "X")
    assert editor.message_text() == "[LaXbel](https://example.org)"


def test_replacing_selected_link_is_plain_and_undo_restores_link(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    original = "[Label](https://example.org)"
    editor.set_message_text(original)
    editor.selectAll()
    qtbot.keyClicks(editor, "X")
    assert editor.message_text() == "X"
    assert not editor.textCursor().charFormat().isAnchor()
    editor.undo()
    assert editor.message_text() == original


def test_altgr_text_at_link_start_remains_plain(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    original = "[Label](https://example.org)"
    editor.set_message_text(original)
    editor.moveCursor(QTextCursor.MoveOperation.Start)
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Q,
                      Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier, "@")
    QApplication.sendEvent(editor, event)
    assert editor.message_text() == "@" + original


def test_delete_reference_excludes_data_and_undo_restores_same_capture(qtbot):
    item = observation("one")
    draft = FeedbackDraft(observations=(item,), inline_references=True)
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.textChanged.connect(lambda: draft.set_text(editor.message_text()))
    editor.insert_context_references((item,))
    assert len(draft.delivery_context.observations) == 1
    editor.selectAll()
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    assert not draft.delivery_context.observations
    assert draft.observations == (item,)
    editor.undo()
    assert draft.delivery_context.observations[0].id == item.id
    assert draft.observations[0].captured_at == "2026-09-26T12:34:56Z"


@pytest.fixture
def inline_review(qtbot, tmp_path):
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    workspace = FeedbackWorkspace(settings, store=FeedbackStore(tmp_path / "draft.json"))
    one, two = observation("one"), observation("two", checked=None)
    workspace.draft.add_observations((one, two))
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.textChanged.connect(lambda: workspace.draft.set_text(editor.message_text()))
    editor.insert_context_references((one, two))
    workspace.draft.set_inline_references(True)
    review = ContextReview(workspace, editor)
    try:
        yield workspace, editor, review
    finally:
        workspace.cleanup()


def test_context_menu_edits_only_clicked_link_and_exposes_capture_values(inline_review):
    workspace, editor, review = inline_review
    menu = review.menu_for("two")
    actions = {action.objectName(): action for action in menu.actions()}
    assert "640 × 480" in actions["feedbackField_size"].text()
    assert "feedbackField_checked" not in actions
    actions["feedbackField_position"].trigger()
    actions["feedbackField_size"].trigger()
    assert workspace.draft.selected_fields("one") == ("size",)
    assert workspace.draft.selected_fields("two") == ("position",)
    exact = review.details_for("two")["observation"]
    assert "size" not in exact and exact["position"] == {"x": 15, "y": 25}
    assert not editor.findChildren(QListWidget)
    assert not editor.findChildren(QPlainTextEdit)
    menu.deleteLater()


def test_keyboard_context_menu_targets_reference_at_caret(inline_review, qtbot):
    workspace, editor, review = inline_review
    editor.show()
    cursor = editor.textCursor()
    cursor.setPosition(2)
    editor.setTextCursor(cursor)
    received = []
    editor.reference_menu_requested.connect(lambda url, point: received.append(url))
    event = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(), editor.mapToGlobal(QPoint()))
    QApplication.sendEvent(editor.viewport(), event)
    assert received == [observation_url("one")]
    assert review._menu is not None
    review._menu.close()


@pytest.mark.parametrize("enabled", (True, False))
def test_mouse_context_menu_targets_reference_at_link(inline_review, qtbot, enabled):
    workspace, editor, review = inline_review
    editor.show()
    qtbot.waitExposed(editor)
    cursor = editor.textCursor()
    cursor.setPosition(2)
    editor.setTextCursor(cursor)
    point = editor.cursorRect(cursor).center()
    assert editor._href_at(editor.cursorForPosition(point)) == observation_url("one")
    editor.setEnabled(enabled)
    event = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, point, editor.viewport().mapToGlobal(point)
    )
    QApplication.sendEvent(editor.viewport(), event)
    assert (review._menu is not None) is enabled
    if review._menu is not None:
        assert review._menu.isVisible()
        review._menu.close()


def test_normal_link_insertion_replaces_selected_words_at_caret(qtbot, monkeypatch):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.setPlainText("Read docs now")
    cursor = editor.textCursor()
    cursor.setPosition(5)
    cursor.setPosition(9, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    monkeypatch.setattr("ui_common.support_message_edit.QInputDialog.getText", lambda *_: ("https://example.org/docs", True))
    editor.insert_link()
    assert editor.message_text() == "Read [docs](https://example.org/docs) now"
    assert editor.toPlainText() == "Read docs now"


def test_shared_text_update_transforms_saved_caret_in_utf16(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.setPlainText("🔎 Before after")
    cursor = editor.textCursor()
    cursor.setPosition(len("🔎 Before ".encode("utf-16-le")) // 2)
    editor.setTextCursor(cursor)
    editor.capture_context_cursor()
    editor.set_message_text("New 🔎 Before after")
    assert editor.insert_context_references((observation("one"),))
    assert editor.toPlainText() == "New 🔎 Before Selector oneafter"


def test_replaced_caret_location_refuses_silent_insertion(qtbot):
    editor = SupportMessageEdit()
    qtbot.addWidget(editor)
    editor.setPlainText("Before old paragraph after")
    cursor = editor.textCursor()
    cursor.setPosition(12)
    editor.setTextCursor(cursor)
    editor.capture_context_cursor()
    editor.set_message_text("Before completely different words after")
    with qtbot.waitSignal(editor.insertion_position_lost):
        assert not editor.insert_context_references((observation("one"),))
    assert not reference_ids(editor.message_text())


def test_full_old_offline_draft_never_delivers_hidden_data_and_can_restore_link(qtbot, tmp_path):
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "offline.json"))
    workspace.draft.set_text("x" * MAX_TEXT)
    item = observation("one")
    workspace.draft.add_observations((item,))
    try:
        workspace.show_review()
        dialog = workspace._dialog
        assert workspace.draft.inline_references
        assert not workspace.draft.delivery_context.observations
        assert workspace.draft.observations == (item,)
        assert str(MAX_TEXT) in dialog.status_label.text()
        menu = QMenu(dialog.editor)
        dialog.review.extend_menu(menu)
        submenu = menu.actions()[0].menu()
        assert submenu.objectName() == "feedbackUnlinkedReferences"
        dialog.editor.setPlainText("Inspect ")
        dialog.editor.moveCursor(QTextCursor.MoveOperation.End)
        submenu.actions()[0].trigger()
        assert workspace.draft.delivery_context.observations[0].id == item.id
        assert dialog.editor.toPlainText() == "Inspect 1: Selector one"
    finally:
        workspace.cleanup()


def test_full_old_online_draft_and_unknown_links_cannot_send_invisible_context(qtbot, tmp_path, monkeypatch):
    from auth.chat.session import SupportChatSession
    from auth.chat.widget import DeveloperSupportChatWidget
    from feedback.delivery_store import DeliveryStore
    from gui.feedback.composition import bind_chat_context

    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    workspace = FeedbackWorkspace(settings, store=FeedbackStore(tmp_path / "online.json"))
    session = SupportChatSession(auth_manager=None, settings_manager=settings, draft=workspace.draft,
                                 delivery_store=DeliveryStore(tmp_path / "pending.json"))
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    workspace.draft.set_text("x" * MAX_TEXT)
    workspace.draft.add_observations((observation("one"),))
    view = DeveloperSupportChatWidget(auth_manager=None, settings_manager=settings, session=session)
    qtbot.addWidget(view)
    try:
        bind_chat_context(view, workspace)
        assert workspace.draft.inline_references
        assert not session.has_context
        assert not workspace.draft.delivery_context.observations
        assert "Ссылка не вставлена" in view.status_label.text()
        view.message_edit.setPlainText(link_text("Unknown", observation_url("missing")))
        assert session.has_context
        assert "отсутствует" in session.context_status
        assert not view.send_button.isEnabled()
    finally:
        view.cleanup()
        session.cleanup()
        workspace.cleanup()
