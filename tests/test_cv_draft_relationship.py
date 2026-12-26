from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QMessageBox,
    QSizePolicy,
    QWidget,
)

from screen_selector.cv.pipeline.method_graph_ui.adapters import (
    pipeline_spec_to_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.relationship import (
    DRAFT_RELATIONSHIP_SCHEMA_VERSION,
    DraftRelationship,
    DraftRelationshipState,
    DraftSemanticRelation,
    LinearProjectionSupport,
    classify_draft_relationship,
    establish_equivalent_relationship,
)
from screen_selector.cv.pipeline.method_graph_ui.mutation_service import (
    clone_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.cv.pipeline.mutation_service import clone_pipeline_spec
from screen_selector.cv.app_mode import AppMode


_APP = QApplication.instance() or QApplication([])


class _DummySignal:
    def connect(self, *_args):
        return None


class _SettingsManager:
    def __init__(self, values=None):
        self.values = {"cv.app_mode": "general", **dict(values or {})}
        self.set_calls = []

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if (
            expected_type is not None
            and value is not None
            and not isinstance(value, expected_type)
        ):
            return default
        return value

    def set_setting(self, key, value):
        self.set_calls.append(key)
        self.values[key] = value
        return True


class _WorkspacePanel(QWidget):
    def __init__(self, settings_manager=None):
        super().__init__()
        self.result_ready = _DummySignal()
        self._auto_tune_prompt_mode = "off"
        self._auto_tune_prompt_text = ""
        self._auto_tune_prompt_revision = 0
        self.mw = SimpleNamespace(
            settings_manager=settings_manager or _SettingsManager()
        )


def _linear_canny_pipeline() -> PipelineSpec:
    return PipelineSpec(steps=[new_step("canny")])


def test_restoring_a_bound_graph_does_not_prompt_to_save_but_a_subsequent_edit_does(qtbot):
    from screen_selector.cv.panel.params import has_dirty_params
    from screen_selector.cv.pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace

    panel = _WorkspacePanel()
    qtbot.addWidget(panel)
    workspace = CVMethodFlowWorkspace(panel)
    qtbot.addWidget(workspace)
    panel.last_roi = object()
    panel._params_dirty = False
    requests = []
    panel.request_auto_recalculate_result = requests.append
    panel._restoring_selection_analysis_state = True
    workspace.graph_host.hydrate_graph_spec(
        pipeline_spec_to_graph_spec(_linear_canny_pipeline()),
        mutation_origin="history", mutation_operation="restore_deferred_cv",
    )
    panel._restoring_selection_analysis_state = False
    assert not has_dirty_params(panel)
    assert not requests
    workspace.graph_host.changed.emit()
    assert has_dirty_params(panel)
    assert requests == ["method_graph_changed"]


def test_generated_graph_is_execution_equivalent_to_linear_pipeline():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)

    relationship = classify_draft_relationship(
        linear,
        graph,
    )

    assert relationship.state is DraftRelationshipState.EQUIVALENT
    assert relationship.linearly_exportable is True


def test_program_mode_mismatch_has_explicit_resolution_and_new_draft():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    settings = _SettingsManager()
    panel = _WorkspacePanel(settings)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        workspace.start_method_chain(PipelineSpec(
            cv_mode=AppMode.GENERAL,
            steps=[new_step("canny"), new_step("quality_check")],
        ))
        assert workspace.resolve_draft_mode_btn.isHidden() is True

        settings.values["cv.app_mode"] = "industrial"
        workspace.refresh_program_mode_context()

        assert workspace.resolve_draft_mode_btn.isHidden() is False
        workspace.linear_group.hide()
        workspace.graph_group.show()
        assert workspace.resolve_draft_mode_btn.isHidden() is False
        assert workspace._mode_conversion_missing_steps(AppMode.INDUSTRIAL) == ("quality_check",)

        workspace.replace_drafts_for_program_mode(strategy="new_default")

        linear = workspace.get_spec()
        graph = workspace.get_graph_spec()
        assert linear.cv_mode is AppMode.INDUSTRIAL
        assert graph.cv_mode is AppMode.INDUSTRIAL
        # A fresh processing draft starts empty; operations follow user choices.
        assert linear.steps == []
        assert workspace.resolve_draft_mode_btn.isHidden() is True
    finally:
        workspace.close()
        panel.close()


def test_compatible_linear_draft_can_be_converted_to_program_mode():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    settings = _SettingsManager()
    panel = _WorkspacePanel(settings)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        workspace.start_method_chain(PipelineSpec(
            cv_mode=AppMode.GENERAL,
            steps=[new_step("canny"), new_step("extract_contours")],
        ))
        settings.values["cv.app_mode"] = "gui_automation"

        workspace.replace_drafts_for_program_mode(strategy="convert_linear")

        linear = workspace.get_spec()
        assert linear.cv_mode is AppMode.GUI_AUTOMATION
        assert linear.metadata["converted_from_cv_mode"] == "general"
        assert [step.type for step in linear.steps] == ["canny", "extract_contours"]
        assert workspace.get_graph_spec().cv_mode is AppMode.GUI_AUTOMATION
    finally:
        workspace.close()
        panel.close()


def test_layout_only_graph_edit_remains_execution_equivalent():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    graph.nodes[0].position = (900.0, 700.0)

    relationship = classify_draft_relationship(
        linear,
        graph,
        previous=baseline,
    )

    assert relationship.state is DraftRelationshipState.EQUIVALENT
    assert relationship.graph_layout_local is True
    assert relationship.graph_semantic_local is False


def test_semantic_graph_edit_is_diverged_or_stale_by_authorship():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    baseline_graph = clone_graph_spec(graph)
    canny_node = next(
        node for node in graph.nodes if node.node_type == "canny"
    )
    canny_node.params["threshold1"] = 42

    diverged = classify_draft_relationship(
        linear,
        graph,
        previous=baseline,
    )
    changed_pipeline = clone_pipeline_spec(linear)
    changed_pipeline.steps[0].params["threshold1"] = 91
    stale = classify_draft_relationship(
        changed_pipeline,
        baseline_graph,
        previous=baseline,
    )

    assert diverged.semantic_relation is DraftSemanticRelation.DIVERGED
    assert diverged.linear_projection is LinearProjectionSupport.EXPORTABLE
    assert diverged.projection_matches_current_linear is False
    assert stale.semantic_relation is DraftSemanticRelation.STALE


def test_temporal_graph_is_unsupported_by_linear_representation():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    graph.execution_family = "temporal"

    relationship = classify_draft_relationship(
        linear,
        graph,
        previous=establish_equivalent_relationship(
            linear,
            pipeline_spec_to_graph_spec(linear),
        ),
    )

    assert relationship.state is DraftRelationshipState.UNSUPPORTED
    assert relationship.linearly_exportable is False
    assert relationship.linear_projection is LinearProjectionSupport.UNSUPPORTED
    assert relationship.graph_valid is True
    assert relationship.projection_issues


def test_unsupported_projection_preserves_diverged_semantic_axis():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    graph.execution_family = "temporal"
    canny_node = next(
        node for node in graph.nodes if node.node_type == "canny"
    )
    canny_node.params["threshold1"] = 17

    relationship = classify_draft_relationship(
        linear,
        graph,
        previous=baseline,
    )

    assert relationship.state is DraftRelationshipState.UNSUPPORTED
    assert relationship.semantic_relation is DraftSemanticRelation.DIVERGED
    assert relationship.linear_projection is LinearProjectionSupport.UNSUPPORTED


def test_invalid_graph_is_not_mislabeled_as_unsupported_projection():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    graph.nodes = [
        node for node in graph.nodes if node.node_type != "result_output"
    ]

    relationship = classify_draft_relationship(
        linear,
        graph,
        previous=baseline,
    )

    assert relationship.linear_projection is LinearProjectionSupport.INVALID
    assert relationship.graph_valid is False
    assert relationship.state is DraftRelationshipState.DIVERGED


def test_ui_distinguishes_export_evaluation_failure_from_invalid_graph():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    rendered = []
    workspace = SimpleNamespace(
        _quarantined_graph_artifact=None,
        _draft_relationship=DraftRelationship(
            schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
            semantic_relation=DraftSemanticRelation.STALE,
            linear_projection=LinearProjectionSupport.INVALID,
            linear_semantic_digest="linear",
            graph_semantic_digest="graph",
            graph_layout_digest="layout",
            graph_valid=True,
        ),
        _graph_dirty=False,
        mode_hint=SimpleNamespace(setText=rendered.append),
        tr=lambda text: text,
    )

    CVMethodFlowWorkspace._update_hint(workspace)

    assert rendered == [
        "Linear export evaluation failed. Graph runtime validity is "
        "unchanged; inspect export diagnostics before export."
    ]


def test_semantic_undo_back_to_baseline_restores_equivalent_relation():
    linear = _linear_canny_pipeline()
    baseline_graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, baseline_graph)
    edited_graph = clone_graph_spec(baseline_graph)
    canny_node = next(
        node for node in edited_graph.nodes if node.node_type == "canny"
    )
    canny_node.params["threshold1"] = 23
    edited = classify_draft_relationship(
        linear,
        edited_graph,
        previous=baseline,
    )

    restored = classify_draft_relationship(
        linear,
        clone_graph_spec(baseline_graph),
        previous=edited,
    )

    assert edited.semantic_relation is DraftSemanticRelation.DIVERGED
    assert restored.semantic_relation is DraftSemanticRelation.EQUIVALENT
    assert restored.has_graph_local_edits is False


