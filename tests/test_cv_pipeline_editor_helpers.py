from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.models import (
    advance_pipeline_spec_revision,
)
from screen_selector.cv.pipeline.mutation_service import (
    PipelineIdentityPolicy,
    PipelineMutationService,
    clone_pipeline_spec,
)
from screen_selector.cv.pipeline.ui.editor_auto_tune import auto_tune_steps
from screen_selector.cv.pipeline.method_graph_ui.workspace import (
    CVMethodFlowWorkspace,
)
from screen_selector.cv.pipeline.method_graph_ui.conversion import (
    ConversionCategory,
    ConversionDiagnostic,
    ConversionReport,
)
from screen_selector.cv.pipeline.ui.editor_widget import (
    PipelineEditor,
    PipelineGraphReconciliationFailed,
)


def test_pipeline_editor_terminal_tail_uses_descriptor_contract(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget."
        "get_step_descriptors_from_registry",
        lambda **_kwargs: {
            "custom_terminal": SimpleNamespace(terminal_in_pipeline=True),
        },
    )
    terminal = StepSpec(
        id="terminal",
        type="custom_terminal",
        enabled=True,
        params={},
    )
    editor = SimpleNamespace(
        _spec=PipelineSpec(
            steps=[
                StepSpec(id="regular", type="regular", params={}),
                terminal,
            ]
        ),
        _get_selected_step=lambda: None,
    )
    editor._step_is_enabled_terminal = (
        lambda step: PipelineEditor._step_is_enabled_terminal(editor, step)
    )

    assert PipelineEditor._get_insert_index_for_new_step(editor) == 1

    terminal.enabled = False

    assert PipelineEditor._get_insert_index_for_new_step(editor) == 2


def test_pipeline_editor_commit_preserves_invalid_terminal_authoring():
    current = PipelineSpec()
    candidate = clone_pipeline_spec(current)
    candidate.steps = [
        StepSpec(id="ocr-a", type="text_ocr", params={}),
        StepSpec(id="edges", type="canny", params={}),
        StepSpec(id="ocr-b", type="text_ocr", params={}),
    ]
    stale_previews = []
    editor = SimpleNamespace(
        _committed_spec=current,
        _spec=clone_pipeline_spec(current),
        _pipeline_mutation_service=PipelineMutationService(),
        _pipeline_authority_generation=0,
        _last_notified_semantic_digest="",
        step_previews=SimpleNamespace(mark_stale=lambda: stale_previews.append(True)),
    )

    prepared = PipelineEditor._prepare_pipeline_commit(
        editor,
        candidate,
        origin="test",
        operation="import_invalid_terminal_authoring",
        identity_policy=PipelineIdentityPolicy.PRESERVE,
    )

    assert [step.type for step in prepared.result_spec.steps] == [
        "text_ocr",
        "canny",
        "text_ocr",
    ]
    assert stale_previews == [True]


def test_auto_tune_steps_survives_panel_apply_failure(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_auto_tune.auto_tune_step",
        lambda _panel, _step, **_kwargs: (True, {"threshold1": 10}),
    )

    calls = []

    class _BrokenPanel:
        def apply(self):
            raise RuntimeError("apply failed")

    initial_spec = PipelineSpec(
        steps=[
            StepSpec(
                id="s1",
                type="canny",
                enabled=True,
                params={},
            )
        ]
    )

    editor = SimpleNamespace(
        _spec=initial_spec,
        _pipeline_authority_generation=0,
        _panel=_BrokenPanel(),
        _set_preset_current=lambda: calls.append("preset"),
        _get_selected_step=lambda: SimpleNamespace(id="s1"),
        _select_step_id=lambda step_id: calls.append(("select", step_id)),
        get_spec=lambda: clone_pipeline_spec(initial_spec),
        get_pipeline_authority_generation=lambda: 0,
        tr=lambda text: text,
    )
    editor.apply_spec_transition = lambda spec, **_expected: (
        setattr(editor, "_spec", spec),
        calls.append("changed"),
    )

    auto_tune_steps(editor, 0, 0, continue_on_error=True)

    assert calls == ["changed", "preset", ("select", "s1")]


