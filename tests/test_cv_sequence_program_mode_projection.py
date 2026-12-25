from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.sequences.authoring_recipe import build_sequence_authoring_state
from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from tests.test_cv_sequence_workspace_ui import _workspace
from tests.test_cv_sequence_workspace_ui import _readiness_text
from tests.test_program_mode_projection import composed


CAMERA = "uav_sparse_stabilization_opencv"
FLOW = "screph.opencv.optical_flow_farneback.v1"


def _authored_state(handoff, *, revision=7):
    return build_sequence_authoring_state(
        handoff.request, handoff.input_snapshot,
        authoring_revision=revision, parameter_revision=4,
        params={"max_corners": 73, "quality_level": 0.07},
        capability_plan={"ready": True, "issue_codes": ()},
        execution_scope="offline_range", gap_policy="reset", direction="forward",
        stride=1, processing_scale=1.0, pre_roll_frames=0, post_roll_frames=0,
        live_drop_policy="reject",
    )


def _composed_sequence(qtbot, monkeypatch):
    settings, owner, service, _calls = composed(monkeypatch)
    registry = build_temporal_provider_registry("general")
    widget, activated = _workspace(qtbot, descriptors=registry.descriptors())
    owner.sequence_workspace = widget
    owner.temporal_provider_registry = registry
    widget._view_model._provider_descriptors = lambda: owner.temporal_provider_registry.descriptors()

    def refresh_catalog(panel, *, context):
        owner.temporal_provider_registry = build_temporal_provider_registry(settings.values[CV_APP_MODE_KEY])
        return ()

    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        refresh_catalog,
    )
    # Exercise the initial same-mode projection through the real root port.
    assert service.transition("general").ok
    model = widget._view_model
    model.select_provider(CAMERA)
    widget._snapshot = model.snapshot()
    widget._render(widget._snapshot)
    adapter = widget._authoring_adapter
    adapter.open_in_cv(widget._snapshot.context, model.selected_method)
    state = _authored_state(activated[-1])
    adapter.accept_authoring_state(state)
    widget.accept_authoring_state(state)
    return owner, service, widget, state


def _rows(widget):
    return [widget.method_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(widget.method_list.count())]


def test_mode_transaction_refreshes_sequence_and_preserves_authored_camera(qtbot, monkeypatch):
    owner, service, widget, state = _composed_sequence(qtbot, monkeypatch)
    for mode in ("gui_automation", "industrial", "uav", "general"):
        result = service.transition(mode)
        assert result.ok
        model = widget._view_model
        card = model.selected_method
        assert widget._snapshot.selected_provider_id == CAMERA
        assert widget.method_list.currentItem().data(Qt.ItemDataRole.UserRole) == CAMERA
        assert CAMERA in _rows(widget)
        assert card.available == (mode in {"general", "uav"})
        assert card.authoring_revision == state.authoring_revision
        assert card.parameter_revision == state.parameter_revision
        assert card.recipe_digest == state.recipe_digest
        assert widget._authoring_adapter.current_authoring_state == state
        assert widget.program_mode_projection_revision == result.projection_revision
        producer_ids = {item.provider_id for item in model.method_catalog()}
        if mode in {"gui_automation", "industrial"}:
            assert CAMERA not in producer_ids
            assert card.unavailable_reason
            assert not card.capability_ready
            assert not widget.run_button.isEnabled()
            checklist = _readiness_text(widget)
            assert "Параметры сохранены" in checklist
            assert "Требуется настройка" not in checklist
            assert "Настройки операции не готовы" not in checklist
            assert not any(item.action_hint == "configure_method" for item in widget.readiness_checklist.items)
            assert "sequence_provider_unavailable_in_program_mode" not in widget.status_label.text()
            assert "Настройка CV пока не готова" not in widget.status_label.text()
            ready, issues = widget._authoring_adapter.execution_readiness(widget._snapshot.context, card)
            assert not ready and "sequence_provider_unavailable_in_program_mode" in issues
            # Direct preparation must fail before reaching the execution builder.
            with pytest.raises(RuntimeError, match="sequence_provider_unavailable_in_program_mode"):
                widget._authoring_adapter.prepare_execution_request(
                    SimpleNamespace(), context=widget._snapshot.context, method=card,
                )
        else:
            assert CAMERA in producer_ids
            assert card.capability_ready


def test_late_failure_rolls_back_sequence_selection_and_authored_state(qtbot, monkeypatch):
    owner, service, widget, state = _composed_sequence(qtbot, monkeypatch)
    observations = []

    def late_failure(**context):
        observations.append((context["program_mode"], widget._view_model.selected_method.available))
        if context["program_mode"] == "gui_automation":
            raise RuntimeError("late_learning_failure")

    owner.learning_workspace.refresh_program_mode_context = late_failure
    revision = service.projection_revision
    result = service.transition("gui_automation")
    assert result.status == "failed_rolled_back"
    assert observations == [("gui_automation", False), ("general", True)]
    assert widget._snapshot.selected_provider_id == CAMERA
    assert widget.method_list.currentItem().data(Qt.ItemDataRole.UserRole) == CAMERA
    assert widget._view_model.selected_method.available
    assert widget._view_model.selected_method.recipe_digest == state.recipe_digest
    assert widget._authoring_adapter.current_authoring_state == state
    assert widget.program_mode_projection_revision == revision