def test_layout_protection_survives_later_linear_change():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    graph.nodes[0].position = (555.0, 444.0)
    layout_local = classify_draft_relationship(
        linear,
        graph,
        previous=baseline,
    )
    changed_linear = clone_pipeline_spec(linear)
    changed_linear.steps[0].params["threshold1"] = 88

    stale = classify_draft_relationship(
        changed_linear,
        graph,
        previous=layout_local,
    )

    assert stale.semantic_relation is DraftSemanticRelation.STALE
    assert stale.graph_layout_local is True
    assert stale.graph_semantic_local is False


def test_sync_failure_reason_survives_reclassification_until_new_baseline():
    linear = _linear_canny_pipeline()
    graph = pipeline_spec_to_graph_spec(linear)
    baseline = establish_equivalent_relationship(linear, graph)
    changed_linear = clone_pipeline_spec(linear)
    changed_linear.steps[0].params["threshold1"] = 64

    failed = classify_draft_relationship(
        changed_linear,
        graph,
        previous=baseline,
        transition_failure_reason="linear_to_graph_sync_failed",
    )
    reclassified = classify_draft_relationship(
        changed_linear,
        graph,
        previous=failed,
    )
    recovered = establish_equivalent_relationship(
        changed_linear,
        pipeline_spec_to_graph_spec(changed_linear),
    )

    assert failed.semantic_relation is DraftSemanticRelation.STALE
    assert reclassified.transition_failure_reason == (
        "linear_to_graph_sync_failed"
    )
    assert reclassified.semantic_relation is DraftSemanticRelation.STALE
    assert recovered.transition_failure_reason == ""


