from types import SimpleNamespace

from tests.selector_voice_support import add_voice_target, annotation_delivery, install_voice_project
from screen_selector.selector.integrations.voice.target_authority import (
    VoiceAnnotationSessionKind, VoiceDelivery, VoiceRequest,
)

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QTextEdit

from screen_selector.selector.ui.shell import ui_manager as ui_manager_mod
from screen_selector.selector.ui.shell.ui_manager import UIManager
from screen_selector.selector.application.annotation_requirement_policy import (
    TARGET_KIND_EDGE,
)
from screen_selector.selector.application.annotation_targets import (
    encode_annotation_target_ref,
)


class _DummyVoiceAnnotationHandler:
    def __init__(
        self,
        *,
        visible: bool,
        busy: bool,
        target_id: str = "0",
        active_age_ms: int | None = None,
    ):
        self._visible = visible
        self._busy = busy
        self._target_id = target_id
        self._active_age_ms = active_age_ms
        self.finalize_calls = 0
        self.reset_calls = []

    def is_widget_visible(self) -> bool:
        return self._visible

    def has_active_session(self) -> bool:
        return self._busy

    def get_target_element_id(self) -> str:
        return self._target_id

    def force_finalize_annotation(self) -> bool:
        self.finalize_calls += 1
        return True

    def active_session_age_ms(self) -> int | None:
        return self._active_age_ms

    def reset_session_state(self, *, reason: str = "") -> None:
        self.reset_calls.append(reason)
        self._busy = False


def test_auto_finalize_if_pending_waits_for_hidden_recognition():
    manager = UIManager.__new__(UIManager)
    manager.voice_annotation_handler = _DummyVoiceAnnotationHandler(
        visible=False, busy=True, target_id="7", active_age_ms=200
    )

    assert manager.auto_finalize_if_pending() is True
    assert manager.voice_annotation_handler.finalize_calls == 0
    assert manager.voice_annotation_handler.reset_calls == []


def test_cancelled_cv_editor_waits_for_physical_voice_lease_before_main():
    manager = UIManager.__new__(UIManager)
    service = SimpleNamespace(active_session_id="cancelled-cv-draining")
    manager.main_window_ref = SimpleNamespace(voice_session_runtime=SimpleNamespace(service=service))
    manager.voice_annotation_handler = _DummyVoiceAnnotationHandler(
        visible=False, busy=False, target_id="", active_age_ms=None)
    assert manager.auto_finalize_if_pending() is True
    assert manager.voice_annotation_handler.finalize_calls == 0
    service.active_session_id = None
    assert manager.auto_finalize_if_pending() is False


def test_auto_finalize_if_pending_resets_stale_hidden_recognition(monkeypatch):
    warnings = []
    statuses = []
    monkeypatch.setattr(
        ui_manager_mod.notifications,
        "warning",
        lambda *args: warnings.append(args),
    )
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        update_status_bar=lambda message: statuses.append(message)
    )
    manager.voice_annotation_handler = _DummyVoiceAnnotationHandler(
        visible=False,
        busy=True,
        target_id="7",
        active_age_ms=ui_manager_mod.HIDDEN_VOICE_RECOGNITION_STALE_MS + 1,
    )

    assert manager.auto_finalize_if_pending() is False
    assert manager.voice_annotation_handler.finalize_calls == 0
    assert len(manager.voice_annotation_handler.reset_calls) == 1
    assert "stale_hidden_recognition" in manager.voice_annotation_handler.reset_calls[0]
    assert statuses == [
        "Голосовое распознавание зависло и было сброшено. Запустите аннотацию заново."
    ]
    assert len(warnings) == 1


def test_auto_finalize_if_pending_finalizes_visible_widget():
    manager = UIManager.__new__(UIManager)
    manager.voice_annotation_handler = _DummyVoiceAnnotationHandler(
        visible=True, busy=True, target_id="8"
    )

    assert manager.auto_finalize_if_pending() is True
    assert manager.voice_annotation_handler.finalize_calls == 1


def test_voice_editor_activity_uses_magnifier_toggle_without_persisting():
    toggles = []
    manager = UIManager.__new__(UIManager)
    manager._restore_magnifier_after_voice = False
    manager.is_magnifier_visible = lambda: True
    manager.toggle_magnifier = (
        lambda checked, *, persist=True: toggles.append((checked, persist))
    )

    manager._on_voice_editor_activity_changed(True)
    manager._on_voice_editor_activity_changed(False)

    assert toggles == [(False, False), (True, False)]
    assert manager._restore_magnifier_after_voice is False

    toggles.clear()
    manager.is_magnifier_visible = lambda: False
    manager._on_voice_editor_activity_changed(True)
    manager._on_voice_editor_activity_changed(False)

    assert toggles == []


