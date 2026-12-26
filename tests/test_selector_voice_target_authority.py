"""Synthetic Selector consumer proofs; no provider SDK or microphone."""
from types import SimpleNamespace
from unittest.mock import Mock
import weakref

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtWidgets import QLineEdit, QWidget

from screen_selector.selector.integrations.voice import voice_annotation_adapter as adapter
from screen_selector.selector.integrations.voice.target_authority import (
    VoiceAnnotationSessionKind as Kind, VoiceAnnotationTarget, VoiceDelivery,
    VoiceEditorTarget, VoiceRequest,
)
from screen_selector.selector.ui.shell import ui_manager as ui_module
from screen_selector.selector.ui.shell.ui_manager import UIManager
from voice_control.session import SessionTerminal, VoiceEventMetadata, VoiceSessionMode, VoiceTerminalStatus


class Widget(QObject):
    recognition_error = Signal(str)
    voice_session_started = Signal(object)
    voice_session_terminal = Signal(object)
    annotation_finalize_requested = Signal()
    annotation_cancelled = Signal()

    def __init__(self, parent=None, **_kwargs):
        super().__init__(parent)
        self.host = parent
        self.text = ""
        self.visible = False
        self.handles = []
        self.recognition_error.connect(self._show_runtime_recognition_error_dialog)

    def _show_runtime_recognition_error_dialog(self, _message): pass
    def parentWidget(self): return self.host
    def set_message_mode(self, enabled): self.message_mode = enabled
    def finish_voice_session(self): return self.handles[-1].finish_input()
    def set_voice_session_text(self, text): self.text = text
    def get_annotation_text(self): return self.text
    def move(self, _pos): pass
    def show(self): self.visible = True
    def hide(self): self.visible = False
    def isVisible(self): return self.visible
    def raise_(self): pass
    def activateWindow(self): pass
    def reset_voice_session_ui(self, *, hide_widget=True):
        self.text = ""
        if hide_widget: self.hide()
    def keep_voice_session_editor_open(self, text): self.text = text
    def start_voice_session(self, *, consumer_request_id):
        handle = SimpleNamespace(session_id=f"session-{len(self.handles)}", cancel=Mock(return_value=True),
                                 finish_input=Mock(return_value=True),
                                 request=SimpleNamespace(consumer_request_id=consumer_request_id))
        self.handles.append(handle)
        self.voice_session_started.emit(handle)
        return handle


def element(name="A"):
    return SimpleNamespace(id="1", description_human=name, image_series=[])


@pytest.fixture
def host(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    item = element()
    canvas = SimpleNamespace(_project_generation=1, elements_map={"1": item}, features_map={},
        feature_matches_map={}, edges_map={}, data_manager=SimpleNamespace(current_project_id="A",
        require_project_mutation_allowed=Mock()))
    window.canvas_controller = canvas
    window.update_status_bar = Mock()
    window.semantic_command_router = SimpleNamespace(accept_voice_annotation=Mock())
    window.info_panel_controller = SimpleNamespace(
        current_selected_element_id="1", current_selected_feature_id=None, current_selected_match_id=None,
        update_element_main_annotation=lambda key, text: setattr(canvas.elements_map[key], "description_human", text),
        update_feature_description=lambda key, text: setattr(canvas.features_map[key], "description_human", text),
        update_feature_match_description=Mock(), update_annotation_target=Mock(return_value=True),
    )
    monkeypatch.setattr(adapter, "FullVoiceAnnotationWidget", Widget)
    monkeypatch.setattr(adapter.WidgetPositioningHelper, "compute_safe_local_pos", lambda pos, *_args: pos)
    handler = adapter.VoiceAnnotationHandler(window, SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True))
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = window
    manager.voice_annotation_handler = handler
    manager._text_dictation_request = None
    manager.auto_finalize_if_pending = lambda: False
    handler.annotation_updated.connect(manager._on_voice_annotation_handler_updated)
    handler.text_input_ready.connect(manager._on_text_dictation_ready)
    handler.text_input_cancelled.connect(manager._on_text_dictation_cancelled)
    window.ui_manager = manager
    yield SimpleNamespace(window=window, canvas=canvas, item=item, handler=handler, manager=manager)
    handler.cleanup_resources()
    handler.deleteLater()