def test_workspace_protects_layout_when_linear_draft_changes():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    panel = _WorkspacePanel()
    workspace = CVMethodFlowWorkspace(panel)
    try:
        assert not hasattr(workspace, "apply_graph_btn")
        assert workspace.minimumHeight() == workspace.MINIMUM_WORKING_HEIGHT
        assert workspace.maximumHeight() == workspace.MAXIMUM_WORKING_HEIGHT
        assert (
            workspace.linear_group.minimumHeight()
            == workspace.MINIMUM_SECTION_HEIGHT
        )
        assert workspace.linear_group.maximumHeight() == 16777215
        assert (
            workspace.linear_editor.minimumHeight()
            == workspace.MINIMUM_EDITOR_HEIGHT
        )
        assert workspace.linear_editor.maximumHeight() == 16777215
        assert (
            workspace.graph_group.minimumHeight()
            == workspace.MINIMUM_SECTION_HEIGHT
        )
        assert workspace.graph_group.maximumHeight() == 16777215
        assert (
            workspace.graph_host.minimumHeight()
            == workspace.MINIMUM_EDITOR_HEIGHT
        )
        assert workspace.graph_host.maximumHeight() == 16777215
        assert (
            workspace.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.MinimumExpanding
        )
        assert (
            workspace.linear_group.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.MinimumExpanding
        )
        assert (
            workspace.linear_editor.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.MinimumExpanding
        )
        assert (
            workspace.graph_group.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.MinimumExpanding
        )
        assert (
            workspace.graph_host.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.MinimumExpanding
        )
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        panel.resize(1200, 1200)
        panel.show()
        workspace.graph_group.hide()
        workspace.resize(1200, workspace.MINIMUM_WORKING_HEIGHT)
        workspace.show()
        _APP.processEvents()
        compact_linear_height = workspace.linear_group.height()
        compact_linear_editor_height = workspace.linear_editor.height()
        workspace.resize(1200, 1200)
        workspace.layout().invalidate()
        workspace.layout().activate()
        _APP.processEvents()
        assert workspace.linear_group.height() > compact_linear_height
        assert workspace.linear_editor.height() > compact_linear_editor_height

        workspace.linear_group.hide()
        workspace.graph_group.show()
        workspace.resize(1200, workspace.MINIMUM_WORKING_HEIGHT)
        workspace.layout().invalidate()
        workspace.layout().activate()
        _APP.processEvents()
        compact_graph_height = workspace.graph_group.height()
        compact_graph_host_height = workspace.graph_host.height()
        workspace.resize(1200, 1200)
        workspace.layout().invalidate()
        workspace.layout().activate()
        _APP.processEvents()
        assert workspace.graph_group.height() > compact_graph_height
        assert workspace.graph_host.height() > compact_graph_host_height
        workspace.graph_group.hide()
        workspace.linear_group.show()
        assert workspace.graph_stage_gallery_btn.icon().isNull() is False
        assert workspace.graph_stage_gallery_btn.size().width() == 28
        node_id = workspace.get_graph_spec().nodes[0].id

        def _move_node(spec):
            node = next(node for node in spec.nodes if node.id == node_id)
            node.position = (777.0, 333.0)

        workspace.graph_host.mutate_graph_spec(
            _move_node,
            mutation_operation="test.layout_local",
        )
        layout_relationship = workspace.get_draft_relationship()

        candidate = workspace.get_spec()
        if candidate.steps:
            candidate.steps[0].enabled = not candidate.steps[0].enabled
        else:
            candidate.steps.append(new_step("canny"))
        workspace.linear_editor.import_spec(candidate, silent=False)

        stale_relationship = workspace.get_draft_relationship()
        moved = next(
            node
            for node in workspace.get_graph_spec().nodes
            if node.id == node_id
        )
        assert (
            layout_relationship.semantic_relation
            is DraftSemanticRelation.EQUIVALENT
        )
        assert layout_relationship.graph_layout_local is True
        assert stale_relationship.semantic_relation is DraftSemanticRelation.STALE
        assert stale_relationship.graph_layout_local is True
        assert moved.position == (777.0, 333.0)
    finally:
        workspace.close()
        panel.close()


