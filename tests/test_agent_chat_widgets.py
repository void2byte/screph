import re
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QPalette, QTextCursor
from PySide6.QtTest import QTest

from ui_common.agent_chat.composer import ChatComposer, ChatSubmitButton
from ui_common.agent_chat.transcript_view import ChatTranscriptView, TranscriptMessage


def test_one_primary_action_swaps_send_stop_without_geometry_change(qtbot):
    composer = ChatComposer()
    button = ChatSubmitButton()
    qtbot.addWidget(composer)
    qtbot.addWidget(button)
    button.bind_composer(composer)
    sent, stopped = [], []
    button.send_requested.connect(lambda: sent.append(True))
    button.stop_requested.connect(lambda: stopped.append(True))
    assert not button.isEnabled()
    composer.setPlainText("Task")
    idle_size = button.sizeHint()
    button.click()
    assert sent == [True]
    button.set_busy(True)
    QTest.keyClick(composer, Qt.Key.Key_Return)
    assert stopped == []
    composer.clear()
    assert button.isEnabled() and button.sizeHint() == idle_size
    button.click()
    assert stopped == [True]
    button.set_available(False)
    button.click()
    assert stopped == [True]
    button.set_busy(False)
    button.set_available(True)
    assert not button.isEnabled()


def test_enter_sends_shift_enter_adds_line_and_busy_enter_does_not_send(qtbot):
    composer = ChatComposer()
    qtbot.addWidget(composer)
    sent = []
    composer.submitted.connect(lambda: sent.append(composer.toPlainText()))
    composer.setPlainText("Task")
    composer.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClick(composer, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert composer.toPlainText() == "Task\n"
    QTest.keyClick(composer, Qt.Key.Key_Return)
    assert sent == ["Task\n"]
    composer.set_submit_enabled(False)
    QTest.keyClick(composer, Qt.Key.Key_Return)
    assert sent == ["Task\n"]


def test_markdown_links_images_and_copy_are_safe(qtbot, qapp):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    content = "**Answer** [web](https://example.org) [bad](file:///secret) ![img](https://example.org/pixel.png)"
    view.append_message(TranscriptMessage("a", "assistant", "Агент", content))
    html = view.toHtml()
    assert "**Answer**" not in view.toPlainText()
    assert 'href="https://example.org"' in html
    assert 'href="file:' not in html
    assert re.findall(r'<img[^>]+src="([^"]+)"', html) == ["screph-chat-icon:copy"]
    links = []
    view.content_link_activated.connect(lambda url: links.append(url.toString()))
    view.anchorClicked.emit(QUrl("file:///secret"))
    view.anchorClicked.emit(QUrl("https://example.org"))
    assert links == ["https://example.org"]
    view.anchorClicked.emit(QUrl("screph-chat:copy/a"))
    assert qapp.clipboard().text() == content


def test_history_scroll_selection_and_jump_survive_streaming(qtbot, qapp):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.resize(360, 220)
    view.set_messages([TranscriptMessage(str(i), "assistant", "Агент", f"History {i}\n\nText") for i in range(20)])
    view.show()
    qapp.processEvents()
    bar = view.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    cursor = view.document().find("History 1")
    view.setTextCursor(cursor)
    before_scroll = bar.value()
    before_selection = cursor.selectedText()
    view.set_streaming_text("New answer")
    qtbot.waitUntil(lambda: "New answer" in view.toPlainText())
    assert bar.value() == before_scroll
    assert view.textCursor().selectedText() == before_selection
    assert view.jump_to_latest.isVisible()
    cursor.clearSelection()
    view.setTextCursor(cursor)
    view.jump_to_latest.click()
    view.set_streaming_text("New answer\n\nMore text")
    qtbot.waitUntil(lambda: "More text" in view.toPlainText())
    assert bar.value() == bar.maximum()
    assert not view.jump_to_latest.isVisible()


def test_transcript_adapts_user_surface_to_palette(qtbot):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.append_message(TranscriptMessage("u", "user", "Вы", "<b>literal</b>"))
    light_html = view.toHtml()
    palette = QPalette(view.palette())
    palette.setColor(QPalette.ColorRole.Base, QColor("#20242b"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#f3f4f6"))
    view.setPalette(palette)
    assert view.toHtml() != light_html
    assert "<b>literal</b>" in view.toPlainText()


def test_conversation_switch_clears_previous_text_selection(qtbot):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.set_messages([TranscriptMessage("chat-one", "assistant", "Агент", "Selected text")])
    view.setTextCursor(view.document().find("Selected text"))
    assert view.textCursor().hasSelection()
    view.set_messages([TranscriptMessage("chat-two", "assistant", "Агент", "Unrelated new history")])
    assert not view.textCursor().hasSelection()
    assert "Unrelated new history" in view.toPlainText()


def test_token_burst_is_coalesced_without_losing_latest_text(qtbot):
    from PySide6.QtTest import QSignalSpy

    view = ChatTranscriptView()
    qtbot.addWidget(view)
    changes = QSignalSpy(view.document().contentsChanged)
    for index in range(50):
        view.set_streaming_text(f"Latest token {index}")
    qtbot.waitUntil(lambda: "Latest token 49" in view.toPlainText())
    assert changes.count() < 10


@pytest.mark.parametrize("stream_id", ["__stream__", "reply"])
def test_stream_replaces_only_the_last_message_and_reparses_its_markdown(qtbot, qapp, monkeypatch, stream_id):
    view, reference = ChatTranscriptView(), ChatTranscriptView()
    qtbot.addWidget(view)
    qtbot.addWidget(reference)
    step = TranscriptMessage("step", "assistant", "Agent", "Earlier details")
    history = [TranscriptMessage("u", "user", "User", "Question 🐈"),
               TranscriptMessage("a", "assistant", "Agent", "Earlier answer", activity=(step,))]
    view.set_messages(history)
    view.show()
    qtbot.waitExposed(view)
    view.open_search()
    view.search_bar.query.setText("answer")
    selected = view.textCursor().selectionStart()
    end_of_history = view.document().characterCount() - 1
    edits, rebuilds = [], []
    view.document().contentsChange.connect(lambda start, *_: edits.append(start))
    set_html = view.setHtml

    def count_rebuild(html):
        rebuilds.append(len(html))
        set_html(html)

    monkeypatch.setattr(view, "setHtml", count_rebuild)
    answer = TranscriptMessage(stream_id, "assistant", "Agent", "**answer")

    def update(message):
        if stream_id == "__stream__":
            view.set_streaming_text(message.content, message.label)
        else:
            view.set_messages([*history, message], streaming=True)

    update(answer)
    qtbot.waitUntil(lambda: "**answer" in view.toPlainText())
    answer = replace(answer, content="**answer** [web](https://example.org)\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    update(answer)
    qtbot.waitUntil(lambda: "web" in view.toPlainText())
    reference.set_messages([*history, answer])
    assert view.toHtml() == reference.toHtml()
    assert view.search_bar.counter.text() == "1/2" and len(view.extraSelections()) == 2
    assert view.textCursor().selectionStart() == selected and view.textCursor().selectedText() == "answer"
    view.anchorClicked.emit(QUrl(f"screph-chat:copy/{stream_id}"))
    assert qapp.clipboard().text() == answer.content
    assert 'href="https://example.org"' in view.toHtml()

    view.setTextCursor(view.document().find("web"))
    answer = replace(answer, content=answer.content + "\n\nFinished")
    update(answer)
    qtbot.waitUntil(lambda: "Finished" in view.toPlainText())
    assert view.textCursor().selectedText() == "web"
    assert edits and min(edits) >= end_of_history and not rebuilds
    view.anchorClicked.emit(QUrl("screph-chat:activity/a"))
    assert rebuilds and "Earlier details" in view.toPlainText()
    assert view.toPlainText().count("Finished") == 1
    rebuilds.clear()
    view.setTextCursor(view.document().find("web"))
    update(replace(answer, content="Short reply"))
    qtbot.waitUntil(lambda: "Short reply" in view.toPlainText())
    assert not rebuilds and "Earlier details" in view.toPlainText()
    assert not view.textCursor().hasSelection() and view.search_bar.counter.text() == "1/1"


def test_stream_rebuilds_changed_history_and_finishes_before_the_timer(qtbot):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    first = TranscriptMessage("q", "user", "User", "First")
    reply = TranscriptMessage("a", "assistant", "Agent", "Partial")
    view.set_messages([first, reply])
    view.set_messages([first, replace(reply, content="Extended")], streaming=True)
    qtbot.waitUntil(lambda: "Extended" in view.toPlainText())
    changed = replace(first, content="Revised question")
    view.set_messages([changed, replace(reply, content="Almost")], streaming=True)
    qtbot.waitUntil(lambda: "Almost" in view.toPlainText())
    assert "Revised question" in view.toPlainText() and "First" not in view.toPlainText()
    final = [changed, replace(reply, content="Complete answer")]
    view.set_messages(final, streaming=True)
    view.set_messages(final)
    assert view.toPlainText().count("Complete answer") == 1 and "Almost" not in view.toPlainText()


def test_follow_latest_survives_layout_growth_resize_and_manual_scroll(qtbot, qapp):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.resize(360, 180)
    view.set_messages([TranscriptMessage("answer", "assistant", "Агент", "Long wrapped line " * 600)])
    view.show()
    bar = view.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    view.resize(270, 160)
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    QTest.keyClick(view, Qt.Key.Key_PageUp)
    assert bar.value() < bar.maximum()
    paused = bar.value()
    view.set_streaming_text("New tokens " * 150)
    qtbot.waitUntil(lambda: "New tokens" in view.toPlainText())
    qapp.processEvents()
    assert bar.value() == paused
    # Drag/scroll to the bottom resumes following, without the jump button.
    bar.setValue(bar.maximum())
    view.set_streaming_text("Last token " * 300)
    qtbot.waitUntil(lambda: "Last token" in view.toPlainText() and bar.value() == bar.maximum())
    view.resize(430, 240)
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    assert not view.jump_to_latest.isVisible()


def test_completed_activity_collapses_keeps_final_and_can_be_copied(qtbot, qapp):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.resize(350, 180)
    view.show()
    trace = TranscriptMessage("trace", "assistant", "Агент", "Step details\n\n" * 60)
    view.set_messages([trace])
    qtbot.waitUntil(lambda: view.verticalScrollBar().maximum() > 0)
    final = TranscriptMessage("answer", "assistant", "Агент", "**Finished**", activity=(trace,))
    view.set_messages([final])
    assert "Finished" in view.toPlainText() and "Step details" not in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:activity/answer"))
    assert "Step details" in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:copy/trace"))
    assert qapp.clipboard().text() == trace.content
    view.set_messages([final])
    assert "Step details" in view.toPlainText()
    view.anchorClicked.emit(QUrl("screph-chat:activity/answer"))
    qtbot.waitUntil(lambda: view.verticalScrollBar().value() == view.verticalScrollBar().maximum())
    assert "Step details" not in view.toPlainText()


def test_transcript_search_wraps_and_survives_streaming_from_composer_shortcut(qtbot):
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    view = ChatTranscriptView(host)
    composer = ChatComposer(host)
    layout.addWidget(view)
    layout.addWidget(composer)
    view.bind_search_shortcut(composer)
    view.set_messages([
        TranscriptMessage("one", "user", "Вы", "Needle at the start"),
        TranscriptMessage("two", "assistant", "Агент", "A needle in a long answer.\n\n" + "Text\n\n" * 20 + "Last needle."),
    ])
    host.resize(400, 350)
    host.show()
    qtbot.waitExposed(host)
    host.activateWindow()
    composer.setFocus()
    qtbot.waitUntil(composer.hasFocus)
    qtbot.keyClick(composer, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(view.search_bar.isVisible)
    search = view.search_bar
    qtbot.keyClicks(search.query, "needle")
    host.resize(220, 350)
    qtbot.waitUntil(lambda: search.rect().contains(search.close_button.geometry()))
    assert search.counter.text() == "1/3"
    assert view.textCursor().selectedText() == "Needle"
    qtbot.keyClick(search.query, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert search.counter.text() == "3/3"
    qtbot.keyClick(search.query, Qt.Key.Key_Return)
    assert search.counter.text() == "1/3"
    selected = view.textCursor().selectionStart()
    view.set_streaming_text("A fourth needle arrives.")
    qtbot.waitUntil(lambda: search.counter.text() == "1/4")
    assert view.textCursor().selectionStart() == selected
    assert view.textCursor().selectedText() == "Needle"
    assert not view._follow_latest
    assert len(view.extraSelections()) == 4
    qtbot.keyClick(search.query, Qt.Key.Key_Escape)
    assert search.isHidden()
    assert not view.extraSelections()
    assert view.viewportMargins().top() == 0


def test_transcript_search_handles_empty_matches_and_conversation_switch(qtbot):
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.set_messages([TranscriptMessage("old", "assistant", "Агент", "Old result")])
    view.show()
    view.open_search()
    search = view.search_bar
    search.query.setText("result")
    assert search.counter.text() == "1/1"
    view.set_messages([TranscriptMessage("new", "assistant", "Агент", "New conversation")])
    assert search.counter.text() == "0/0"
    assert not search.next_button.isEnabled()
    assert not view.extraSelections()
    search.query.clear()
    assert search.counter.text() == ""
