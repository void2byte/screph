"""Words dictated into a message field go in at its cursor and reach the text they were said for."""

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDockWidget, QMainWindow, QVBoxLayout, QWidget

from ai_agent.conversations.service import ConversationService
from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.ui.agent_messages import AgentMessages
from ai_agent.ui.connected_agent_chat import ConnectedAgentChat
from screen_selector.selector.ui.shell import ui_manager
from tests.test_selector_voice_target_authority import Widget, host, terminal  # noqa: F401
from ui_common.agent_chat.composer import ChatComposer, ChatComposerFrame
from ui_common.voice_input import MessageDictation


@pytest.fixture
def recorder(host, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Widget, "parentWidget", lambda self: self.parent())
    del host.manager.auto_finalize_if_pending  # The real rule: a visible recording is finished, not replaced.
    host.manager._agent_request = None
    host.manager.can_dictate = lambda: True
    host.handler.agent_task_ready.connect(host.manager._on_agent_voice_task_ready)
    return host


@pytest.fixture
def microphone(recorder, qtbot):
    def make(text="", window=None):
        window = window or recorder.window
        frame = ChatComposerFrame(window)
        (window.layout() or QVBoxLayout(window)).addWidget(frame)
        field = ChatComposer(frame)
        frame.content_layout.addWidget(field)
        field.show_draft(text)
        dictation = MessageDictation(field, recorder.manager, frame)
        frame.content_layout.addWidget(dictation.button)
        window.show()
        return dictation

    return make


def _say(recorder, words, number=-1):
    """The recognizer ends the recording with these words."""
    recorder.handler.widget.voice_session_terminal.emit(terminal(recorder.handler.widget.handles[number], words))


def test_words_go_in_where_the_cursor_was_and_can_be_undone(recorder, microphone, qtbot):
    dictation = microphone("Проверь рамку, пожалуйста")
    field, states = dictation.field, []
    dictation.recording_changed.connect(states.append)
    cursor = field.textCursor()
    cursor.setPosition(len("Проверь"), QTextCursor.MoveMode.MoveAnchor)
    cursor.setPosition(len("Проверь рамку"), QTextCursor.MoveMode.KeepAnchor)
    field.setTextCursor(cursor)

    qtbot.mouseClick(dictation.button, Qt.MouseButton.LeftButton)
    assert dictation.recording and dictation.button.toolTip() == "Завершить диктовку"
    field.moveCursor(QTextCursor.MoveOperation.Start)
    field.insertPlainText("Срочно! ")  # The person goes on typing while the recording runs.
    qtbot.mouseClick(dictation.button, Qt.MouseButton.LeftButton)
    recorder.handler.widget.handles[-1].finish_input.assert_called_once()
    _say(recorder, "«Вход» на втором кадре")

    assert field.toPlainText() == "Срочно! Проверь рамку «Вход» на втором кадре, пожалуйста"
    assert states == [True, False]
    field.undo()
    assert field.toPlainText() == "Срочно! Проверь рамку, пожалуйста"


def test_microphone_follows_its_field_and_says_why_it_cannot_record(recorder, microphone):
    dictation, reasons = microphone(), []
    dictation.refused.connect(reasons.append)
    dictation.field.setEnabled(False)
    assert not dictation.button.isEnabled() and not dictation.start()
    dictation.field.setEnabled(True)
    dictation.field.setReadOnly(True)
    assert not dictation.button.isEnabled() and not dictation.start()
    dictation.field.setReadOnly(False)
    recorder.manager.can_dictate = lambda: False
    assert dictation.button.isEnabled() and not dictation.start()
    assert len(reasons) == 1 and "недоступен" in reasons[0]


