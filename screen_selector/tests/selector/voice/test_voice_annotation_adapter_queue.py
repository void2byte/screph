"""Selector voice routing through one injected, correlated session at a time."""

from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, Signal

from screen_selector.selector.integrations.voice import voice_annotation_adapter as adapter_mod
from voice_control.session import (
    SessionTerminal, VoiceEventMetadata, VoiceSessionMode, VoiceSessionState,
    VoiceTerminalStatus,
)
from tests.selector_voice_support import add_voice_target, install_voice_project
from screen_selector.selector.integrations.voice.target_authority import VoiceRequest

pytestmark = pytest.mark.usefixtures("qt_application")


class _Runtime:
    def is_enabled(self):
        return True


class _Handle:
    def __init__(self, session_id, consumer_request_id):
        self.session_id = session_id
        self.request = SimpleNamespace(consumer_request_id=consumer_request_id)
        self.state = VoiceSessionState.LISTENING
        self.finish_calls = 0
        self.cancel_calls = 0

    def finish_input(self):
        self.finish_calls += 1
        return True

    def cancel(self):
        self.cancel_calls += 1
        return True


class _Widget(QObject):
    recognition_error = Signal(str)
    voice_session_started = Signal(object)
    voice_session_terminal = Signal(object)
    annotation_finalize_requested = Signal()
    annotation_cancelled = Signal()

    def __init__(self, parent=None, settings_manager=None, session_runtime=None):
        super().__init__(parent)
        self.session_runtime = session_runtime
        self._parent_widget = parent
        self.visible = False
        self.text = ""
        self.pos = None
        self.handles = []
        self.request_ids = []
        self.reset_calls = []
        self.kept_texts = []
        self.standalone_errors = []
        self.start_returns_none = False
        self.recognition_error.connect(self._show_runtime_recognition_error_dialog)

    def _show_runtime_recognition_error_dialog(self, message):
        self.standalone_errors.append(message)

    def parentWidget(self):
        return self._parent_widget

    def setParent(self, parent):
        self._parent_widget = parent
        super().setParent(parent)

    def set_voice_session_text(self, text):
        self.text = text

    def get_annotation_text(self):
        return self.text

    def move(self, pos):
        self.pos = pos

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def raise_(self):
        pass

    def activateWindow(self):
        pass

    def isVisible(self):
        return self.visible

    def start_voice_session(self, *, consumer_request_id):
        self.request_ids.append(consumer_request_id)
        if self.start_returns_none:
            return None
        handle = _Handle(f"session-{len(self.handles) + 1}", consumer_request_id)
        self.handles.append(handle)
        return handle

    def reset_voice_session_ui(self, *, hide_widget=True):
        self.reset_calls.append(hide_widget)
        if hide_widget:
            self.hide()

    def keep_voice_session_editor_open(self, text):
        self.kept_texts.append(text)
        self.set_voice_session_text(text)
        self.show()
        return True

    def finish_annotation(self):
        self.annotation_finalize_requested.emit()
        self.hide()
        return True


class _Settings:
    def __init__(self, mode="selection_start"):
        self.mode = mode

    def get_setting(self, key, default=None, expected_type=None):
        if key == "selection.voice_microphone_prewarm_mode":
            return self.mode
        return default


@pytest.fixture
def handler(monkeypatch, qtbot):
    monkeypatch.setattr(adapter_mod, "FullVoiceAnnotationWidget", _Widget)
    monkeypatch.setattr(
        adapter_mod.WidgetPositioningHelper, "compute_safe_local_pos",
        lambda pos, _widget, _host: pos,
    )
    window = install_voice_project(QObject())
    instance = adapter_mod.VoiceAnnotationHandler(
        window, _Settings(), voice_session_runtime=_Runtime()
    )
    yield instance
    instance.cleanup_resources()
    instance.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _target(handler, identifier):
    return add_voice_target(handler.main_window_ref, identifier)


def _agent_request(handler):
    return VoiceRequest.create(handler.main_window_ref, adapter_mod.VoiceAnnotationSessionKind.AGENT_TASK)


def _terminal(handle, text="", status=VoiceTerminalStatus.COMPLETED):
    return SessionTerminal(
        metadata=VoiceEventMetadata(
            session_id=handle.session_id,
            consumer_request_id=handle.request.consumer_request_id, sequence=1, occurred_at=1.0,
            provider_id="vosk", mode=VoiceSessionMode.LIVE,
        ),
        status=status, final_text=text,
    )