def test_retained_subject_accepts_late_authoring_but_stays_blocked(qtbot, monkeypatch):
    _owner, service, widget, state = _composed_sequence(qtbot, monkeypatch)
    assert service.transition("gui_automation").ok
    updated = _authored_state(widget._authoring_adapter._active_handoff, revision=8)
    widget.accept_authoring_state(updated)
    assert not widget._view_model.selected_method.capability_ready
    assert widget._view_model.selected_method.authoring_revision == 8
    # An explicit new choice removes the retained row from the visible producer list.
    widget._view_model.select_provider(FLOW)
    widget._snapshot = widget._view_model.snapshot()
    widget._render(widget._snapshot)
    assert CAMERA not in _rows(widget)
    assert service.transition("general").ok
    assert widget._snapshot.selected_provider_id == FLOW


def test_sequence_refresh_exception_is_transaction_failure(qtbot, monkeypatch):
    _owner, service, widget, _state = _composed_sequence(qtbot, monkeypatch)
    read = widget._context_adapter.read_context
    fail_once = True

    def read_context(scope):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise RuntimeError("sequence_context_failure")
        return read(scope)

    monkeypatch.setattr(widget._context_adapter, "read_context", read_context)
    result = service.transition("gui_automation")
    assert result.status == "failed_rolled_back"
    assert "sequence_program_mode_refresh" in result.error
    assert result.rollback_result["ok"]
    assert widget._snapshot.selected_provider_id == CAMERA
    assert widget._view_model.selected_method.available


@pytest.mark.parametrize("source_ready", [True, False])
def test_real_method_click_keeps_highlight_snapshot_and_details_coherent(qtbot, monkeypatch, source_ready):
    registry = build_temporal_provider_registry("general")
    widget, _ = _workspace(qtbot, descriptors=registry.descriptors())
    if not source_ready:
        empty = replace(widget._snapshot.context, source_frame_count=0, scope=None)
        monkeypatch.setattr(widget._context_adapter, "read_context", lambda scope: empty)
        widget.refresh_from_host()
    widget.resize(1080, 780)
    widget.method_list.setFixedHeight(150)
    widget.show()
    qtbot.waitExposed(widget)
    for provider_id in (CAMERA, FLOW):
        item = next(widget.method_list.item(i) for i in range(widget.method_list.count())
                    if widget.method_list.item(i).data(Qt.ItemDataRole.UserRole) == provider_id)
        widget.method_list.scrollToItem(item)
        qtbot.wait(30)
        qtbot.mouseClick(widget.method_list.viewport(), Qt.MouseButton.LeftButton,
                         pos=widget.method_list.visualItemRect(item).center())
        qtbot.wait(50)
        assert widget._snapshot.selected_provider_id == provider_id
        assert widget.method_list.currentItem().data(Qt.ItemDataRole.UserRole) == provider_id
        assert [row.data(Qt.ItemDataRole.UserRole) for row in widget.method_list.selectedItems()] == [provider_id]
        assert widget._view_model.selected_method.display_name in _readiness_text(widget)


def test_unavailable_default_operation_keeps_input_issues_without_configuration_suggestions(qtbot, monkeypatch):
    settings, owner, service, _ = composed(monkeypatch)
    widget, _ = _workspace(qtbot, descriptors=build_temporal_provider_registry("general").descriptors())
    owner.sequence_workspace = widget
    widget._view_model._provider_descriptors = lambda: build_temporal_provider_registry(
        settings.values[CV_APP_MODE_KEY],
    ).descriptors()
    empty = replace(widget._snapshot.context, source_frame_count=0, scope=None)
    monkeypatch.setattr(widget._context_adapter, "read_context", lambda scope: empty)
    widget.refresh_from_host()
    widget._snapshot = widget._view_model.select_provider(CAMERA)
    widget._render(widget._snapshot)

    assert service.transition("gui_automation").ok
    checklist = _readiness_text(widget)
    explanation = "Выбранная операция недоступна в текущем каталоге."
    assert checklist.count(explanation) == 1
    assert widget.status_label.text().count(explanation) == 1
    assert "Параметры сохранены" in checklist
    assert "Требуется настройка" not in checklist
    assert "Настройки операции не готовы" not in checklist
    assert "Диапазон не задан" in checklist
    assert "Входные данные недоступны" in checklist
    assert "sequence_provider_unavailable_in_program_mode" not in widget.status_label.text()
    assert "Настройка CV пока не готова" not in widget.status_label.text()
    assert not any(item.action_hint == "configure_method" for item in widget.readiness_checklist.items)
    assert not widget.run_button.isEnabled()