def test_failed_auto_tune_does_not_leak_partial_working_mutation(
    monkeypatch,
):
    def _failed_tune(_panel, step, **_kwargs):
        step.params["threshold1"] = 99
        return False, {"error": "tune_failed"}

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_auto_tune.auto_tune_step",
        _failed_tune,
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: None,
    )
    calls = []
    editor = SimpleNamespace(
        _spec=PipelineSpec(
            steps=[
                StepSpec(
                    id="s1",
                    type="canny",
                    enabled=True,
                    params={},
                )
            ]
        ),
        _panel=SimpleNamespace(),
        get_spec=lambda: clone_pipeline_spec(editor._spec),
        get_pipeline_authority_generation=lambda: 0,
        apply_spec_transition=lambda _spec, **_expected: calls.append(
            "changed"
        ),
        tr=lambda text: text,
    )

    auto_tune_steps(editor, 0, 0, continue_on_error=False)

    assert editor._spec.steps[0].params == {}
    assert calls == []


def test_auto_tune_rejects_candidate_after_interleaved_commit(
    monkeypatch,
):
    warnings = []
    initial = PipelineSpec(
        steps=[
            StepSpec(
                id="s1",
                type="canny",
                enabled=True,
                params={},
            )
        ]
    )

    class _Editor:
        def __init__(self):
            self._spec = clone_pipeline_spec(initial)
            self._generation = 0
            self._panel = SimpleNamespace(apply=lambda: None)

        def get_spec(self):
            return clone_pipeline_spec(self._spec)

        def get_pipeline_authority_generation(self):
            return self._generation

        def _get_selected_step(self):
            return self._spec.steps[0]

        def apply_spec_transition(
            self,
            spec,
            *,
            expected_spec_id,
            expected_revision,
            expected_semantic_digest,
            expected_authority_generation,
            **_kwargs,
        ):
            del spec, expected_spec_id, expected_revision
            del expected_semantic_digest
            if self._generation != expected_authority_generation:
                raise RuntimeError("stale generation")

        def _set_preset_current(self):
            raise AssertionError("stale candidate must not publish")

        def _select_step_id(self, _step_id):
            raise AssertionError("stale candidate must not publish")

        def tr(self, text):
            return text

    editor = _Editor()

    def _interleaved_tune(_panel, step, **_kwargs):
        step.params["threshold1"] = 99
        concurrent = clone_pipeline_spec(editor._spec)
        concurrent.steps[0].enabled = False
        advance_pipeline_spec_revision(editor._spec, concurrent)
        editor._spec = concurrent
        editor._generation += 1
        return True, {"threshold1": 99}

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_auto_tune.auto_tune_step",
        _interleaved_tune,
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: warnings.append(True),
    )

    auto_tune_steps(editor, 0, 0, continue_on_error=True)

    assert editor._spec.steps[0].enabled is False
    assert editor._spec.steps[0].params["threshold1"] == 50
    assert editor._generation == 1
    assert warnings == [True]


def test_guarded_linear_apply_does_not_overwrite_dirty_graph():
    class _LinearEditor:
        generation = 0

        def apply_spec_transition(self, _spec, **_expected):
            self.generation += 1

        def get_spec(self):
            return PipelineSpec()

    calls = []
    linear_editor = _LinearEditor()
    workspace = SimpleNamespace(
        linear_editor=linear_editor,
        _graph_dirty=True,
        get_pipeline_authority_generation=lambda: linear_editor.generation,
        reconcile_graph_after_linear_authority_change=lambda **_kwargs: calls.append(
            "reconcile"
        ),
        graph_host=SimpleNamespace(
            bind_pipeline_spec=lambda _spec: calls.append("bind"),
            set_status_message=lambda _message: calls.append("status"),
        ),
        _refresh_draft_relationship=lambda: None,
        tr=lambda text: text,
        _update_hint=lambda: calls.append("hint"),
    )

    CVMethodFlowWorkspace.apply_spec_transition(
        workspace,
        PipelineSpec(),
        silent=False,
    )

    assert linear_editor.generation == 1
    assert calls == []