def test_graph_changes_request_shared_auto_recalculation():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    requests = []
    workspace = SimpleNamespace(
        variant_scope=None,
        _syncing_graph=False,
        _panel=SimpleNamespace(request_auto_recalculate_result=requests.append),
        _set_graph_dirty=lambda value: None,
        _schedule_method_flow_save=lambda: None,
    )

    CVMethodFlowWorkspace._on_graph_changed(workspace)

    assert workspace._panel._params_dirty is True
    assert requests == ["method_graph_changed"]


def test_graph_layout_changes_persist_without_running_auto_recalculation():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    dirty = []
    saves = []
    runs = []
    workspace = SimpleNamespace(
        variant_scope=None,
        _syncing_graph=False,
        _panel=SimpleNamespace(request_auto_recalculate_result=lambda *_args: None),
        _set_graph_dirty=dirty.append,
        _schedule_method_flow_save=lambda: saves.append(True),
        run_graph_pipeline=lambda **kwargs: runs.append(kwargs),
    )

    CVMethodFlowWorkspace._on_graph_layout_changed(workspace)

    assert dirty == [True]
    assert saves == [True]
    assert runs == []
    assert not hasattr(workspace._panel, "_params_dirty")


def test_invalid_graph_live_preview_is_blocked_before_panel_apply():
    from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_GRAPH
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(steps=[new_step("extract_contours")])
    )
    contour_node_id = next(
        node.id for node in graph.nodes if node.node_type == "extract_contours"
    )
    graph.edges = [
        edge
        for edge in graph.edges
        if not (
            edge.target_node_id == contour_node_id
            and edge.target_port_key in {"mask", "image"}
        )
    ]
    statuses = []
    selected_modes = []
    apply_calls = []
    workspace = SimpleNamespace(
        graph_host=SimpleNamespace(
            get_graph_spec=lambda: graph,
            set_status_message=statuses.append,
        ),
        _panel=None,
        _set_runtime_mode=lambda mode, *, persist: selected_modes.append(
            (mode, persist)
        ),
        _apply_runtime_mode=lambda *args, **kwargs: apply_calls.append(
            (args, kwargs)
        ),
        tr=lambda text: text,
    )

    CVMethodFlowWorkspace.run_graph_pipeline(
        workspace,
        force_save=False,
        show_warning_dialogs=False,
    )

    assert selected_modes == [(UI_MODE_PIPELINE_GRAPH, True)]
    assert apply_calls == []
    assert statuses and statuses[-1].startswith("Граф пока нельзя запустить:")