def delivery(host, text="spoken A"):
    target = VoiceAnnotationTarget.capture(host.window, "element", "1")
    return VoiceDelivery(VoiceRequest.create(host.window, Kind.ANNOTATION, target=target), text)


def terminal(handle, text="spoken A"):
    return SessionTerminal(metadata=VoiceEventMetadata(session_id=handle.session_id,
        consumer_request_id=handle.request.consumer_request_id, sequence=1, occurred_at=1.0,
        provider_id="vosk", mode=VoiceSessionMode.LIVE),
        status=VoiceTerminalStatus.COMPLETED, final_text=text)


@pytest.mark.parametrize("change", ["project", "aba", "replacement", "deleted", "canvas", "data_owner"])
def test_receipt_rejects_changed_original_authority(host, change):
    result = delivery(host)
    if change == "project":
        host.canvas._project_generation += 1
        host.canvas.data_manager.current_project_id = "B"
    elif change == "aba":
        host.canvas._project_generation += 2
    elif change == "replacement": host.canvas.elements_map["1"] = element("replacement")
    elif change == "deleted": del host.canvas.elements_map["1"]
    elif change == "canvas": host.window.canvas_controller = SimpleNamespace(**vars(host.canvas))
    else: host.canvas.data_manager = SimpleNamespace(current_project_id="A", require_project_mutation_allowed=Mock())

    host.manager._on_voice_annotation_handler_updated(result)

    assert host.item.description_human == "A"
    host.window.semantic_command_router.accept_voice_annotation.assert_not_called()


def test_queued_receipt_cannot_write_same_id_in_new_project(host, qtbot):
    # Replace the direct connection with the actual queued Qt consumer route.
    host.handler.annotation_updated.disconnect(host.manager._on_voice_annotation_handler_updated)
    host.handler.annotation_updated.connect(host.manager._on_voice_annotation_handler_updated,
                                           Qt.ConnectionType.QueuedConnection)
    host.handler.start_annotation(VoiceAnnotationTarget.capture(host.window, "element", "1"), QPoint())
    handle = host.handler._active_voice_session_handle
    assert host.handler.finalize_annotation()
    host.handler.widget.voice_session_terminal.emit(terminal(handle))
    b = element("B")
    host.canvas.elements_map["1"] = b
    host.canvas.data_manager.current_project_id = "B"
    host.canvas._project_generation += 1
    qtbot.waitUntil(lambda: host.handler.current_request is None)
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.sendPostedEvents()
    assert b.description_human == "B" and host.item.description_human == "A"


def test_target_selection_change_does_not_retarget_and_semantic_revalidates(host):
    result = delivery(host)
    host.window.info_panel_controller.current_selected_element_id = "different selection"
    host.manager._on_voice_annotation_handler_updated(result)
    assert host.item.description_human == "spoken A"
    host.window.semantic_command_router.accept_voice_annotation.assert_called_once_with(result.request.target.ref, "spoken A")
    host.window.semantic_command_router.accept_voice_annotation.reset_mock()

    def replace_after_update(_identifier, text):
        host.item.description_human = text
        host.canvas._project_generation += 1
        host.canvas.elements_map["1"] = element("B")
    host.window.info_panel_controller.update_element_main_annotation = replace_after_update
    host.manager._on_voice_annotation_handler_updated(result)
    host.window.semantic_command_router.accept_voice_annotation.assert_not_called()
    assert host.canvas.elements_map["1"].description_human == "B"


def test_deferred_start_retains_original_target(host, monkeypatch):
    pending = []
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda _delay, callback: pending.append(callback))
    host.manager.start_voice_annotation("1", defer_ms=1)
    host.canvas._project_generation += 1
    host.canvas.elements_map["1"] = element("B")
    pending.pop()()
    assert host.handler.widget is None and host.handler.current_request is None