def test_silent_guarded_linear_apply_marks_dirty_graph_stale():
    class _LinearEditor:
        generation = 0
        spec = PipelineSpec()

        def apply_spec_transition(self, spec, **_expected):
            self.spec = spec
            self.generation += 1

        def get_spec(self):
            return self.spec

    calls = []
    linear_editor = _LinearEditor()
    workspace = SimpleNamespace(
        linear_editor=linear_editor,
        _graph_dirty=True,
        get_pipeline_authority_generation=lambda: linear_editor.generation,
        reconcile_graph_after_linear_authority_change=lambda **_kwargs: calls.append(
            "reconcile"
        ),
    )

    CVMethodFlowWorkspace.apply_spec_transition(
        workspace,
        PipelineSpec(),
        silent=True,
    )

    assert calls == ["reconcile"]


def test_required_guarded_apply_reports_partial_graph_reconciliation():
    class _LinearEditor:
        generation = 0

        def apply_spec_transition(self, _spec, **_expected):
            self.generation += 1
            return "prepared"

    linear_editor = _LinearEditor()
    workspace = SimpleNamespace(
        linear_editor=linear_editor,
        _draft_relationship=SimpleNamespace(
            transition_failure_reason="linear_to_graph_sync_failed"
        ),
        get_pipeline_authority_generation=lambda: linear_editor.generation,
        reconcile_graph_after_linear_authority_change=lambda **_kwargs: False,
    )

    import pytest

    with pytest.raises(PipelineGraphReconciliationFailed):
        CVMethodFlowWorkspace.apply_spec_transition(
            workspace,
            PipelineSpec(),
            silent=True,
            require_graph_reconciliation_success=True,
        )

    assert linear_editor.generation == 1


def test_vlm_partial_graph_outcome_blocks_persist_and_execution(monkeypatch):
    from PySide6.QtWidgets import QDialog

    draft = SimpleNamespace(spec=PipelineSpec())
    side_effects = []
    warnings = []

    class _Progress:
        was_cancelled = False

        def __init__(self, *_args, **_kwargs):
            pass

        def set_timeout_seconds(self, _seconds):
            pass

        def run_task(self, _task):
            return True, (draft, SimpleNamespace())

    class _Review:
        def __init__(self, *_args, **_kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget._snapshot_auto_tune_prompt",
        lambda _panel: ("prompt", "once", 7),
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget.LLMProgressDialog",
        _Progress,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget.PipelineDraftDialog",
        _Review,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget.pipeline_draft_stale_reasons",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: warnings.append(True),
    )

    def _partial(*_args, **_kwargs):
        raise PipelineGraphReconciliationFailed("injected partial outcome")

    editor = SimpleNamespace(
        _panel=SimpleNamespace(),
        get_spec=lambda: PipelineSpec(),
        get_pipeline_authority_generation=lambda: 0,
        _apply_vlm_pipeline_draft=_partial,
        _set_preset_current=lambda: side_effects.append("preset"),
        _persist_pipeline_spec=lambda: side_effects.append("persist"),
        _mark_panel_dirty=lambda **_kwargs: side_effects.append("dirty"),
        _run_linear_pipeline=lambda **_kwargs: side_effects.append("run"),
        _refresh_pipeline_vlm_prompt_controls=lambda: side_effects.append(
            "refresh"
        ),
        tr=lambda text: text,
    )

    PipelineEditor._on_pipeline_vlm_build_clicked(editor)

    assert warnings == [True]
    assert side_effects == []


def test_refresh_selected_step_params_is_read_only_for_graph_authority():
    calls = []
    workspace = SimpleNamespace(
        linear_editor=SimpleNamespace(
            refresh_selected_step_params=lambda: calls.append("refresh")
        ),
        graph_host=SimpleNamespace(
            bind_pipeline_spec=lambda _spec: calls.append("bind"),
            import_pipeline_spec=lambda _spec: calls.append("import"),
        ),
        _graph_dirty=False,
        _sync_graph_from_linear=lambda **_kwargs: calls.append("sync"),
    )

    CVMethodFlowWorkspace.refresh_selected_step_params(workspace)

    assert calls == ["refresh"]