def test_workspace_restores_graph_and_relationship_from_one_envelope():
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    settings_manager = _SettingsManager()
    first_panel = _WorkspacePanel(settings_manager)
    first = CVMethodFlowWorkspace(first_panel)
    try:
        node_id = first.get_graph_spec().nodes[0].id

        def _move_node(spec):
            node = next(node for node in spec.nodes if node.id == node_id)
            node.position = (611.0, 422.0)

        first.graph_host.mutate_graph_spec(
            _move_node,
            mutation_operation="test.persist_layout_local",
        )
        first._flush_pending_method_flow_save()
        assert METHOD_FLOW_DRAFT_ENVELOPE_KEY in settings_manager.values
    finally:
        first.close()
        first_panel.close()

    second_panel = _WorkspacePanel(settings_manager)
    second = CVMethodFlowWorkspace(second_panel)
    try:
        restored = next(
            node
            for node in second.get_graph_spec().nodes
            if node.id == node_id
        )
        relationship = second.get_draft_relationship()
        assert restored.position == (611.0, 422.0)
        assert relationship.semantic_relation is DraftSemanticRelation.EQUIVALENT
        assert relationship.graph_layout_local is True
        assert second._graph_dirty is True
    finally:
        second.close()
        second_panel.close()


def test_workspace_debounces_graph_save_and_explicit_mode_flushes_tab():
    from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_GRAPH
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_ACTIVE_TAB_KEY,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    settings_manager = _SettingsManager()
    panel = _WorkspacePanel(settings_manager)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        settings_manager.set_calls.clear()
        workspace._schedule_method_flow_save()
        workspace._schedule_method_flow_save()

        assert settings_manager.set_calls == []

        workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH)

        assert not workspace._method_flow_save_timer.isActive()
        assert settings_manager.set_calls == [
            METHOD_FLOW_DRAFT_ENVELOPE_KEY,
            METHOD_FLOW_ACTIVE_TAB_KEY,
        ]

        settings_manager.set_calls.clear()
        workspace._schedule_method_flow_save()
        workspace.close()
        _APP.processEvents()

        assert settings_manager.set_calls == [
            METHOD_FLOW_DRAFT_ENVELOPE_KEY
        ]
        assert not workspace._method_flow_save_timer.isActive()
    finally:
        workspace.close()
        panel.close()