def test_queued_old_editor_ready_and_cancel_do_not_consume_new_editor_request(host, qtbot):
    editor = QLineEdit()
    qtbot.addWidget(editor)
    old = VoiceRequest.create(host.window, Kind.TEXT_INPUT,
        consumer_context=VoiceEditorTarget(weakref.ref(editor), ""))
    current = VoiceRequest.create(host.window, Kind.TEXT_INPUT,
        consumer_context=VoiceEditorTarget(weakref.ref(editor), ""))
    host.manager._text_dictation_request = current
    host.manager._on_text_dictation_cancelled(old)
    host.manager._on_text_dictation_ready(VoiceDelivery(old, "wrong old text"))
    assert host.manager._text_dictation_request is current and editor.text() == ""
    host.manager._on_text_dictation_ready(VoiceDelivery(current, "current text"))
    assert editor.text() == "current text" and host.manager._text_dictation_request is None


def test_late_terminal_revokes_stale_handler_without_writing_b(host):
    host.handler.start_annotation(VoiceAnnotationTarget.capture(host.window, "element", "1"), QPoint())
    handle = host.handler._active_voice_session_handle
    assert host.handler.finalize_annotation()
    host.canvas._project_generation += 1
    host.canvas.elements_map["1"] = element("B")
    host.handler.widget.voice_session_terminal.emit(terminal(handle))
    assert host.canvas.elements_map["1"].description_human == "B"
    assert host.handler.current_request is None


def test_real_failed_load_preserves_a_request_and_accepted_load_revokes_it(qtbot, monkeypatch, tmp_path):
    from tests.test_selector_canvas_project_load import saved_project
    from screen_selector.selector.domain.models import ScreenElement

    state = saved_project.__wrapped__(qtbot, monkeypatch, tmp_path)
    canvas = state.reader
    assert canvas.load_project(str(state.path))
    canvas.graph_manager.add_element(ScreenElement(0, 0, 10, 10, id="1", name="A"))
    window = state.reader_window
    window.canvas_controller = canvas
    monkeypatch.setattr(adapter, "FullVoiceAnnotationWidget", Widget)
    monkeypatch.setattr(adapter.WidgetPositioningHelper, "compute_safe_local_pos", lambda pos, *_args: pos)
    handler = adapter.VoiceAnnotationHandler(window, SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True))
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = window
    manager.voice_annotation_handler = handler
    manager._text_dictation_request = None
    canvas.main_window_logic.ui_manager = manager
    handler.start_annotation(VoiceAnnotationTarget.capture(window, "element", "1"), QPoint())
    request = handler.current_request
    handle = handler._active_voice_session_handle

    assert not canvas.load_project(str(state.path.with_name("missing.json")))
    assert handler.current_request is request and handler.widget.isVisible()
    handle.cancel.assert_not_called()
    assert canvas.load_project(str(state.path))
    assert handler.current_request is None and not handler.widget.isVisible()
    handle.cancel.assert_called_once()
    handler.cleanup_resources()
    handler.deleteLater()


def test_canvas_entrypoint_freezes_before_deferring(host, monkeypatch):
    from screen_selector.selector import main_window as main_module

    monkeypatch.setattr(main_module, "is_simplified_mode", lambda _settings: False)
    monkeypatch.setattr(main_module, "voice_annotation_autostart_enabled", lambda _settings: True)
    host.window.settings_manager = object()
    pending = []
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda _delay, callback: pending.append(callback))
    main_module.MainWindow.on_voice_annotation_requested_on_canvas(host.window, "1")
    host.canvas._project_generation += 1
    host.canvas.elements_map["1"] = element("B")
    pending.pop()()
    assert host.handler.widget is None


def test_selected_kind_is_frozen_even_when_other_kind_has_same_id(host):
    feature = element("feature A")
    host.canvas.features_map["1"] = feature
    host.window.info_panel_controller.current_selected_element_id = None
    host.window.info_panel_controller.current_selected_feature_id = "1"
    host.manager.start_voice_annotation()
    assert host.handler.current_request.target.kind == "feature"
    assert host.handler.current_request.target.objects == (feature,)


def test_cancel_dispatch_keeps_admission_closed_until_original_reset_finishes(host):
    target = VoiceAnnotationTarget.capture(host.window, "element", "1")
    host.handler.start_annotation(target, QPoint())
    original = host.handler._active_voice_session_handle
    original.cancel.side_effect = lambda: host.handler.start_annotation(target, QPoint())
    host.handler.reset_session_state()
    assert host.handler.current_request is None
    assert host.handler._active_voice_session_handle is None
    original.cancel.assert_called_once()
    host.handler.start_annotation(target, QPoint())
    assert host.handler.widget.isVisible()


