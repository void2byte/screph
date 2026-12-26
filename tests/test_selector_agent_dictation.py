"""The checkmark sends a voice message. A stop alone opens the compact transcript for review."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QWidget

from screen_selector.selector.integrations.voice.target_authority import VoiceAnnotationTarget
from ui_common import agent_ui_hooks as hooks_module, keyboard_keys
from voice_control.session import (
    SessionTerminal, VoiceEventMetadata, VoiceFailure, VoiceFailureCode, VoiceSessionMode, VoiceTerminalStatus,
)
from tests.test_selector_voice_target_authority import element, host

WORDS = "Проверь эту рамку"
RUSSIAN_EF = 0x424  # "Ф": the A key under the Russian layout


@pytest.fixture
def dictation(host, monkeypatch, tmp_path):
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    from test_shortcut_service import SettingsAdapter

    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "windows")
    del host.manager.auto_finalize_if_pending  # The real rule: a visible recording is finished, not replaced.
    host.window.tools_panel = SimpleNamespace(
        shortcut_service=get_shortcut_service(SettingsAdapter(tmp_path / "keys.json")))
    host.context, host.staged, host.sent = object(), [], []
    monkeypatch.setattr(hooks_module, "agent_ui_hooks", lambda: SimpleNamespace(
        prepare_selector_voice_task=lambda _window: host.context,
        stage_selector_voice_task=lambda _window, text, *, voice_context, send: (
            host.sent if send else host.staged).append((text, voice_context))))
    host.handler.agent_task_ready.connect(host.manager._on_agent_voice_task_ready)
    host.manager.start_agent_voice_task()
    host.widget = host.handler.widget
    assert host.widget.isVisible() and len(host.widget.handles) == 1
    return host


def _finish(dictation, status=VoiceTerminalStatus.COMPLETED, text=WORDS):
    handle = dictation.widget.handles[0]
    dictation.widget.voice_session_terminal.emit(SessionTerminal(
        metadata=VoiceEventMetadata(session_id=handle.session_id,
            consumer_request_id=handle.request.consumer_request_id, sequence=1, occurred_at=1.0,
            provider_id="vosk", mode=VoiceSessionMode.LIVE),
        status=status, final_text=text, failure=VoiceFailure(VoiceFailureCode.INTERNAL_ERROR, "link lost")
        if status is VoiceTerminalStatus.FAILED else None))


def _press(target, key, *, virtual_key=0, text="", repeat=False, modifiers=Qt.KeyboardModifier.NoModifier):
    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers, 0, virtual_key, 0, text, repeat)
    QCoreApplication.sendEvent(target, event)


ENDS = {
    "canvas key again": lambda d: d.manager.start_agent_voice_task(),
    "key in the recording window": lambda d: _press(d.widget, RUSSIAN_EF, virtual_key=0x41, text="ф"),
    "checkmark": lambda d: d.widget.annotation_finalize_requested.emit(),
    "escape": lambda d: _press(d.widget, Qt.Key.Key_Escape),
    "click on canvas": lambda d: d.manager.auto_finalize_if_pending(),
    "silence": lambda d: None,
    "new project": lambda d: d.manager.reset_voice_annotation_state(reason="new_project"),
}


@pytest.mark.parametrize("end", ENDS)
@pytest.mark.parametrize("change", ["none", "frame deleted", "other project"])
def test_only_the_checkmark_sends_and_stop_keeps_the_editor(dictation, qtbot, end, change):
    if change == "frame deleted":
        del dictation.canvas.elements_map["1"]
    elif change == "other project":
        dictation.canvas.data_manager.current_project_id = "B"
        dictation.canvas._project_generation += 1
        dictation.manager.revoke_stale_voice_requests()

    ENDS[end](dictation)
    dictation.widget.handles[0].cancel.assert_not_called()  # Recorded sound still has to be recognized.
    _finish(dictation)

    if end in ("canvas key again", "key in the recording window", "silence") and change != "other project":
        assert dictation.widget.isVisible() and dictation.widget.message_mode
        assert not dictation.staged and not dictation.sent and dictation.widget.text == WORDS
        dictation.widget.text = "Исправлено"
        dictation.widget.annotation_finalize_requested.emit()
        assert dictation.sent == [("Исправлено", dictation.context)] and not dictation.staged
    elif end == "checkmark" and change != "other project":
        assert dictation.sent == [(WORDS, dictation.context)] and not dictation.staged
    else:
        assert dictation.staged == [(WORDS, dictation.context)] and not dictation.sent
    qtbot.wait(300)  # A restart of the recording was scheduled 200 ms after its end.
    assert len(dictation.widget.handles) == 1
    assert dictation.handler.current_request is None and not dictation.widget.isVisible()


@pytest.mark.parametrize("status", [VoiceTerminalStatus.FAILED, VoiceTerminalStatus.CANCELLED])
def test_a_failed_recording_keeps_the_words_recognized_before_the_failure(dictation, status):
    errors = []
    dictation.handler.recognition_error.connect(errors.append)
    dictation.widget.text = WORDS

    dictation.widget.annotation_finalize_requested.emit()
    _finish(dictation, status, text="")

    assert not dictation.sent
    assert dictation.staged == [(WORDS, dictation.context)]
    assert bool(errors) is (status is VoiceTerminalStatus.FAILED)


def test_a_stuck_recognition_and_a_new_description_keep_the_recognized_words(dictation):
    dictation.widget.text = WORDS
    dictation.handler.reset_session_state(reason="stuck")
    assert dictation.staged == [(WORDS, dictation.context)]


@pytest.mark.parametrize("status", [VoiceTerminalStatus.COMPLETED_EMPTY, VoiceTerminalStatus.FAILED])
def test_nothing_recognized_changes_nothing(dictation, status):
    dictation.manager.start_agent_voice_task()
    _finish(dictation, status, text="")
    assert dictation.staged == []
    assert dictation.handler.current_request is None and not dictation.widget.isVisible()


def test_the_close_button_drops_the_recording(dictation):
    dictation.widget.text = WORDS
    dictation.widget.annotation_cancelled.emit()
    assert dictation.staged == [] and dictation.handler.current_request is None


def test_a_held_or_modified_key_does_not_end_the_recording(dictation):
    _press(dictation.widget, Qt.Key.Key_A, virtual_key=0x41, text="a", repeat=True)
    _press(dictation.widget, Qt.Key.Key_A, virtual_key=0x41, modifiers=Qt.KeyboardModifier.ControlModifier)
    dictation.widget.handles[0].finish_input.assert_not_called()


def test_the_agent_key_after_a_description_records_the_message_once(dictation, qtbot):
    """Words said before the key stay a description, words said after it go to the agent."""
    dictation.handler.reset_session_state()
    dictation.handler.start_annotation(VoiceAnnotationTarget.capture(dictation.window, "element", "1"), QPoint())
    description = dictation.widget.handles[-1]
    dictation.manager.start_agent_voice_task()
    dictation.manager.start_agent_voice_task()  # An impatient second press while the description is saved.
    dictation.widget.voice_session_terminal.emit(SessionTerminal(
        metadata=VoiceEventMetadata(session_id=description.session_id,
            consumer_request_id=description.request.consumer_request_id, sequence=1, occurred_at=1.0,
            provider_id="vosk", mode=VoiceSessionMode.LIVE),
        status=VoiceTerminalStatus.COMPLETED, final_text="Вход"))
    assert dictation.item.description_human == "Вход"
    qtbot.waitUntil(lambda: len(dictation.widget.handles) == 3)
    qtbot.wait(300)
    assert len(dictation.widget.handles) == 3
    dictation.widget.handles[-1].finish_input.assert_not_called()
    assert dictation.handler.current_session_kind() == "agent_task"


def test_cv_panel_key_works_only_inside_the_panel(qtbot):
    from screen_selector.cv.panel.shortcuts import install_shortcuts
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import QCheckBox, QComboBox, QPushButton, QVBoxLayout

    window = QWidget()
    qtbot.addWidget(window)
    canvas, panel = QPushButton(window), QWidget(window)
    inside, graph = QPushButton(panel), QPushButton(panel)
    layout = QVBoxLayout(window)
    layout.addWidget(canvas)
    layout.addWidget(panel)
    applied, arranged = [], []
    panel.apply = lambda: applied.append(True)
    QShortcut("A", graph, activated=lambda: arranged.append(True), context=Qt.ShortcutContext.WidgetShortcut)
    for name in ("save", "add_elements", "clear_overlay", "activate_pipette", "_accept_hover_segment"):
        setattr(panel, name, lambda: None)
    panel.show_overlay_chk, panel.mode_box = QCheckBox(panel), QComboBox(panel)
    install_shortcuts(panel)
    window.show()
    window.activateWindow()
    canvas.setFocus()
    qtbot.waitUntil(canvas.hasFocus)
    qtbot.keyClick(canvas, Qt.Key.Key_A)
    assert applied == []
    inside.setFocus()
    qtbot.keyClick(inside, Qt.Key.Key_A)
    assert applied == [True]
    graph.setFocus()
    qtbot.keyClick(graph, Qt.Key.Key_A)
    assert (applied, arranged) == ([True], [True])
    panel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    panel.setFocus()
    qtbot.keyClick(panel, Qt.Key.Key_A)
    assert applied == [True, True]