def test_workspace_close_flushes_pending_linear_and_graph_drafts():
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )
    from screen_selector.cv.pipeline.persistence import PIPELINE_SETTINGS_KEY

    settings_manager = _SettingsManager()
    panel = _WorkspacePanel(settings_manager)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        settings_manager.set_calls.clear()
        workspace.linear_editor._schedule_pipeline_save()
        workspace._schedule_method_flow_save()

        workspace.close()
        _APP.processEvents()

        assert settings_manager.set_calls == [
            PIPELINE_SETTINGS_KEY,
            METHOD_FLOW_DRAFT_ENVELOPE_KEY,
        ]
        assert not workspace.linear_editor._pipeline_save_timer.isActive()
        assert not workspace._method_flow_save_timer.isActive()
    finally:
        workspace.close()
        panel.close()


def test_workspace_failed_graph_save_is_visible_and_retryable():
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    class _ToggleSettings(_SettingsManager):
        fail = True

        def set_setting(self, key, value):
            self.set_calls.append(key)
            if self.fail and key == METHOD_FLOW_DRAFT_ENVELOPE_KEY:
                return False
            self.values[key] = value
            return True

    settings_manager = _ToggleSettings()
    panel = _WorkspacePanel(settings_manager)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        before = serialize_graph_spec(workspace.get_graph_spec())

        outcome = workspace._persist_method_flow_state()

        assert outcome.durable is False
        assert not workspace.graph_save_status_label.isHidden()
        assert not workspace.retry_graph_save_btn.isHidden()
        assert serialize_graph_spec(workspace.get_graph_spec()) == before

        settings_manager.fail = False
        workspace._retry_method_flow_save()

        assert workspace.graph_save_status_label.isHidden()
        assert workspace.retry_graph_save_btn.isHidden()
        assert METHOD_FLOW_DRAFT_ENVELOPE_KEY in settings_manager.values
    finally:
        workspace.close()
        panel.close()


def test_graph_runtime_uses_one_primary_then_auxiliary_write_and_runs_on_failure():
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_ACTIVE_TAB_KEY,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    class _ToggleSettings(_SettingsManager):
        fail = True

        def set_setting(self, key, value):
            self.set_calls.append(key)
            if self.fail and key == METHOD_FLOW_DRAFT_ENVELOPE_KEY:
                return False
            self.values[key] = value
            return True

    settings_manager = _ToggleSettings()
    panel = _WorkspacePanel(settings_manager)
    runs = []
    panel.apply = lambda **kwargs: runs.append(kwargs)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        settings_manager.set_calls.clear()

        workspace.run_graph_pipeline(force_save=True)

        assert settings_manager.set_calls == [
            METHOD_FLOW_DRAFT_ENVELOPE_KEY
        ]
        assert runs == [
            {"force_save": True, "show_warning_dialogs": None, "initiator": "user"}
        ]
        assert not workspace.graph_save_status_label.isHidden()

        settings_manager.fail = False
        settings_manager.set_calls.clear()
        workspace.run_graph_pipeline(force_save=True)

        assert settings_manager.set_calls == [
            METHOD_FLOW_DRAFT_ENVELOPE_KEY,
            METHOD_FLOW_ACTIVE_TAB_KEY,
        ]
        assert len(runs) == 2
        assert workspace.graph_save_status_label.isHidden()
    finally:
        workspace.close()
        panel.close()