@pytest.mark.parametrize("outer_kind", [Kind.ANNOTATION, Kind.AGENT_TASK, Kind.TEXT_INPUT])
def test_clearing_completed_a_cannot_overwrite_reentrant_c_with_outer_b(host, outer_kind):
    host.canvas.elements_map["2"] = SimpleNamespace(id="2", description_human="B", image_series=[])
    host.canvas.elements_map["3"] = SimpleNamespace(id="3", description_human="C", image_series=[])
    target_a = VoiceAnnotationTarget.capture(host.window, "element", "1")
    target_b = VoiceAnnotationTarget.capture(host.window, "element", "2")
    target_c = VoiceAnnotationTarget.capture(host.window, "element", "3")
    host.handler.start_annotation(target_a, QPoint())
    host.handler.widget.voice_session_terminal.emit(terminal(host.handler._active_voice_session_handle))
    assert host.handler._active_voice_session_handle is None
    host.handler.annotation_cancelled.connect(lambda _old: host.handler.start_annotation(target_c, QPoint()))

    if outer_kind is Kind.ANNOTATION:
        host.handler.start_annotation(target_b, QPoint())
    elif outer_kind is Kind.AGENT_TASK:
        host.handler.start_agent_task(QPoint(), request=VoiceRequest.create(host.window, outer_kind))
    else:
        assert not host.handler.start_text_input(QPoint(), request=VoiceRequest.create(host.window, outer_kind))

    assert host.handler.current_request.target is target_c
    assert len(host.handler.widget.handles) == 2
    assert host.handler.finalize_annotation()
    host.handler.widget.voice_session_terminal.emit(terminal(host.handler._active_voice_session_handle, "recorded for C"))
    assert host.canvas.elements_map["3"].description_human == "recorded for C"
    assert host.canvas.elements_map["2"].description_human == "B"


def test_activity_callback_revocation_cannot_touch_reentrant_c_editor(host):
    original = VoiceAnnotationTarget.capture(host.window, "element", "1")
    host.canvas.elements_map["3"] = SimpleNamespace(id="3", description_human="C editor", image_series=[])
    target_c = VoiceAnnotationTarget.capture(host.window, "element", "3")
    first = True

    def replace(active):
        nonlocal first
        if active and first:
            first = False
            host.handler.reset_session_state()
            host.handler.start_annotation(target_c, QPoint())

    host.handler.editor_activity_changed.connect(replace)
    host.handler.start_annotation(original, QPoint())
    assert host.handler.current_request.target is target_c
    assert len(host.handler.widget.handles) == 1
    assert host.handler.widget.text == "C editor"


def test_actual_widget_reset_activity_cannot_adopt_original_physical_handle(host, monkeypatch, qtbot):
    from tests.test_voice_mode_rotation import _Runtime, _Settings
    from voice_control.voice_annotation_widget import VoiceAnnotationWidget
    from voice_control.session import VoiceSessionState

    settings = _Settings()
    runtime = _Runtime(settings)
    host.handler.settings_manager, host.handler.voice_session_runtime = settings, runtime
    monkeypatch.setattr(adapter, "FullVoiceAnnotationWidget", VoiceAnnotationWidget)
    host.canvas.elements_map["3"] = SimpleNamespace(id="3", description_human="C", image_series=[])
    a = VoiceAnnotationTarget.capture(host.window, "element", "1")
    c = VoiceAnnotationTarget.capture(host.window, "element", "3")
    host.handler.start_annotation(a, QPoint())
    original = host.handler._active_voice_session_handle
    foreign = SimpleNamespace(session_id=original.session_id,
        request=SimpleNamespace(consumer_request_id="different-consumer"))
    host.handler.widget._on_session_runtime_event(terminal(foreign, "foreign presenter text"))
    assert host.handler.widget.get_annotation_text() == "A"
    original.cancel = Mock(return_value=True)  # Cancellation requested; native A has not drained.
    host.handler.editor_activity_changed.connect(
        lambda active: None if active else host.handler.start_annotation(c, QPoint()))
    host.handler.reset_session_state()
    assert host.handler.current_request is None and len(runtime.handles) == 1
    assert host.handler.widget.start_voice_session(consumer_request_id="different-consumer") is None
    assert host.handler.widget.start_voice_session(
        consumer_request_id=original.request.consumer_request_id) is original
    original.cancel.assert_called_once()
    host.handler.widget.voice_session_terminal.emit(terminal(original, "recorded for A"))
    assert host.canvas.elements_map["3"].description_human == "C"
    assert host.item.description_human == "A"
    assert host.handler.current_request is None
    original.state = VoiceSessionState.CANCELLED
    host.handler.widget._session_event_bridge.unbind()