def _complete_and_accept(handler, text):
    handle = handler.widget.handles[-1]
    handle.state = VoiceSessionState.COMPLETED
    handler.widget.voice_session_terminal.emit(_terminal(handle, text))
    assert handler.widget.finish_annotation() is True


def test_requires_injected_open_runtime():
    with pytest.raises(ValueError, match="injected voice session runtime"):
        adapter_mod.VoiceAnnotationHandler(None, _Settings())
    with pytest.raises(RuntimeError, match="closed"):
        adapter_mod.VoiceAnnotationHandler(
            None, _Settings(), voice_session_runtime=SimpleNamespace(is_enabled=lambda: False)
        )


def test_start_annotation_injects_runtime_positions_editor_and_freezes_target(handler):
    updates = []
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    handler.start_annotation(_target(handler, 42), QPoint(10, 20))
    widget, handle = handler.widget, handler.widget.handles[0]
    assert widget.session_runtime is handler.voice_session_runtime
    assert widget.pos == QPoint(10, 20) and widget.visible
    assert widget.text == "desc 42"
    assert widget.request_ids[0].startswith("selector:annotation:")
    assert handler.current_session_kind() == "annotation"
    handler.start_annotation(_target(handler, 43), QPoint(30, 40))
    handler.start_agent_task(QPoint(30, 40), request=_agent_request(handler))
    assert len(widget.handles) == 1 and handler.get_target_element_id() == "annotation_target:element:42"
    widget.voice_session_terminal.emit(_terminal(_Handle("stale", "stale-request"), "wrong"))
    assert updates == []
    handle.state = VoiceSessionState.COMPLETED
    widget.voice_session_terminal.emit(_terminal(handle, "recognized"))
    assert updates == [] and widget.kept_texts == ["recognized"]
    widget.finish_annotation()
    widget.voice_session_terminal.emit(_terminal(handle, "duplicate"))
    assert updates == [("42", "recognized")]


def test_three_sequential_completed_targets_do_not_cross_assign(handler):
    updates, old_handles = [], []
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    for number in range(3):
        handler.start_annotation(_target(handler, number), QPoint(number, number))
        widget = handler.widget
        assert len(widget.handles) == number + 1
        for old in old_handles:
            widget.voice_session_terminal.emit(_terminal(old, "late"))
        _complete_and_accept(handler, f"text-{number}")
        old_handles.append(widget.handles[-1])
    assert updates == [(str(i), f"text-{i}") for i in range(3)]
    assert len(set(handler.widget.request_ids)) == 3


def test_cancel_annotation_rejects_late_terminal_and_uses_typed_element_id(handler):
    cancelled, updates = [], []
    handler.annotation_cancelled.connect(lambda request: cancelled.append(request.target.target_id))
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    handler.start_annotation(_target(handler, 10), QPoint(0, 0))
    handle = handler.widget.handles[-1]
    handler.widget.annotation_cancelled.emit()
    handler.widget.voice_session_terminal.emit(_terminal(handle, "late"))
    assert cancelled == ["10"] and updates == []
    assert handle.cancel_calls == 1
    assert handler.get_target_element_id() is None and not handler.widget.visible


def test_agent_task_cancel_does_not_emit_annotation_cancel(handler):
    cancelled, ready = [], []
    handler.annotation_cancelled.connect(lambda request: cancelled.append(request.target.target_id))
    handler.agent_task_ready.connect(ready.append)
    handler.start_agent_task(QPoint(0, 0), request=_agent_request(handler))
    handle = handler.widget.handles[-1]
    assert handler.current_session_kind() == "agent_task"
    handler.stop_annotation()
    handler.widget.voice_session_terminal.emit(_terminal(handle, "late"))
    assert handle.cancel_calls == 1 and cancelled == [] and ready == []


def test_stop_recording_keeps_editor_until_accepting_edited_text(handler):
    updates, activity = [], []
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    handler.editor_activity_changed.connect(activity.append)
    handler.start_annotation(_target(handler, 42), QPoint(0, 0))
    handle = handler.widget.handles[-1]
    handler.stop_recording()
    assert handle.finish_calls == 1
    handle.state = VoiceSessionState.COMPLETED
    handler.widget.voice_session_terminal.emit(_terminal(handle, "recognized"))
    assert updates == [] and activity == [True]
    assert handler.widget.visible and handler.widget.text == "recognized"
    assert handler.widget.reset_calls == []
    handler.widget.set_voice_session_text("edited")
    handler.widget.finish_annotation()
    assert updates == [("42", "edited")] and activity == [True, False]


