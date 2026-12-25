"""Borrowed CV editors isolate trial changes and restore their ordinary draft."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from screen_selector.cv.frame_trials.editor_scope import TrialEditorScope
from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE, UI_MODE_PIPELINE_GRAPH, UI_MODE_SINGLE_METHOD,
    get_current_algo_ui_mode, set_current_algo_ui_mode,
)
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec


class Settings:
    def __init__(self):
        self.values = {"cv.app_mode": "general", "general.simplified_mode": False}
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        return deepcopy(self.values.get(key, default))

    def set_setting(self, key, value):
        self.values[key] = deepcopy(value)
        self.writes.append(key)
        return True

    def get_all_settings(self):
        return deepcopy(self.values)


@pytest.fixture
def trial_editor(qtbot):
    from screen_selector.selector.ui.cv_panel import CVPanel
    from screen_selector.selector.application.cv_delivery_state import CVDeliveryState
    parent = QWidget()
    parent.settings_manager = Settings()
    parent.data_manager = SimpleNamespace(current_project_id="p")
    parent.data_manager.cv_delivery_state = CVDeliveryState(parent)
    parent.canvas_controller = SimpleNamespace(_project_generation=1, selection_subject=None)
    qtbot.addWidget(parent)
    panel = CVPanel(parent)
    qtbot.addWidget(panel)
    panel.apply = lambda **_kwargs: None
    panel.auto_recalculate_result_chk.setChecked(False)
    set_current_algo_ui_mode(panel, UI_MODE_SINGLE_METHOD)
    panel.single_method_box.setCurrentIndex(panel.single_method_box.findData("Edges", MODE_KEY_ROLE))
    panel.method_params_editor.update_params({"threshold1": 40})
    panel.pipeline_editor.set_spec(PipelineSpec(steps=[new_step("canny", {"threshold1": 50})]))
    panel.pipeline_editor.linear_editor._flush_pending_pipeline_save()
    panel.pipeline_editor._flush_pending_method_flow_save()
    notifications = []
    scope = TrialEditorScope(panel, lambda: notifications.append(True))
    original_trials = getattr(panel, "frame_trials", None)
    panel.frame_trials = SimpleNamespace(editor_scope=scope, editable=True, viewing=True,
        is_running=False, selected_result=None, selected_input_qimage=None,
        intercept_context_change=lambda: False)
    yield panel, scope, parent.settings_manager, notifications
    scope.leave()
    panel.frame_trials = original_trials
    panel.close()


def test_trial_single_linear_graph_edits_restore_exact_ordinary_draft(trial_editor):
    panel, scope, settings, notifications = trial_editor
    workspace = panel.pipeline_editor
    ordinary = workspace.capture_draft_state()
    params_owner = panel._method_params_by_mode
    params = deepcopy(params_owner)
    form = panel.method_params_editor.get_params()
    dirty = panel._params_dirty
    full = panel.apply_to_full_image_chk.isChecked()
    ordinary_caption = panel.apply_btn.text()
    scope.enter()
    assert panel.apply_btn.text() == "Пересчитать проверку"
    panel.retranslate_ui()
    assert panel.apply_btn.text() == "Пересчитать проверку"
    writes = len(settings.writes)
    from screen_selector.cv.pipeline.persistence import save_last_preset_name
    save_last_preset_name(panel, "trial-only choice")
    panel.method_params_editor.update_params({"threshold1": 110})
    panel.method_params_editor.set_mode("Color")
    panel.method_params_editor.update_params({"h_min": 17})
    panel.method_params_editor.set_mode("Edges")
    assert panel.method_params_editor.get_params()["threshold1"] == 110
    step_id = workspace.get_spec().steps[0].id
    workspace.linear_editor._on_step_param_changed(step_id, "threshold1", 125)
    workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH)
    graph = workspace.graph_host.get_graph_spec()
    node = next(node for node in graph.nodes if node.node_type == "canny")
    node.params["threshold1"] = 160
    workspace.graph_host.set_graph_spec(graph, record_history=True, history_origin="ui")
    panel.apply_to_full_image_chk.setChecked(not full)
    assert notifications
    assert len(settings.writes) == writes
    assert panel._method_params_by_mode is params_owner
    assert panel._method_params_by_mode == params
    assert panel._params_dirty == dirty
    scope.leave()
    assert not scope.active
    assert serialize_pipeline_spec(workspace.get_spec()) == serialize_pipeline_spec(ordinary["linear"])
    assert serialize_graph_spec(workspace.graph_host.get_graph_spec()) == serialize_graph_spec(ordinary["graph"])
    assert workspace.get_draft_relationship() == ordinary["relationship"]
    assert workspace._graph_dirty == ordinary["graph_dirty"]
    assert workspace.graph_host._history.checkpoint() == ordinary["graph_history"]
    assert serialize_pipeline_spec(workspace.graph_host._pending_pipeline_spec) == serialize_pipeline_spec(ordinary["bound_linear"])
    assert panel.method_params_editor.get_params() == form
    assert panel.apply_to_full_image_chk.isChecked() == full
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert panel.apply_btn.text() == ordinary_caption
    assert len(settings.writes) == writes


def test_trial_exit_does_not_overwrite_a_new_project_draft(trial_editor):
    panel, scope, _settings, _notifications = trial_editor
    scope.enter()
    panel.method_params_editor.update_params({"threshold1": 111})
    panel.mw.canvas_controller._project_generation += 1
    panel._method_params_by_mode = {"general:Edges": {"threshold1": 222}}
    panel.method_params_editor.restore_authored_state({
        **panel.method_params_editor.capture_authored_state(), "params": {"threshold1": 222},
    })
    scope.leave()
    assert panel._method_params_by_mode["general:Edges"]["threshold1"] == 222
    assert panel.method_params_editor.get_params()["threshold1"] == 222


def test_trial_adopt_configuration_is_explicit_and_does_not_run(trial_editor):
    panel, scope, settings, _notifications = trial_editor
    calls = []
    panel.apply = lambda **kwargs: calls.append(kwargs)
    scope.enter()
    panel.method_params_editor.update_params({"threshold1": 119})
    step_id = panel.pipeline_editor.get_spec().steps[0].id
    panel.pipeline_editor.linear_editor._on_step_param_changed(step_id, "threshold1", 129)
    writes = len(settings.writes)
    scope.apply_to_ordinary()
    assert not scope.active
    assert panel.method_params_editor.get_params()["threshold1"] == 119
    assert panel._method_params_by_mode["general:Edges"]["threshold1"] == 119
    assert panel.pipeline_editor.get_spec().steps[0].params["threshold1"] == 129
    assert len(settings.writes) > writes
    assert not calls
    assert panel._params_dirty


def test_pinned_context_navigation_keeps_trial_draft_and_skips_ordinary_hydration(trial_editor, monkeypatch):
    from screen_selector.selector.application.selection_coordinator import SelectionCoordinator
    from screen_selector.shared.selection_context import SelectionContextToken
    panel, scope, settings, _notifications = trial_editor
    source_changes, hydrations = [], []
    panel.frame_trials.pinned = True
    panel.frame_trials.source_changed = lambda: source_changes.append(True)
    panel.frame_trials.intercept_context_change = lambda: (
        source_changes.append(True) or True) if panel.frame_trials.editable else False
    monkeypatch.setattr(panel.context_ports.history, "sync", lambda *_args, **_kwargs: hydrations.append(True))
    scope.enter()
    panel.method_params_editor.update_params({"threshold1": 123})
    writes = len(settings.writes)
    panel.sync_to_selected_element("next-frame")
    panel.on_source_context_changed(None)
    panel.on_timeline_context_changed(None)
    panel.on_selection_context_changed({})
    coordinator = SelectionCoordinator.__new__(SelectionCoordinator)
    coordinator.mw = panel.mw
    panel.mw.cv_panel_widget = panel
    coordinator._is_selection_area = lambda _value: False
    coordinator._sync_cv_panel_to_selection("other-frame")
    assert len(source_changes) == 5
    assert not hydrations
    assert scope.active
    assert panel.method_params_editor.get_params()["threshold1"] == 123
    assert len(settings.writes) == writes
    monkeypatch.setattr(panel, "current_selection_context_token", lambda: SelectionContextToken(source_ref="next-frame"))
    assert not scope.can_restore()
    assert scope.can_restore(allow_source_change=True)
    with pytest.raises(ValueError, match="configuration changed"):
        scope.apply_to_ordinary()
    scope.leave(allow_source_change=True)
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert len(settings.writes) == writes
    panel.frame_trials.editable = False
    panel.sync_to_selected_element("next-frame", refresh_mode_workspaces=False)
    assert len(hydrations) == 1


def test_explicit_pinned_adoption_after_navigation_keeps_settings_without_calculation(trial_editor, monkeypatch, tmp_path):
    import numpy as np
    from screen_selector.cv.frame_trials.controller import FrameTrialsController
    from screen_selector.cv.frame_trials.store import FrameTrialStore
    from screen_selector.shared.selection_context import SelectionContextToken
    panel, scope, _settings, _notifications = trial_editor
    owner = FrameTrialsController(panel, store=FrameTrialStore(tmp_path))
    owner._watch.stop()  # This fixture owns no real Canvas source publication.
    owner._identity = owner._source_identity()
    owner.viewing = True
    owner.editor_scope = scope
    panel.frame_trials = owner
    scope.enter()
    owner.pin_session.active = True
    panel.method_params_editor.update_params({"threshold1": 187})
    monkeypatch.setattr(panel, "current_selection_context_token", lambda: SelectionContextToken(source_ref="other-frame"))
    panel.last_mask = np.ones((2, 3), dtype=np.uint8)
    panel._last_execution_recipe_hash = "ordinary-result-from-before-navigation"
    panel._pipeline_step_previews = [{"id": "old-ordinary-step"}]
    history = list(panel._history_manager._history)
    calls = []
    panel.apply = lambda **kwargs: calls.append(kwargs)
    assert owner.use_configuration()
    assert panel.method_params_editor.get_params()["threshold1"] == 187
    assert not scope.active and not owner.pinned and not calls
    assert panel.last_mask is None
    assert panel._last_execution_recipe_hash == ""
    assert panel._pipeline_step_previews == []
    assert panel._history_manager._history == history
    owner.close()


@pytest.fixture
def subject_trials(trial_editor, monkeypatch, tmp_path):
    from screen_selector.cv.frame_trials.controller import FrameTrialsController
    from screen_selector.cv.frame_trials.store import FrameTrialStore
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    panel, scope, settings, _notifications = trial_editor
    owner = FrameTrialsController(panel, store=FrameTrialStore(tmp_path))
    owner._watch.stop()
    panel.frame_trials = owner
    owner.editor_scope = scope
    elements = {key: SimpleNamespace(uuid_val="uuid-" + key) for key in ("a", "b")}
    panel.mw.selection_manager = SimpleNamespace(get_element_by_id=elements.get)
    panel.mw.canvas_controller.selection_subject = SelectionSubject.element("a")
    source = SimpleNamespace(rect=(10, 20, 100, 80))
    monkeypatch.setattr(owner, "_capture", lambda: setattr(owner, "_input_snapshot", source))
    monkeypatch.setattr(panel.context_ports.input, "capture_full_image", lambda _panel: source)
    publications = []
    monkeypatch.setattr(owner.pin_session, "source_changed", lambda: publications.append(True))
    yield panel, owner, settings, elements, publications
    owner.close()


def test_new_subject_deactivates_trial_and_return_requires_explicit_resume(subject_trials):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    panel, owner, settings, _elements, publications = subject_trials
    owner.set_pinned(True)
    writes = len(settings.writes)
    panel.method_params_editor.update_params({"threshold1": 171})
    workspace = panel.pipeline_editor
    workspace.linear_editor._on_step_param_changed(workspace.get_spec().steps[0].id, "threshold1", 185)
    workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH)
    graph = workspace.graph_host.get_graph_spec()
    next(node for node in graph.nodes if node.node_type == "canny").params["threshold1"] = 193
    workspace.graph_host.set_graph_spec(graph, record_history=True, history_origin="ui")
    owner.pin_session.rects = {"frame-a": (2, 3, 41, 29), "frame-b": (30, 40, 51, 35)}
    owner.pin_session.frame_rects = dict(owner.pin_session.rects)
    owner.pin_session.automatic = False
    owner.pin_session.auto_scope = "all"
    retained = owner.editor_scope.capture_trial()
    assert owner.intercept_context_change()
    assert len(publications) == 2  # Enter and same-subject source navigation.
    panel.mw.canvas_controller.selection_subject = SelectionSubject.element("b")
    assert not owner.intercept_context_change()
    assert not owner.pinned and not owner.editable and not owner.viewing
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    owner.set_pinned(True)
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert owner.pin_session.rects == {}  # A new subject cannot inherit A's rectangles.
    assert owner.pin_session.automatic and owner.pin_session.auto_scope == "current"
    panel.method_params_editor.update_params({"threshold1": 212})
    panel.mw.canvas_controller.selection_subject = SelectionSubject.element("a")
    assert not owner.intercept_context_change()
    assert not owner.pinned and not owner.canvas_roi.active
    owner._check_source()
    assert not owner.pinned  # Returning alone never resumes the mode.
    owner.set_pinned(True)
    assert owner.pinned and owner.editable
    actual = owner.editor_scope.capture_trial()
    assert actual["method_params"] == retained["method_params"]
    assert actual["form"] == retained["form"]
    assert actual["controls"] == retained["controls"]
    assert serialize_pipeline_spec(actual["draft"]["linear"]) == serialize_pipeline_spec(retained["draft"]["linear"])
    assert serialize_graph_spec(actual["draft"]["graph"]) == serialize_graph_spec(retained["draft"]["graph"])
    assert owner.pin_session.rects == {"frame-a": (2, 3, 41, 29), "frame-b": (30, 40, 51, 35)}
    assert owner.pin_session.frame_rects == owner.pin_session.rects
    assert not owner.pin_session.automatic and owner.pin_session.auto_scope == "all"
    assert len(settings.writes) == writes


def test_recreated_subject_and_other_project_cannot_inherit_trial(subject_trials):
    panel, owner, _settings, elements, _publications = subject_trials
    owner.set_pinned(True)
    panel.method_params_editor.update_params({"threshold1": 177})
    owner.set_pinned(False)
    elements["a"].uuid_val = "recreated-a"
    owner.set_pinned(True)
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    panel.method_params_editor.update_params({"threshold1": 188})
    owner.set_pinned(False)
    panel.mw.canvas_controller._project_generation += 1
    owner.set_pinned(True)
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert not owner.session_drafts._drafts


def test_failed_comparison_resume_restores_ordinary_editor(subject_trials, monkeypatch):
    panel, owner, _settings, _elements, _publications = subject_trials
    owner.set_pinned(True)
    panel.method_params_editor.update_params({"threshold1": 179})
    owner.set_pinned(False)
    owner.session_drafts._drafts[owner.session_drafts.active_target]["comparison"] = True
    def unavailable(_enabled):
        raise ValueError("Comparison no longer available")
    monkeypatch.setattr(owner.comparison, "set_enabled", unavailable)
    with pytest.raises(ValueError, match="Comparison no longer available"):
        owner.set_pinned(True)
    assert not owner.pinned and not owner.editable and not owner.viewing
    assert panel.method_params_editor.get_params()["threshold1"] == 40


@pytest.mark.parametrize("return_to_original", [False, True])
def test_saved_read_cannot_reactivate_trial_after_subject_switch(subject_trials, monkeypatch, return_to_original):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    panel, owner, _settings, _elements, _publications = subject_trials
    callbacks, displayed = [], []
    monkeypatch.setattr(panel.context_ports.jobs, "submit", lambda _request, callback: callbacks.append(callback) or True)
    monkeypatch.setattr(owner, "show_frame", lambda index: displayed.append(index))
    assert owner.open_saved("saved-a")
    panel.mw.canvas_controller.selection_subject = SelectionSubject.element("b")
    owner.intercept_context_change()
    if return_to_original:
        panel.mw.canvas_controller.selection_subject = SelectionSubject.element("a")
        owner.intercept_context_change()
    panel.metrics_label.setText("current subject")
    callbacks[0](SimpleNamespace(status=SimpleNamespace(value="succeeded"), error=None,
                                value={"saved": True, "metadata": {"indices": [0]}}))
    assert not displayed and not owner.viewing and not owner.is_running
    assert panel.metrics_label.text() == "current subject"
    assert not owner.run_id


def test_late_batch_error_cannot_overwrite_new_subject_metrics(subject_trials):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    panel, owner, _settings, _elements, _publications = subject_trials
    owner.set_pinned(True)
    owner.run_id = owner.store.create_run({"indices": [0]})
    owner.manifest = owner.store.inspect_run(owner.run_id)
    owner.is_running = True
    owner._progress_generation = owner.run_id
    panel.mw.canvas_controller.selection_subject = SelectionSubject.element("b")
    assert not owner.intercept_context_change()
    assert not owner._progress_generation
    panel.metrics_label.setText("new subject")
    owner._on_done(SimpleNamespace(status=SimpleNamespace(value="cancelled"), value=None,
                                 error=SimpleNamespace(message="old operation cancelled")))
    assert panel.metrics_label.text() == "new subject"
    assert not owner.viewing and not owner.is_running
