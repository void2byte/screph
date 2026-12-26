from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.contracts import ActionSpec, ActionStatus


from tests.agent_test_doubles import (
    GuardedGraphEditorTestMixin,
    GuardedPipelineEditorTestMixin,
    apply_previewed_action,
)
from tests.settings_test_double import MutableSettingsTestDouble

class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None) -> None:
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _PipelineEditor(GuardedPipelineEditorTestMixin):
    def __init__(self) -> None:
        self._spec = self._build_spec()

    def _build_spec(self):
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

        return PipelineSpec(
            steps=[
                StepSpec(id="step_1", type="hsv_mask", enabled=True, params={}),
                StepSpec(id="step_2", type="contours_detect", enabled=False, params={}),
            ]
        )

    def get_spec(self):
        return self._spec

    def set_spec(self, spec, silent=False):
        from screen_selector.cv.pipeline.models import PipelineSpec

        self._spec = spec or PipelineSpec()


class _RepairableGraphPipelineEditor(GuardedGraphEditorTestMixin):
    def __init__(self) -> None:
        self._graph_spec = self._build_graph_spec()

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeRole
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        return GraphSpec(
            nodes=[
                GraphNodeSpec(
                    id="node_orphan",
                    node_type="canny",
                    title="Canny",
                    role=GraphNodeRole.METHOD,
                ),
            ],
            edges=[],
        )

    def get_graph_spec(self):
        return self._graph_spec

    def set_graph_spec(self, spec):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


class _RepairableResultGraphPipelineEditor(_RepairableGraphPipelineEditor):
    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import (
            build_graph_node,
        )
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        return GraphSpec(nodes=[build_graph_node("source_image")], edges=[])


def _pipeline_runtime() -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(pipeline_editor=_PipelineEditor(),
                            settings_manager=_SettingsManager())
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    return runtime, panel


def _repair_runtime() -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(pipeline_editor=_RepairableGraphPipelineEditor())
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    return runtime, panel


def _result_repair_runtime() -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(
        pipeline_editor=_RepairableResultGraphPipelineEditor()
    )
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    return runtime, panel


def test_cv_adapter_create_pipeline_draft_preview():
    runtime, _panel = _pipeline_runtime()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.create_pipeline_draft",
            input_payload={"steps": ["canny", "contours"]},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    payload = result.preview_payload
    assert payload["after_summary"]["step_types"] == ["canny", "contours_detect"]
    assert payload["context_summary"]["steps_after"] == 2
    assert payload["pipeline_validation"]["status"] in {"ok", "warning"}


def test_pipeline_patch_distinguishes_extract_contours_from_contours_detect():
    runtime, _ = _pipeline_runtime()
    result = runtime.preview_action(ActionRequest("cv.patch_pipeline_spec", {
        "operations": [
            {"op": "append", "steps": ["extract_contours"]},
            {"op": "remove_type", "step": "contours_detect"},
        ],
    }))
    assert result.status is ActionStatus.PREVIEW, result.message
    assert result.preview_payload["after_summary"]["step_types"] == ["hsv_mask", "extract_contours"]


def test_pipeline_mutation_preview_requires_guarded_authority():
    from screen_selector.cv.pipeline.models import PipelineSpec

    legacy_editor = SimpleNamespace(
        get_spec=lambda: PipelineSpec(),
        set_spec=lambda _spec, silent=False: None,
    )
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", SimpleNamespace(pipeline_editor=legacy_editor))

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.create_pipeline_draft",
            input_payload={"steps": ["canny"]},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.pipeline_edit_api_unavailable"


def test_graph_mutation_preview_requires_guarded_authority():
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

    legacy_editor = SimpleNamespace(
        get_graph_spec=lambda: GraphSpec(),
        set_graph_spec=lambda _spec: None,
    )
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", SimpleNamespace(pipeline_editor=legacy_editor))

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.create_graph_draft",
            input_payload={"nodes": ["source_image", "result_output"]},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert (
        result.error_code
        == "agent.cv.pipeline_graph_edit_api_unavailable"
    )


def test_cv_adapter_create_pipeline_draft_apply_and_revert():
    runtime, panel = _pipeline_runtime()

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.create_pipeline_draft",
            input_payload={"steps": ["canny", "contours"]},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.create_pipeline_draft"
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == [
        "canny",
        "contours_detect",
    ]
    assert panel.pipeline_editor.get_spec().metadata == {
        "agent_draft": True,
        "agent_draft_source": "ai_agent.cv.create_pipeline_draft",
    }

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == [
        "hsv_mask",
        "contours_detect",
    ]