def test_modal_magnifier_suspension_is_nested_and_non_persistent():
    toggles = []
    manager = UIManager.__new__(UIManager)
    manager._magnifier_modal_suspension_depth = 0
    manager._restore_magnifier_after_modal = False
    manager.is_magnifier_visible = lambda: True
    manager.toggle_magnifier = (
        lambda checked, *, persist=True: toggles.append((checked, persist))
    )

    manager.suspend_magnifier_for_modal()
    manager.suspend_magnifier_for_modal()
    manager.resume_magnifier_after_modal()

    assert toggles == [(False, False)]

    manager.resume_magnifier_after_modal()

    assert toggles == [(False, False), (True, False)]


def test_reset_voice_annotation_state_delegates_to_handler():
    calls = []
    manager = UIManager.__new__(UIManager)
    manager.voice_annotation_handler = SimpleNamespace(
        current_session_kind=lambda: "annotation",
        reset_session_state=lambda **kwargs: calls.append(kwargs)
    )

    manager.reset_voice_annotation_state(reason="new_project")

    assert calls == [{"reason": "new_project"}]


def test_voice_annotation_update_uses_main_window_translation_bridge():
    updated = []
    statuses = []

    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        tr=lambda text: text,
        info_panel_controller=SimpleNamespace(
            update_element_main_annotation=lambda eid, text: updated.append((eid, text))
        ),
        update_status_bar=lambda message: statuses.append(message),
    )

    install_voice_project(manager.main_window_ref)
    add_voice_target(manager.main_window_ref, "12")
    manager._on_voice_annotation_handler_updated(annotation_delivery(manager.main_window_ref, "12", "hello"))

    assert updated == [("12", "hello")]
    assert statuses == ["Голосовая аннотация добавлена к цели 12."]


def test_voice_annotation_update_dispatches_semantic_router_after_save():
    updated = []
    dispatched = []

    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        tr=lambda text: text,
        info_panel_controller=SimpleNamespace(
            update_element_main_annotation=lambda eid, text: updated.append((eid, text))
        ),
        semantic_command_router=SimpleNamespace(
            accept_voice_annotation=lambda target_id, text: dispatched.append(
                (target_id, text)
            )
        ),
        update_status_bar=lambda _message: None,
    )

    install_voice_project(manager.main_window_ref)
    add_voice_target(manager.main_window_ref, "12")
    manager._on_voice_annotation_handler_updated(annotation_delivery(
        manager.main_window_ref, "12", "Это область выделения элементов",
    ))

    assert updated == [("12", "Это область выделения элементов")]
    assert dispatched == [(encode_annotation_target_ref("element", "12"), "Это область выделения элементов")]


def test_start_agent_voice_task_uses_voice_handler_command_mode(monkeypatch):
    from ui_common import agent_ui_hooks as hooks_module
    context = object()
    monkeypatch.setattr(hooks_module, "agent_ui_hooks", lambda: SimpleNamespace(
        prepare_selector_voice_task=lambda _window: context,
    ))
    started = []
    statuses = []
    monkeypatch.setattr(ui_manager_mod.QCursor, "pos", lambda: QPoint(3, 4))

    manager = UIManager.__new__(UIManager)
    manager.auto_finalize_if_pending = lambda: False
    manager.voice_annotation_handler = SimpleNamespace(
        current_session_kind=lambda: "",
        start_agent_task=lambda pos, *, request, host_widget=None: not started.append((pos, request)),
    )
    manager.main_window_ref = SimpleNamespace(
        update_status_bar=lambda message: statuses.append(message)
    )

    install_voice_project(manager.main_window_ref)
    manager.start_agent_voice_task()

    assert len(started) == 1
    assert started[0][0] == QPoint(3, 4)
    assert statuses == ["Запись голосовой команды..."]
    assert started[0][1].consumer_context is context

    manager.voice_annotation_handler.start_agent_task = lambda pos, *, request, host_widget=None: False
    manager.start_agent_voice_task()
    assert len(statuses) == 1  # nothing is recorded, so nothing is said about it