def test_graph_to_linear_apply_flushes_linear_before_graph_and_tab(
    monkeypatch,
):
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_ACTIVE_TAB_KEY,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )
    from screen_selector.cv.pipeline.persistence import PIPELINE_SETTINGS_KEY

    monkeypatch.setattr(
        'ui_common.notifications.information',
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace."
        "QMessageBox.question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    settings_manager = _SettingsManager()
    panel = _WorkspacePanel(settings_manager)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        settings_manager.set_calls.clear()

        workspace._on_apply_graph_to_linear_requested()

        assert settings_manager.set_calls == [
            PIPELINE_SETTINGS_KEY,
            METHOD_FLOW_DRAFT_ENVELOPE_KEY,
            METHOD_FLOW_ACTIVE_TAB_KEY,
        ]
        assert not workspace.linear_editor._pipeline_save_timer.isActive()
        assert not workspace._method_flow_save_timer.isActive()
    finally:
        workspace.close()
        panel.close()


def test_workspace_history_undo_reclassifies_back_to_equivalent():
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    panel = _WorkspacePanel()
    workspace = CVMethodFlowWorkspace(panel)
    try:
        workspace.graph_host.mutate_graph_spec(
            lambda spec: setattr(spec.nodes[0], "enabled", False),
            mutation_operation="test.semantic_edit_before_undo",
        )
        assert (
            workspace.get_draft_relationship().semantic_relation
            is DraftSemanticRelation.DIVERGED
        )

        workspace.graph_host._undo_history()

        assert (
            workspace.get_draft_relationship().semantic_relation
            is DraftSemanticRelation.EQUIVALENT
        )
        assert workspace._graph_dirty is False
    finally:
        workspace.close()
        panel.close()


def test_workspace_quarantines_graphless_envelope_and_forces_linear_runtime():
    from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_LINEAR
    from screen_selector.cv.pipeline.method_graph_ui.persistence import (
        METHOD_FLOW_ACTIVE_TAB_KEY,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
        METHOD_FLOW_DRAFT_JSON_ROLE,
        METHOD_FLOW_DRAFT_SCHEMA_VERSION,
    )
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    raw_envelope = {
        "json_role": METHOD_FLOW_DRAFT_JSON_ROLE,
        "schema_version": METHOD_FLOW_DRAFT_SCHEMA_VERSION,
        "relationship_evidence": None,
    }
    settings_manager = _SettingsManager(
        {
            METHOD_FLOW_DRAFT_ENVELOPE_KEY: raw_envelope,
            METHOD_FLOW_ACTIVE_TAB_KEY: "advanced",
        }
    )
    panel = _WorkspacePanel(settings_manager)
    workspace = CVMethodFlowWorkspace(panel)
    try:
        assert workspace._quarantined_graph_artifact is not None
        assert workspace.get_runtime_mode_key() == UI_MODE_PIPELINE_LINEAR
        assert (
            settings_manager.values[METHOD_FLOW_DRAFT_ENVELOPE_KEY]
            == raw_envelope
        )
    finally:
        workspace.close()
        panel.close()


def test_failed_post_commit_refresh_rolls_back_graph_authority_exactly(
    monkeypatch,
):
    from screen_selector.cv.pipeline.method_graph_ui.workspace import (
        CVMethodFlowWorkspace,
    )

    panel = _WorkspacePanel()
    workspace = CVMethodFlowWorkspace(panel)
    try:
        node_id = workspace.get_graph_spec().nodes[0].id

        def _move_node(spec):
            node = next(node for node in spec.nodes if node.id == node_id)
            node.position = (733.0, 377.0)

        workspace.graph_host.mutate_graph_spec(
            _move_node,
            mutation_operation="test.pre_failed_resync_layout",
        )
        before_graph = serialize_graph_spec(workspace.get_graph_spec())
        before_generation = (
            workspace.graph_host.get_graph_authority_generation()
        )
        before_history = workspace.graph_host._history.checkpoint()
        before_relationship = workspace.get_draft_relationship()

        def _fail_after_commit():
            raise RuntimeError("injected post-commit refresh failure")

        monkeypatch.setattr(
            workspace.graph_host,
            "refresh_view",
            _fail_after_commit,
        )

        synced = workspace._sync_graph_from_linear_safely(
            clear_dirty=True,
            context="injected post-commit failure",
        )

        after_relationship = workspace.get_draft_relationship()
        assert synced is False
        assert serialize_graph_spec(workspace.get_graph_spec()) == before_graph
        assert (
            workspace.graph_host.get_graph_authority_generation()
            == before_generation
        )
        assert workspace.graph_host._history.checkpoint() == before_history
        assert after_relationship.baseline_pair_digest == (
            before_relationship.baseline_pair_digest
        )
        assert after_relationship.graph_layout_local is True
        assert after_relationship.transition_failure_reason == (
            "linear_to_graph_sync_failed"
        )
    finally:
        workspace.close()
        panel.close()