def test_matched_physical_session_with_foreign_consumer_metadata_is_rejected(host):
    target = VoiceAnnotationTarget.capture(host.window, "element", "1")
    host.handler.start_annotation(target, QPoint())
    handle = host.handler._active_voice_session_handle
    host.handler.finalize_annotation()
    wrong = SimpleNamespace(session_id=handle.session_id,
        request=SimpleNamespace(consumer_request_id="another-request"))
    host.handler.widget.voice_session_terminal.emit(terminal(wrong, "wrong result"))
    assert host.item.description_human == "A" and host.handler.current_request is not None
    host.handler.widget.voice_session_terminal.emit(terminal(handle, "correct result"))
    assert host.item.description_human == "correct result"


@pytest.mark.parametrize("missing_request", [False, True])
def test_foreign_or_missing_native_request_cannot_be_adopted_or_cancelled(host, missing_request):
    widget = host.handler._ensure_widget()
    foreign = SimpleNamespace(session_id="existing-foreign", cancel=Mock())
    if not missing_request:
        foreign.request = SimpleNamespace(consumer_request_id="another-request")

    def start(**_kwargs):
        widget.voice_session_started.emit(foreign)
        return foreign

    widget.start_voice_session = start
    host.handler.start_annotation(VoiceAnnotationTarget.capture(host.window, "element", "1"), QPoint())
    assert host.handler.current_request is None and host.handler._active_voice_session_handle is None
    foreign.cancel.assert_not_called()


def test_cv_run_initial_note_uses_captured_entries_and_replacement_is_stale(host):
    entries = [SimpleNamespace(cv_run_id="run1", cv_metadata={}),
               SimpleNamespace(cv_run_id="run1", cv_metadata={"run_human_note": "  existing CV note  "})]
    host.item.image_series = entries
    target = VoiceAnnotationTarget.capture(host.window, "cv_run", "run1")
    host.handler.start_annotation(target, QPoint())
    assert host.handler.widget.text == "existing CV note"
    host.item.image_series[1] = SimpleNamespace(cv_run_id="run1", cv_metadata={"human_note": "replacement"})
    assert not target.is_current(host.window)
    assert target.description == "existing CV note"


def test_postaccept_observer_current_b_request_survives_load_publication(qtbot, monkeypatch, tmp_path):
    from tests.test_selector_canvas_project_load import saved_project

    state = saved_project.__wrapped__(qtbot, monkeypatch, tmp_path)
    canvas, window = state.reader, state.reader_window
    window.canvas_controller = canvas
    monkeypatch.setattr(adapter, "FullVoiceAnnotationWidget", Widget)
    monkeypatch.setattr(adapter.WidgetPositioningHelper, "compute_safe_local_pos", lambda pos, *_args: pos)
    handler = adapter.VoiceAnnotationHandler(window, SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True))
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref, manager.voice_annotation_handler = window, handler
    manager._text_dictation_request = None
    canvas.main_window_logic.ui_manager = manager
    observed = []

    def accepted_observer(_snapshot):
        request = VoiceRequest.create(window, Kind.AGENT_TASK, consumer_context=object())
        handler.start_agent_task(QPoint(), request=request)
        observed.append((request, handler._active_voice_session_handle))

    monkeypatch.setattr(canvas.data_manager, "_apply_timeline_selection_snapshot", accepted_observer)
    assert canvas.load_project(str(state.path))
    request, handle = observed.pop()
    assert handler.current_request is request and handler.widget.isVisible()
    handle.cancel.assert_not_called()
    handler.cleanup_resources()
    handler.deleteLater()