def test_cv_adapter_patch_pipeline_spec_preview():
    runtime, panel = _pipeline_runtime()
    current = panel.pipeline_editor.get_spec()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_pipeline_spec",
            input_payload={
                "operations": [
                    {"op": "append", "steps": ["text_ocr"]},
                    {"op": "remove_type", "step": "contours_detect"},
                ]
            },
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    payload = result.preview_payload
    assert payload["context_summary"]["operations_count"] == 2
    assert payload["structural_diff"]["changed"] is True
    assert "text_ocr" in payload["after_summary"]["step_types"]
    assert "contours_detect" in payload["structural_diff"]["removed_step_types"]
    assert payload["patched_pipeline_spec"]["spec_id"] == current.spec_id
    assert (
        payload["patched_pipeline_spec"]["revision"]
        == current.revision.to_dict()
    )


def test_cv_adapter_patch_pipeline_spec_apply_and_revert():
    runtime, panel = _pipeline_runtime()

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_pipeline_spec",
            input_payload={"operations": [{"op": "replace_all", "steps": ["canny", "contours"]}]},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.patch_pipeline_spec"
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == [
        "canny",
        "contours_detect",
    ]

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == [
        "hsv_mask",
        "contours_detect",
    ]


def test_cv_pipeline_preview_and_revert_carry_authority_generation():
    runtime, panel = _pipeline_runtime()
    request = ActionRequest(
        kind="cv.patch_pipeline_spec",
        input_payload={
            "operations": [
                {
                    "op": "replace_all",
                    "steps": ["canny", "contours"],
                }
            ]
        },
    )

    preview = runtime.preview_action(request)

    assert preview.preview_payload[
        "previous_pipeline_authority_generation"
    ] == 0
    applied = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["revert_token"][
        "applied_pipeline_authority_generation"
    ] == 1
    assert panel.pipeline_editor.get_pipeline_authority_generation() == 1


def test_cv_pipeline_stale_preview_rejects_aba_authority_change():
    runtime, panel = _pipeline_runtime()
    request = ActionRequest(
        kind="cv.patch_pipeline_spec",
        input_payload={
            "operations": [
                {
                    "op": "replace_all",
                    "steps": ["canny", "contours"],
                }
            ]
        },
    )
    preview = runtime.preview_action(request)
    editor = panel.pipeline_editor
    editor._pipeline_authority_generation = 2

    result = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.pipeline_patch_apply_failed"
    assert [step.type for step in editor.get_spec().steps] == [
        "hsv_mask",
        "contours_detect",
    ]


def test_cv_pipeline_guarded_revert_rejects_later_authority_change():
    runtime, panel = _pipeline_runtime()
    applied = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_pipeline_spec",
            input_payload={
                "operations": [
                    {
                        "op": "replace_all",
                        "steps": ["canny", "contours"],
                    }
                ]
            },
            confirmed=True,
        )
    )
    editor = panel.pipeline_editor
    editor._pipeline_authority_generation += 1

    reverted = runtime.revert_action(
        applied.output_payload["revert_token"]
    )

    assert reverted.status is ActionStatus.FAILED
    assert reverted.error_code == "agent.cv.pipeline_spec_revert_failed"
    assert [step.type for step in editor.get_spec().steps] == [
        "canny",
        "contours_detect",
    ]


def test_cv_adapter_patch_pipeline_spec_apply_blocks_invalid_pipeline():
    runtime, panel = _pipeline_runtime()
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="step_1", type="text_ocr", enabled=True, params={}),
            ]
        )
    )

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_pipeline_spec",
            input_payload={"operations": [{"op": "append", "steps": ["contours"]}]},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.pipeline_apply_blocked_by_validation"


def test_pipeline_apply_validation_fails_closed_for_unknown_status():
    from ai_agent.adapters.cv import _block_invalid_pipeline_apply

    result = _block_invalid_pipeline_apply(
        {"pipeline_validation": {"status": "future_status"}},
        ActionSpec(
            kind="cv.patch_pipeline_spec",
            competence="cv",
            adapter_key="cv",
            title="Patch pipeline",
        ),
    )

    assert result is not None
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.pipeline_apply_blocked_by_validation"


def test_cv_adapter_repair_graph_preview():
    runtime, _panel = _repair_runtime()

    result = runtime.preview_action(ActionRequest(kind="cv.repair_graph"))

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    payload = result.preview_payload
    assert payload["context_summary"]["suggestions_count"] >= 1
    assert payload["chosen_repair"]["repair_id"] == "remove_orphan_nodes"
    assert payload["repair_result"]["changed"] is True


def test_cv_adapter_repair_graph_apply_and_revert():
    runtime, panel = _result_repair_runtime()

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.repair_graph",
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.repair_graph"
    assert sorted(
        getattr(node, "node_type", "")
        for node in panel.pipeline_editor.get_graph_spec().nodes
    ) == ["result_output", "source_image"]

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert [
        getattr(node, "node_type", "")
        for node in panel.pipeline_editor.get_graph_spec().nodes
    ] == ["source_image"]