def test_generic_voice_text_is_correlated_back_to_the_requested_editor(
    qtbot,
    monkeypatch,
):
    started = []
    editor = QTextEdit()
    qtbot.addWidget(editor)
    editor.setPlainText("Existing dataset description")
    monkeypatch.setattr(ui_manager_mod.QCursor, "pos", lambda: QPoint(7, 9))

    manager = UIManager.__new__(UIManager)
    manager._text_dictation_request = None
    manager.main_window_ref = install_voice_project(SimpleNamespace())
    manager.auto_finalize_if_pending = lambda: False
    manager.voice_annotation_handler = SimpleNamespace(
        start_text_input=lambda pos, **kwargs: started.append((pos, kwargs)) or True
    )

    assert manager.start_text_dictation_for_editor(editor)
    second_editor = QTextEdit()
    qtbot.addWidget(second_editor)
    assert not manager.start_text_dictation_for_editor(second_editor)
    request = manager._text_dictation_request
    assert started == [
        (
            QPoint(7, 9),
            {
                "request": request,
                "initial_text": "Existing dataset description",
                "host_widget": editor,
            },
        )
    ]

    manager._on_text_dictation_ready(VoiceDelivery(request, "Dictated description"))

    assert editor.toPlainText() == "Dictated description"
    assert manager._text_dictation_request is None


def test_agent_voice_task_ready_goes_to_the_shared_agent_draft(monkeypatch):
    from ui_common import agent_ui_hooks as hooks_module
    dispatched = []
    context = object()
    monkeypatch.setattr(hooks_module, "agent_ui_hooks", lambda: SimpleNamespace(
        stage_selector_voice_task=lambda window, text, **kwargs: dispatched.append((window, text, kwargs)),
    ))
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        semantic_command_router=SimpleNamespace(
            accept_voice_text_command=lambda text: dispatched.append(("voice", text))
        )
    )

    install_voice_project(manager.main_window_ref)
    request = VoiceRequest.create(manager.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK,
                                  consumer_context=context)
    manager._on_agent_voice_task_ready(VoiceDelivery(
        request, "Сделай текущий выбранный элемент дочерним предыдущему"
    ))

    assert dispatched == [
        (manager.main_window_ref, "Сделай текущий выбранный элемент дочерним предыдущему", {"voice_context": context, "send": False})
    ]


def test_agent_voice_task_ready_reports_missing_voice_entrypoint(monkeypatch):
    warnings = []
    statuses = []
    monkeypatch.setattr(
        ui_manager_mod.notifications,
        "warning",
        lambda *args: warnings.append(args),
    )
    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        semantic_command_router=SimpleNamespace(
            accept_manual_text_command=lambda _text: None
        ),
        update_status_bar=lambda message: statuses.append(message),
    )

    install_voice_project(manager.main_window_ref)
    request = VoiceRequest.create(manager.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK)
    manager._on_agent_voice_task_ready(VoiceDelivery(request, "Это область выделения"))

    assert statuses == [
        (
            "agent.voice_dispatch_failed: agent.voice_session_context_missing"
        )
    ]
    assert len(warnings) == 1
    assert warnings[0][1] == "Голосовая команда"
    assert "Это область выделения" in warnings[0][2]


def test_voice_annotation_update_routes_feature_match_description():
    updated = []
    statuses = []

    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        tr=lambda text: text,
        canvas_controller=SimpleNamespace(
            feature_matches_map={"match_7": object()},
            features_map={},
        ),
        info_panel_controller=SimpleNamespace(
            update_feature_match_description=lambda match_id, text: updated.append(
                (match_id, text)
            )
        ),
        update_status_bar=lambda message: statuses.append(message),
    )

    install_voice_project(manager.main_window_ref)
    manager._on_voice_annotation_handler_updated(annotation_delivery(
        manager.main_window_ref, "match_7", "hello", kind="feature_match"))

    assert updated == [("match_7", "hello")]
    assert statuses == ["Голосовая аннотация добавлена к цели match_7."]


def test_voice_annotation_update_routes_image_series_annotation():
    updated = []

    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        tr=lambda text: text,
        canvas_controller=SimpleNamespace(
            feature_matches_map={},
            features_map={},
        ),
        info_panel_controller=SimpleNamespace(
            is_image_series_annotation_target_id=lambda target_id: target_id
            == "imgseries_el_1_abc",
            update_annotation_target=lambda target_id, text: (
                updated.append((target_id, text))
                or True
            ),
        ),
        update_status_bar=lambda _message: None,
    )

    install_voice_project(manager.main_window_ref)
    add_voice_target(manager.main_window_ref, "imgseries_el_1_abc", kind="image_series_entry")
    manager._on_voice_annotation_handler_updated(annotation_delivery(
        manager.main_window_ref, "imgseries_el_1_abc", "hello", kind="image_series_entry"))

    assert updated == [(encode_annotation_target_ref("image_series_entry", "imgseries_el_1_abc"), "hello")]