def test_graph_to_linear_partial_resync_is_visible_and_preserves_graph(
    monkeypatch,
):
    calls = []
    conversion_spec = PipelineSpec()
    workspace = SimpleNamespace(
        _quarantined_graph_artifact=None,
        graph_host=SimpleNamespace(
            export_graph_to_pipeline=lambda: SimpleNamespace(
                compatible=True,
                spec=conversion_spec,
            ),
            set_status_message=lambda message: calls.append(
                ("status", message)
            ),
        ),
        linear_editor=SimpleNamespace(
            import_spec=lambda spec, **kwargs: calls.append(
                ("linear", spec, kwargs)
            ),
            _flush_pending_pipeline_save=lambda: calls.append(
                "linear_persist"
            ),
        ),
        _sync_graph_from_linear_safely=lambda **kwargs: (
            calls.append(("sync", kwargs)),
            False,
        )[1],
        _persist_method_flow_state=lambda: calls.append("persist"),
        _set_runtime_mode=lambda *_args, **_kwargs: calls.append("runtime"),
        tr=lambda text: text,
    )
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda *_args, **_kwargs: calls.append("warning"),
    )

    CVMethodFlowWorkspace._on_apply_graph_to_linear_requested(workspace)

    assert calls[0][0] == "linear"
    assert calls[1] == "linear_persist"
    assert calls[2][0] == "sync"
    assert calls[2][1]["failure_reason"] == (
        "graph_to_linear_resync_failed"
    )
    assert "persist" in calls
    assert "warning" in calls
    assert "runtime" not in calls


def test_lowered_graph_to_linear_requires_review_before_mutation(
    monkeypatch,
):
    calls = []
    report = ConversionReport(
        category=ConversionCategory.LOWERED,
        spec=PipelineSpec(),
        diagnostics=(
            ConversionDiagnostic(
                code="graph_to_linear_test_lowering",
                message="Test lowering.",
                category=ConversionCategory.LOWERED,
                severity="warning",
                recommended_action="Review it.",
            ),
        ),
    )
    workspace = SimpleNamespace(
        _quarantined_graph_artifact=None,
        graph_host=SimpleNamespace(
            export_graph_to_pipeline=lambda: report,
            show_linear_export_status=lambda: calls.append("report"),
            set_status_message=lambda message: calls.append(
                ("status", message)
            ),
        ),
        linear_editor=SimpleNamespace(
            import_spec=lambda *_args, **_kwargs: calls.append("linear")
        ),
        tr=lambda text: text,
    )

    def _question(*_args, **_kwargs):
        calls.append("question")
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.workspace."
        "QMessageBox.question",
        _question,
    )

    CVMethodFlowWorkspace._on_apply_graph_to_linear_requested(workspace)

    assert calls[0:2] == ["report", "question"]
    assert calls[2][0] == "status"
    assert "linear" not in calls


def test_failed_explicit_resync_keeps_quarantined_artifact():
    calls = []
    quarantined = object()
    workspace = SimpleNamespace(
        _quarantined_graph_artifact=quarantined,
        _sync_graph_from_linear_safely=lambda **kwargs: (
            calls.append(("sync", kwargs)),
            False,
        )[1],
        graph_host=SimpleNamespace(
            set_status_message=lambda message: calls.append(
                ("status", message)
            )
        ),
        _update_hint=lambda: calls.append("hint"),
        _update_runtime_labels=lambda: calls.append("labels"),
        _persist_method_flow_state=lambda: calls.append("persist"),
        tr=lambda text: text,
    )

    CVMethodFlowWorkspace._on_graph_resync_requested(workspace)

    assert workspace._quarantined_graph_artifact is quarantined
    assert calls[0][1]["failure_reason"] == (
        "explicit_graph_resync_failed"
    )
    assert "persist" not in calls