def test_finalize_during_recording_waits_for_matching_terminal(handler):
    updates = []
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    handler.start_annotation(_target(handler, 5), QPoint(0, 0))
    handle = handler.widget.handles[-1]
    assert handler.force_finalize_annotation() is True
    assert handle.finish_calls == 1 and updates == []
    handler.widget.voice_session_terminal.emit(_terminal(_Handle("stale", "stale-request"), "wrong"))
    handle.state = VoiceSessionState.COMPLETED
    handler.widget.voice_session_terminal.emit(_terminal(handle, "final"))
    assert updates == [("5", "final")]
    assert handler.widget.reset_calls == [True]


@pytest.mark.parametrize("mode", ["selection_start", "disabled", "off", "invalid"])
def test_prewarm_is_disabled_without_creating_widget(handler, mode):
    handler.settings_manager.mode = mode
    assert handler.apply_microphone_prewarm_mode() == "disabled"
    assert handler.prewarm_for_selection("element_rect") is False
    handler.finish_selection_prewarm("element_rect")
    assert handler.widget is None


def test_hidden_editor_still_reports_active_service_session(handler):
    handler.start_annotation(_target(handler, 5), QPoint(0, 0))
    handler.widget.hide()
    assert handler.has_active_session() is True
    assert handler.active_session_age_ms() is not None


def test_failed_start_cancels_target_once_without_retry(handler):
    cancelled = []
    handler.annotation_cancelled.connect(lambda request: cancelled.append(request.target.target_id))
    widget = handler._ensure_widget()
    widget.start_returns_none = True
    handler.start_annotation(_target(handler, 77), QPoint(0, 0))
    assert len(widget.request_ids) == 1 and cancelled == ["77"]
    assert handler.current_session_kind() == ""
    assert handler.get_target_element_id() is None and widget.reset_calls == [True]


def test_reset_cancels_and_clears_pending_targets(handler):
    handler.start_annotation(_target(handler, 5), QPoint(0, 0))
    handle = handler.widget.handles[-1]
    handler.reset_session_state(reason="test_reset")
    assert handle.cancel_calls == 1 and handler.current_request is None
    assert handler.get_target_element_id() is None
    assert handler.current_session_kind() == "" and not handler.widget.visible
    handler.widget.voice_session_terminal.emit(_terminal(handle, "late"))
    assert handler.get_target_element_id() is None


def test_new_start_clears_inactive_stale_target_without_cross_assignment(handler):
    updates = []
    handler.annotation_updated.connect(lambda delivery: updates.append((delivery.request.target.target_id, delivery.text)))
    handler._request = VoiceRequest.create(
        handler.main_window_ref, adapter_mod.VoiceAnnotationSessionKind.ANNOTATION,
        target=_target(handler, "stale_previous"),
    )
    handler.start_annotation(_target(handler, 0), QPoint(0, 0))
    _complete_and_accept(handler, "fresh")
    assert updates == [("0", "fresh")]
    assert handler.current_request is None


def test_session_age_starts_at_handle_creation(monkeypatch, handler):
    times = iter([100.0, 112.5])
    monkeypatch.setattr(adapter_mod.time, "monotonic", lambda: next(times, 112.5))
    handler.start_annotation(_target(handler, 6), QPoint(0, 0))
    assert handler.active_session_age_ms() == 12500


def test_cleanup_cancels_handle_once_and_releases_widget(handler):
    handler.start_annotation(_target(handler, 90), QPoint(0, 0))
    widget, handle = handler.widget, handler.widget.handles[-1]
    handler.cleanup_resources()
    assert handle.cancel_calls == 1 and handler.widget is None
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(widget)
    handler.cleanup_resources()
    assert handle.cancel_calls == 1


def test_selector_receives_recognition_error_once_without_widget_dialog(handler):
    errors = []
    handler.recognition_error.connect(errors.append)
    handler.start_annotation(_target(handler, 1), QPoint(0, 0))
    widget = handler.widget
    widget.recognition_error.emit("provider unavailable")
    widget.recognition_error.emit("provider unavailable")
    assert errors == ["provider unavailable"] and widget.standalone_errors == []
    handler.stop_annotation()
    handler.start_annotation(_target(handler, 2), QPoint(0, 0))
    widget.recognition_error.emit("new session error")
    assert errors == ["provider unavailable", "new session error"]