def test_words_reach_the_dialogue_they_were_dictated_in(recorder, tmp_path, qtbot):
    activity = ExternalAgentActivity()
    service = ConversationService(tmp_path, connected=activity.connected)
    first, second = (service.create(session=session * 32, agent="Codex") for session in "12")
    chat = ConnectedAgentChat(messages=AgentMessages(service, activity), recorder=recorder.manager)
    (recorder.window.layout() or QVBoxLayout(recorder.window)).addWidget(chat)
    recorder.window.show()
    chat.show_conversation(first)
    chat.field.show_draft("Проверь рамку")
    assert chat.dictation.start()

    chat.show_conversation(second)
    recorder.handler.widget.handles[-1].finish_input.assert_called_once()
    _say(recorder, "на втором кадре")

    assert not chat.field.toPlainText()
    chat.show_conversation(first)
    assert chat.field.toPlainText() == "Проверь рамку\n\nна втором кадре"
    service.close()


@pytest.mark.parametrize("streaming,review", [(True, True), (False, True), (False, False)])
def test_connected_agent_voice_checkmark_uses_the_compact_editor(recorder, qtbot, monkeypatch, tmp_path,
                                                                 streaming, review):
    from screen_selector.selector.integrations.voice import voice_annotation_adapter
    from tests.test_voice_mode_rotation import _Runtime, _Settings
    from voice_control.session import PartialTranscript, TranscriptSnapshot, VoiceEventMetadata
    from voice_control.voice_annotation_widget import VoiceAnnotationWidget

    settings = _Settings()
    settings.set_setting("voice_recognition.openai.mode", "streaming" if streaming else "batch")
    from types import SimpleNamespace
    from test_shortcut_service import SettingsAdapter
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    recorder.window.tools_panel = SimpleNamespace(
        shortcut_service=get_shortcut_service(SettingsAdapter(tmp_path / "keys.json")))
    runtime = _Runtime(settings)
    recorder.handler.settings_manager, recorder.handler.voice_session_runtime = settings, runtime
    monkeypatch.setattr(voice_annotation_adapter, "FullVoiceAnnotationWidget", VoiceAnnotationWidget)
    activity = ExternalAgentActivity()
    service = ConversationService(tmp_path, connected=activity.connected)
    conversation = service.create(session="1" * 32, agent="Codex")
    chat = ConnectedAgentChat(messages=AgentMessages(service, activity), recorder=recorder.manager)
    (recorder.window.layout() or QVBoxLayout(recorder.window)).addWidget(chat)
    recorder.window.show()
    chat.show_conversation(conversation)
    qtbot.waitUntil(lambda: chat.recipient is not None, timeout=10000)
    try:
        assert "всё сообщение" in chat.dictation.button.toolTip()
        if not review:
            chat.field.show_draft("Проверь")
            chat.field.moveCursor(QTextCursor.MoveOperation.End)
        assert chat.dictation.start()
        widget = recorder.handler.widget
        view, handle = widget.view, runtime.handles[0]
        assert "Отправить" in view.done_button.accessibleName()
        if streaming:
            metadata = VoiceEventMetadata(session_id=handle.session_id,
                consumer_request_id=handle.request.consumer_request_id, sequence=1, occurred_at=1.0,
                provider_id="openai", mode=handle.mode)
            widget._on_session_runtime_event(PartialTranscript(metadata, TranscriptSnapshot(1, "a", "", "первая")))
            assert view.text_edit.isVisible() and view.text_edit.toPlainText() == "первая"
        if review:
            qtbot.mouseClick(view.record_button, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(lambda: view.text_edit.isVisible() and view.text_edit.toPlainText() == "первая часть")
            assert not service.state(conversation)["messages"] and not chat.field.toPlainText()
            assert not chat.send_button.isEnabled() and chat.dictation.recording
            view.text_edit.setPlainText("После правки")
            qtbot.keyClick(view.text_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        else:
            qtbot.mouseClick(view.done_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(service.state(conversation)["messages"]) and not chat._sending, timeout=10000)
        data = service.state(conversation)
        assert len(data["messages"]) == 1 and handle.finish_calls == 1
        assert data["rows"][-1]["content"] == ("После правки" if review else "Проверь первая часть")
        assert not widget.isVisible() and not chat.field.toPlainText() and not chat.dictation.recording
    finally:
        service.close()


def test_words_outlive_another_project(recorder, microphone):
    dictation = microphone("Сравни с")
    assert dictation.start()
    recorder.canvas._project_generation += 1
    recorder.canvas.data_manager.current_project_id = "B"
    recorder.manager.reset_voice_annotation_state(reason="new_project")
    _say(recorder, "прошлой записью")
    assert dictation.field.toPlainText() == "Сравни с прошлой записью"


def test_the_next_microphone_ends_the_recording_of_the_first(recorder, microphone, qtbot):
    first, second = microphone(), microphone()
    assert first.start() and second.start()
    assert first.recording and not second.recording
    _say(recorder, "первому агенту")
    qtbot.waitUntil(lambda: second.recording)
    _say(recorder, "второму агенту")
    assert (first.field.toPlainText(), second.field.toPlainText()) == ("первому агенту", "второму агенту")


@pytest.mark.parametrize("left", ["closed", "sent"])
def test_a_recording_that_has_not_begun_does_not_outlive_its_message(recorder, microphone, qtbot, left):
    chat = QWidget()
    qtbot.addWidget(chat)
    first, second = microphone(), microphone(window=chat)
    assert first.start() and second.start()  # the second one waits until the first words are recognized
    if left == "closed":
        chat.close()
    else:
        second.field.setReadOnly(True)
        second.field.setReadOnly(False)
    _say(recorder, "первому агенту")
    qtbot.wait(300)
    assert len(recorder.handler.widget.handles) == 1 and not second.recording


@pytest.mark.parametrize("recognized", ["на втором кадре", ""])
def test_a_message_window_outlives_the_selector(recorder, microphone, qtbot, recognized):
    message, reasons = QWidget(), []
    qtbot.addWidget(message)
    dictation = microphone("Проверь рамку", window=message)
    dictation.refused.connect(reasons.append)
    assert dictation.start()
    recorder.handler.widget.text = recognized
    recorder.window._selector_close_accepted = True
    recorder.manager.cleanup_resources()
    assert dictation.field.toPlainText() == f"Проверь рамку {recognized}".strip()
    assert not dictation.recording and len(reasons) == 1 and "прервана" in reasons[0]


def test_a_recording_goes_on_while_its_panel_is_taken_off_the_window(recorder, microphone, qtbot):
    main, content = QMainWindow(), QWidget()
    qtbot.addWidget(main)
    panel = QDockWidget(main)
    panel.setWidget(content)
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
    main.show()
    assert microphone(window=content).start()
    voice = recorder.handler.widget
    for floating in (True, False):
        panel.setFloating(floating)
        qtbot.wait(50)
        assert voice.parent() is main
    panel.hide()
    qtbot.waitUntil(lambda: voice.parent() is recorder.window)


def test_words_follow_their_dialogue_when_the_field_shows_another_one(recorder, microphone):
    dictation, kept = microphone("Черновик первого диалога"), []
    assert dictation.start()
    dictation.leave(kept.append)
    dictation.field.show_draft("Черновик второго диалога")
    _say(recorder, "слова первого диалога")
    assert kept == ["слова первого диалога"]
    assert dictation.field.toPlainText() == "Черновик второго диалога"
    assert dictation.start()
    _say(recorder, "и второго")
    assert dictation.field.toPlainText() == "Черновик второго диалога и второго"


@pytest.mark.parametrize("deleted", [False, True])
def test_words_arrive_after_the_window_has_closed(recorder, microphone, monkeypatch, deleted):
    chat, warnings = QWidget(), []
    chat.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, deleted)
    dictation = microphone(window=chat)
    monkeypatch.setattr(ui_manager.notifications, "warning", lambda _parent, _title, text: warnings.append(text))
    assert dictation.start()
    voice = recorder.handler.widget
    assert voice.parent() is chat
    field = dictation.field
    chat.close()
    assert voice.parent() is recorder.window
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _say(recorder, "последние слова")
    if deleted:
        assert len(warnings) == 1 and "последние слова" in warnings[0]
    else:
        assert field.toPlainText() == "последние слова" and not warnings
        chat.deleteLater()