def test_voice_annotation_update_routes_typed_annotation_target():
    updated = []
    target_id = encode_annotation_target_ref(TARGET_KIND_EDGE, "edge_1")

    manager = UIManager.__new__(UIManager)
    manager.main_window_ref = SimpleNamespace(
        tr=lambda text: text,
        canvas_controller=SimpleNamespace(
            feature_matches_map={},
            features_map={},
        ),
        info_panel_controller=SimpleNamespace(
            update_annotation_target=lambda target_ref, text: (
                updated.append((target_ref, text))
                or True
            )
        ),
        update_status_bar=lambda _message: None,
    )

    install_voice_project(manager.main_window_ref)
    add_voice_target(manager.main_window_ref, "edge_1", kind="edge")
    manager._on_voice_annotation_handler_updated(annotation_delivery(
        manager.main_window_ref, "edge_1", "edge note", kind="edge"))

    assert updated == [(target_id, "edge note")]


def test_proceed_with_new_annotation_resolves_match_target(monkeypatch):
    started = []
    monkeypatch.setattr(ui_manager_mod.QCursor, "pos", lambda: QPoint(0, 0))

    manager = UIManager.__new__(UIManager)
    manager.auto_finalize_if_pending = lambda: False
    manager.voice_annotation_handler = SimpleNamespace(
        start_annotation=lambda target, _pos: started.append(target)
    )
    manager.main_window_ref = SimpleNamespace(
        info_panel_controller=SimpleNamespace(
            current_selected_match_id="match_5",
            current_selected_element_id=None,
            current_selected_feature_id=None,
        ),
        selection_manager=SimpleNamespace(get_element_by_id=lambda _target_id: None),
        canvas_controller=SimpleNamespace(
            feature_matches_map={"match_5": SimpleNamespace(id="match_5")},
            features_map={},
        ),
    )

    install_voice_project(manager.main_window_ref)
    manager.start_voice_annotation()

    assert [target.target_id for target in started] == ["match_5"]


def test_proceed_with_new_annotation_resolves_image_series_target(monkeypatch):
    started = []
    target = SimpleNamespace(id="imgseries_el_1_abc", description_human="old")
    monkeypatch.setattr(ui_manager_mod.QCursor, "pos", lambda: QPoint(0, 0))

    manager = UIManager.__new__(UIManager)
    manager.auto_finalize_if_pending = lambda: False
    manager.voice_annotation_handler = SimpleNamespace(
        start_annotation=lambda resolved_target, _pos: started.append(resolved_target)
    )
    manager.main_window_ref = SimpleNamespace(
        info_panel_controller=SimpleNamespace(
            current_selected_match_id=None,
            current_selected_element_id=None,
            current_selected_feature_id=None,
            resolve_annotation_target=lambda target_id: target
            if target_id == target.id
            else None,
        ),
        selection_manager=SimpleNamespace(get_element_by_id=lambda _target_id: None),
        canvas_controller=SimpleNamespace(
            feature_matches_map={},
            features_map={},
        ),
    )

    install_voice_project(manager.main_window_ref)
    frozen = add_voice_target(manager.main_window_ref, target.id, kind="image_series_entry")
    manager.start_voice_annotation(target.id)

    assert len(started) == 1
    assert started[0].objects == frozen.objects
    assert started[0].kind == "image_series_entry"


def test_proceed_with_new_annotation_resolves_typed_target(monkeypatch):
    started = []
    target_id = encode_annotation_target_ref(TARGET_KIND_EDGE, "edge_1")
    target = SimpleNamespace(id=target_id, description_human="old edge note")
    monkeypatch.setattr(ui_manager_mod.QCursor, "pos", lambda: QPoint(0, 0))

    manager = UIManager.__new__(UIManager)
    manager.auto_finalize_if_pending = lambda: False
    manager.voice_annotation_handler = SimpleNamespace(
        start_annotation=lambda resolved_target, _pos: started.append(resolved_target)
    )
    manager.main_window_ref = SimpleNamespace(
        info_panel_controller=SimpleNamespace(
            current_selected_match_id=None,
            current_selected_element_id=None,
            current_selected_feature_id=None,
            resolve_annotation_target=lambda requested_id: target
            if requested_id == target_id
            else None,
        ),
        selection_manager=SimpleNamespace(get_element_by_id=lambda _target_id: None),
        canvas_controller=SimpleNamespace(
            feature_matches_map={},
            features_map={},
        ),
    )

    install_voice_project(manager.main_window_ref)
    frozen = add_voice_target(manager.main_window_ref, "edge_1", kind="edge")
    manager.start_voice_annotation(target_id)

    assert len(started) == 1
    assert started[0].objects == frozen.objects
    assert started[0].kind == "edge"
