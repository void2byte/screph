from __future__ import annotations

from ai_agent.contracts import AgentContextSnapshot

from dataclasses import replace

import os
import json
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionSpec
from ai_agent.history import AgentHistoryStore, load_recent_history
from ai_agent.ui import cv_integration as cv_ui
from screen_selector.cv.agent_contracts import CVModeAgentOutcome


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value


def _industrial_policy_settings():
    return _FakeSettingsManager(
        {
            "ai_agent.policy.cv_mode_plan_mutation_enabled": True,
            "ai_agent.policy.cv_mode_review_enabled": True,
            "ai_agent.policy.cv_mode_export_enabled": True,
            "cv.app_mode": "industrial",
            "selector.app_mode": "industrial",
        }
    )


def _ground_robotics_policy_settings():
    return _FakeSettingsManager(
        {
            "ai_agent.policy.cv_mode_plan_mutation_enabled": True,
            "ai_agent.policy.cv_mode_review_enabled": True,
            "ai_agent.policy.cv_mode_export_enabled": True,
            "cv.app_mode": "ground_robotics",
            "selector.app_mode": "ground_robotics",
        }
    )


def _assert_industrial_program_runtime_blocked(payload):
    program_runtime = payload["program_runtime"]
    assert program_runtime["program_mode"] == "industrial"
    assert program_runtime["program_runtime_ready"] is False
    assert program_runtime["program_runtime_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert program_runtime["program_runtime_blockers"] == 2


def _assert_ground_robotics_workflow_not_ready(result):
    assert result.status.value == "blocked"
    assert result.error_code == "agent.cv.ground_robotics.workflow_not_ready"
    assert result.output_payload["blocked_reason"] == "ground_robotics_mode_deferred"


class _ComboBoxSpy:
    def __init__(self, data: str, text: str | None = None):
        self._data = data
        self._text = text or data

    def currentData(self):
        return self._data

    def currentText(self) -> str:
        return self._text


class _FakeModeProviderRegistry:
    def __init__(self, provider):
        self.provider = provider

    def require(self, _mode):
        return self.provider


class _FakeModeProvider:
    def command_snapshot(self, command):
        return {"context_revision": "sha256:" + "0" * 64}

    def __init__(self, payload):
        self.payload = dict(payload)

    def apply(self, _command):
        return CVModeAgentOutcome(status="applied", payload=dict(self.payload))

    def preview(self, _command):
        return CVModeAgentOutcome(status="preview", payload=dict(self.payload))


class _MethodParamsEditorSpy:
    def __init__(self, mode="Edges", params=None):
        self._mode = mode
        self._params = dict(params or {})

    def get_mode(self):
        return self._mode

    def get_params(self):
        return dict(self._params)


class _RectSpy:
    def __init__(self, x, y, width, height):
        self._x = int(x)
        self._y = int(y)
        self._width = int(width)
        self._height = int(height)

    def x(self):
        return self._x

    def y(self):
        return self._y

    def width(self):
        return self._width

    def height(self):
        return self._height


class _ArrayShapeSpy:
    def __init__(self, shape):
        self.shape = tuple(shape)


class _PipelineEditorSpy:
    def __init__(self):
        self._spec = self._build_spec()

    def _build_spec(self):
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

        return PipelineSpec(
            steps=[
                StepSpec(id="step_1", type="canny", enabled=True, params={}),
                StepSpec(id="step_2", type="contours_detect", enabled=False, params={}),
            ]
        )

    def get_runtime_mode_key(self):
        return "pipeline_graph"

    def get_spec(self):
        return self._spec

    def set_spec(self, spec, silent=False):
        from screen_selector.cv.pipeline.models import PipelineSpec

        self._spec = spec or PipelineSpec()

    def get_graph_spec(self):
        return SimpleNamespace(
            nodes=[
                SimpleNamespace(id="node_1", node_type="source"),
                SimpleNamespace(id="node_2", node_type="edges"),
            ],
            edges=[SimpleNamespace(id="edge_1")],
        )


class _InvalidPipelineEditorSpy:
    def get_runtime_mode_key(self):
        return "pipeline_linear"

    def get_spec(self):
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

        return PipelineSpec(
            steps=[
                StepSpec(id="step_terminal", type="text_ocr", enabled=True, params={}),
                StepSpec(id="step_after", type="canny", enabled=True, params={}),
            ]
        )

    def get_graph_spec(self):
        return SimpleNamespace(nodes=[], edges=[])


class _InvalidGraphPipelineEditorSpy(_PipelineEditorSpy):
    def get_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec, GraphSpec

        return GraphSpec(
            nodes=[
                GraphNodeSpec(id="node_unknown", node_type="unknown_node", title="Broken"),
            ],
            edges=[],
        )


class _GraphDraftPipelineEditorSpy(_PipelineEditorSpy):
    def __init__(self):
        self._graph_spec = self._build_graph_spec()

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        source = build_graph_node("source_image")
        sink = build_graph_node("result_output")
        spec = GraphSpec(nodes=[source, sink], edges=[])
        connect_graph_nodes(
            spec,
            source_node_id=source.id,
            source_port_key="image",
            target_node_id=sink.id,
            target_port_key="image",
        )
        return spec

    def get_graph_spec(self):
        return self._graph_spec

    def set_graph_spec(self, spec):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


def _make_cv_panel_snapshot_source():
    return SimpleNamespace(
        mw=SimpleNamespace(
            settings_manager=_FakeSettingsManager({"cv.app_mode": "general"})
        ),
        mode_box=_ComboBoxSpy("pipeline_graph", "Граф"),
        single_method_box=_ComboBoxSpy("Edges", "Edges"),
        method_params_editor=_MethodParamsEditorSpy(
            "Edges",
            {"threshold1": 10, "threshold2": 120},
        ),
        pipeline_editor=_PipelineEditorSpy(),
        last_roi=_ArrayShapeSpy((32, 64, 3)),
        last_roi_rect=_RectSpy(5, 7, 64, 32),
        last_roi_error={},
        last_mask=object(),
        last_contours=[object(), object()],
        last_detections=[{"label": "button"}],
        last_elements=[],
        last_text="",
        last_metrics={"status": "ok", "contours": 2},
    )


def _make_invalid_cv_pipeline_panel_snapshot_source():
    panel = _make_cv_panel_snapshot_source()
    panel.pipeline_editor = _InvalidPipelineEditorSpy()
    return panel


def _make_invalid_cv_graph_panel_snapshot_source():
    panel = _make_cv_panel_snapshot_source()
    panel.pipeline_editor = _InvalidGraphPipelineEditorSpy()
    return panel


def _make_graph_draft_cv_panel_snapshot_source():
    panel = _make_cv_panel_snapshot_source()
    panel.pipeline_editor = _GraphDraftPipelineEditorSpy()
    return panel


def _make_industrial_plan(*, metric: bool = False):
    from screen_selector.cv.industrial.domain.actions import (
        IndustrialAction,
        IndustrialActionStep,
    )
    from screen_selector.cv.industrial.domain.coordinates import SpatialContract
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan

    return IndustrialCvPlan(
        plan_id="assistant-industrial-plan",
        spatial=SpatialContract(mm_per_pixel=0.25) if metric else SpatialContract(),
        actions=(
            IndustrialAction(
                action_id="ia-measure",
                action_type="measure_single_part",
                source_ref="frame",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(id="contours", step_type="find_contours"),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ),
            ),
        ),
    )


def _make_ground_robotics_plan():
    return {
        "schema_version": "ground-robot-cv-plan.v1",
        "cv_mode": "ground_robotics",
        "plan_id": "assistant-ground-plan",
        "mission_id": "assistant-ground-mission",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
        "control_policy": "no_direct_control",
        "actions": [
            {
                "action_id": "ga-traversability",
                "action_type": "analyze_traversability",
                "source_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
                "steps": [
                    {"step_id": "gray", "step_type": "preprocess_grayscale"},
                    {"step_id": "morph", "step_type": "morph"},
                ],
            }
        ],
    }


def _make_ground_robotics_export_draft():
    return {
        "schema_version": "ground-robotics-cv-export-manifest.v1",
        "session_id": "assistant-ground-session",
        "run_id": "assistant-ground-run",
        "run_ref": "runs/assistant-ground-run/run.json",
        "plan_ref": "plans/assistant-ground-plan.json",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
        "source_refs": ["sources/ground_adapter/sensor_bundle.json"],
        "artifacts": [
            {
                "artifact_key": "mcap_replay",
                "artifact_ref": "exports/assistant-ground-run/replay.mcap",
                "artifact_role": "mcap_replay",
                "format": "mcap",
                "media_type": "application/mcap",
            }
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#assistant-ground-review"],
        "markup_refs_ref": "artifacts/markup_refs.json",
        "type_catalog_id": "ground_robotics",
        "publishes_control": False,
    }


def _make_industrial_run(plan=None):
    from screen_selector.cv.industrial.domain.runs import IndustrialCvRun

    resolved_plan = plan or _make_industrial_plan(metric=True)
    return IndustrialCvRun(
        run_id="run_assistant_industrial",
        plan_id=resolved_plan.plan_id,
        status="completed",
        outputs={
            "ia-measure": {
                "artifacts": {
                    "report": {
                        "path": "runs/run_assistant_industrial/report.json",
                        "artifact_role": "industrial_report",
                        "format": "json",
                        "media_type": "application/json",
                    }
                }
            }
        },
    )


def _industrial_review_draft_payload():
    return {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_assistant_000001",
        "run_id": "run_assistant_industrial",
        "run_ref": "runs/run_assistant_industrial/run.json",
        "artifact_ref": "runs/run_assistant_industrial/report.json",
        "decision": "accepted",
        "notes": "checked",
        "training_performed_by_screph": False,
    }


def _industrial_export_draft_payload():
    return {
        "schema_version": "industrial-cv-export-manifest.v1",
        "session_id": "session_assistant",
        "run_id": "run_assistant_industrial",
        "run_ref": "runs/run_assistant_industrial/run.json",
        "plan_ref": "plans/assistant-industrial-plan.json",
        "source_refs": ["frame"],
        "artifacts": [
            {
                "artifact_key": "report",
                "artifact_ref": "runs/run_assistant_industrial/report.json",
                "artifact_role": "industrial_report",
                "format": "json",
                "media_type": "application/json",
            }
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#review_assistant_000001"],
    }


def _make_industrial_cv_panel_snapshot_source(*, plan=None, run=None):
    panel = _make_cv_panel_snapshot_source()
    panel.mw = SimpleNamespace(settings_manager=_industrial_policy_settings())
    if plan is not None:
        panel.industrial_cv_plan = plan
    if run is not None:
        panel.industrial_cv_run = run
    return panel


def _write_test_png(path, *, width=5, height=7):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    assert image.save(str(path), "PNG")


def _attach_industrial_canonical_evidence(panel, tmp_path):
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_assistant_evidence" / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    markup_refs_ref = "runs/run_assistant_evidence/artifacts/markup_refs.json"
    source_artifact_ref = "runs/run_assistant_evidence/artifacts/source.png"
    diagnostics_ref = "runs/run_assistant_evidence/artifacts/diagnostics.json"
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {
                "schema_version": "industrial-markup-refs.v1",
                "refs": [],
            },
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    _write_test_png(artifacts_dir / "source.png", width=8, height=6)
    (artifacts_dir / "diagnostics.json").write_text(
        "{broken-json",
        encoding="utf-8",
    )
    candidate_id = "industrial:assistant:candidate"
    element = SimpleNamespace(
        id="industrial_assistant_element",
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "run_id": "run_assistant_evidence",
            "plan_id": "assistant-industrial-plan",
            "hash_context_state": "ready",
            "task_card_hash": "sha256:" + "a" * 64,
            "pipeline_spec_hash": "sha256:" + "b" * 64,
            "pipeline_spec_hash_schema": "industrial-pipeline-spec-hash.v1",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "mode_package_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_assistant_element",
                "element_id": "industrial_assistant_element",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "diagnostics",
                    "artifact_ref": diagnostics_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    panel.industrial_cv_store_root = str(store_root)
    panel.industrial_cv_selected_markup_element_id = element.id
    panel.canvas_controller = SimpleNamespace(elements_cache={element.id: element})
    return element


def _attach_industrial_invalid_canonical_evidence(panel, tmp_path):
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_invalid_evidence" / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    markup_refs_ref = "runs/run_invalid_evidence/artifacts/markup_refs.json"
    outside_artifact = tmp_path / "outside_source.json"
    outside_artifact.write_text('{"outside": true}', encoding="utf-8")
    source_artifact_ref = str(outside_artifact)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {
                "schema_version": "industrial-markup-refs.v1",
                "refs": [],
            },
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    candidate_id = "industrial:assistant:invalid-ref"
    element = SimpleNamespace(
        id="industrial_assistant_invalid_ref",
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "run_id": "run_invalid_evidence",
            "plan_id": "assistant-industrial-plan",
            "task_card_hash": "C:/private/task-hash",
            "pipeline_spec_hash": "sha256:" + "b" * 64,
            "pipeline_spec_hash_schema": "industrial-pipeline-spec-hash.v1",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_assistant_invalid_ref",
                "element_id": "industrial_assistant_invalid_ref",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    panel.industrial_cv_store_root = str(store_root)
    panel.industrial_cv_selected_markup_element_id = element.id
    panel.canvas_controller = SimpleNamespace(elements_cache={element.id: element})
    return element


def _attach_industrial_apply_preview(
    panel,
    *,
    unsupported_region: bool = False,
    unsafe_identifiers: bool = False,
):
    element_id = "industrial_apply_element"
    candidate_id = "industrial:assistant:apply"
    decision_id = "review_assistant_apply_1"
    cv_mode = "industrial"
    type_namespace = "screph.industrial"
    type_catalog_id = "industrial"
    type_id = "MEASUREMENT_ZONE"
    if unsafe_identifiers:
        element_id = "C:/private/element"
        candidate_id = "C:/private/candidate"
        decision_id = "C:/private/decision"
        cv_mode = "C:/private/mode"
        type_namespace = "C:/private/type_namespace"
        type_catalog_id = "C:/private/catalog"
        type_id = "C:/private/type"
    element = {
        "id": element_id,
        "uuid_val": element_id,
        "name": "Industrial apply element",
        "bounding_box": {"x1": 10, "y1": 20, "width": 30, "height": 40},
        "geometry": {
            "schema_version": "screph.geometry.v1",
            "type": "rect",
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 10, "y": 20, "w": 30, "h": 40},
            "closed": True,
            "geometry_revision": 0,
            "source": {"revision": ""},
        },
        "type_namespace": type_namespace,
        "type_catalog_id": type_catalog_id,
        "type_id": type_id,
        "properties": {
            "markup_candidate_id": candidate_id,
            "run_id": "run_assistant_apply",
            "source_artifact_ref": (
                "runs/run_assistant_apply/artifacts/source.png"
            ),
            "markup_refs_ref": (
                "runs/run_assistant_apply/artifacts/markup_refs.json"
            ),
            "mode_package_ref": (
                "runs/run_assistant_apply/artifacts/markup_refs.json"
            ),
            "review": {
                "decision_id": decision_id,
                "decision": "accepted",
            },
        },
    }
    if unsupported_region:
        element["properties"]["review"]["region_id"] = "region_1"
    panel.industrial_cv_review_decision = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": decision_id,
        "run_id": "run_assistant_apply",
        "artifact_ref": "runs/run_assistant_apply/artifacts/decisions.jsonl",
        "markup_candidate_id": candidate_id,
        "decision": "accepted",
    }
    panel.industrial_cv_markup_promotion_patch = {
        "schema_version": "industrial-markup-promotion.v1",
        "apply_contract_schema_version": "screph-canonical-markup-apply-plan.v2",
        "cv_mode": cv_mode,
        "target_kind": "element",
        "target_ref": element_id,
        "operation": "create",
        "element_id": element_id,
        "markup_candidate_id": candidate_id,
        "decision_id": decision_id,
        "markup_refs_ref": "runs/run_assistant_apply/artifacts/markup_refs.json",
        "operations": [
            {
                "operation": "create",
                "target_kind": "element",
                "target_ref": element_id,
                "payload": element,
            }
        ],
    }
    panel.canvas_controller = SimpleNamespace(elements_cache={})


def _make_cv_runtime_trace_panel_snapshot_source():
    panel = _make_cv_panel_snapshot_source()
    panel._pipeline_step_previews = [
        {
            "idx": 1,
            "id": "step_1",
            "type": "canny",
            "title": "Canny",
            "family": "image_to_mask",
            "status": "ok",
            "ms": 4.5,
            "issues": [],
            "compat_warnings": [],
        },
        {
            "idx": 2,
            "id": "step_2",
            "type": "contours_detect",
            "title": "Contours",
            "family": "mask_to_contours",
            "status": "ok",
            "ms": 7.25,
            "issues": [],
            "compat_warnings": [
                "Recomputes mask and invalidates contours from earlier steps."
            ],
        },
    ]
    panel._pipeline_frame = SimpleNamespace(
        metrics={
            "runtime": "linear_pipeline",
            "pipeline_steps": [{"id": "step_1"}, {"id": "step_2"}],
            "warnings": ["mask branch changed"],
        }
    )
    return panel


def test_runtime_attaches_cv_adapter_and_explains_current_state():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv", _make_cv_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.explain_current_state"))

    assert result.status.value == "preview"
    payload = result.preview_payload
    state = payload["cv_state"]
    chips = payload["context_chips"]
    assert state["mode"]["method"] == "Edges"
    assert state["method_params"]["params"] == {
        "threshold1": 10,
        "threshold2": 120,
    }
    assert state["pipeline"]["runtime_mode"] == "pipeline_graph"
    assert state["pipeline"]["linear_steps"] == 2
    assert state["pipeline"]["enabled_linear_steps"] == 1
    assert state["pipeline"]["graph_nodes"] == 2
    assert state["pipeline"]["graph_edges"] == 1
    assert state["roi"]["shape"] == [32, 64, 3]
    assert state["roi"]["rect"] == {"x": 5, "y": 7, "width": 64, "height": 32}
    assert state["outputs"]["mask"] is True
    assert state["outputs"]["contours_count"] == 2
    assert {"label": "method", "value": "Edges"} in chips
    assert result.message.startswith("CV state snapshot:")


def test_cv_state_snapshot_exposes_app_mode_profiles_and_workflow_chips():
    panel = _make_cv_panel_snapshot_source()
    panel.mw = SimpleNamespace(
        settings_manager=_FakeSettingsManager(
            {
                "cv.app_mode": "industrial",
                "selector.app_mode": "industrial",
            }
        )
    )
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    runtime.attach("cv", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.explain_current_state"))

    state = result.preview_payload["cv_state"]
    chips = result.preview_payload["context_chips"]
    assert state["app_mode"]["schema_version"] == "cv-mode-runtime.v1"
    assert state["app_mode"]["aligned"] is True
    assert state["app_mode"]["alignment"]["status"] == "aligned"
    assert state["app_mode"]["ready"] is False
    assert state["app_mode"]["cv_mode"] == "industrial"
    assert state["app_mode"]["requested_cv_mode"] == "industrial"
    assert state["app_mode"]["cv_mode_profile"]["maturity"] == "foundation"
    assert state["app_mode"]["cv_mode_profile"]["workflow_ready"] is False
    assert state["app_mode"]["selector_mode"] == "industrial"
    assert state["app_mode"]["selector_profile"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert state["program_runtime"]["schema_version"] == "program-mode-runtime.v1"
    assert state["program_runtime"]["program_mode"] == "industrial"
    assert state["program_runtime"]["ready"] is False
    assert state["program_runtime"]["program_mode_profile"]["maturity"] == (
        "foundation"
    )
    assert (
        state["program_runtime"]["program_mode_profile"]["workflow_ready"]
        is False
    )
    assert {
        "source": "cv_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": "industrial",
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in state["app_mode"]["blocking_reasons"]
    assert state["app_mode"]["errors"] == []
    assert {"label": "cv_mode", "value": "industrial"} in chips
    assert {
        "label": "mode_runtime",
        "value": (
            "ready=false; reason=industrial_core_workflow_not_ready; blockers=2"
        ),
    } in chips
    assert {
        "label": "program_mode",
        "value": "industrial",
    } in chips
    assert {
        "label": "program_runtime",
        "value": (
            "ready=false; reason=industrial_core_workflow_not_ready; blockers=2"
        ),
    } in chips
    assert {
        "label": "cv_workflow",
        "value": "foundation; ready=false; reason=industrial_core_workflow_not_ready",
    } in chips
    assert {
        "label": "selector_workflow",
        "value": "foundation; ready=false; reason=industrial_core_workflow_not_ready",
    } in chips
    assert "cv_mode=industrial" in result.message
    assert "mode_ready=false" in result.message
    assert "mode_reason=industrial_core_workflow_not_ready" in result.message
    assert "program_ready=false" in result.message
    assert "program_reason=industrial_core_workflow_not_ready" in result.message
    assert "workflow_ready=false" in result.message


def test_cv_state_and_industrial_context_include_redacted_canonical_evidence(tmp_path):
    panel = _make_industrial_cv_panel_snapshot_source(
        plan=_make_industrial_plan(metric=True),
    )
    element = _attach_industrial_canonical_evidence(panel, tmp_path)
    panel.industrial_cv_export_draft = {
        "schema_version": "industrial-export-manifest.v1",
        "run_id": element.properties["run_id"],
        "type_catalog_id": "industrial",
        "markup_refs_ref": element.properties["markup_refs_ref"],
        "review_required": False,
        "artifacts": [
            {
                "artifact_ref": element.properties["source_artifact_ref"],
                "format": "png",
            }
        ],
    }
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv", panel)

    state_result = runtime.preview_action(
        ActionRequest(kind="cv.explain_current_state")
    )
    context_result = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )

    state = state_result.preview_payload["cv_state"]
    state_evidence = state["workspace"]["canonical_evidence"]
    state_export_readiness = state["workspace"]["export_readiness"]
    assert state_evidence["state"] == "linked"
    assert state_evidence["hash_context_state"] == "ready"
    assert state_evidence["task_card_hash"] == "sha256:" + "a" * 64
    assert state_evidence["pipeline_spec_hash"] == "sha256:" + "b" * 64
    assert state_evidence["artifact_count"] == 3
    assert state_evidence["artifact_status_counts"] == {"present": 3}
    assert state_evidence["artifact_issue_counts"] == {"preview_error": 1}
    assert state_evidence["artifact_issue_total"] == 1
    assert state_evidence["artifact_health"] == "warning"
    assert state_evidence["artifact_health_reason"] == "preview_error"
    assert state_evidence["artifact_present_count"] == 3
    assert state_evidence["artifact_invalid_ref_count"] == 0
    assert state_evidence["artifact_preview_error_count"] == 1
    assert state_evidence["artifact_preview_kinds"] == [
        "image",
        "json_error",
        "json_object",
    ]
    assert state_evidence["artifact_preview_kind_counts"] == {
        "image": 1,
        "json_error": 1,
        "json_object": 1,
    }
    image_metadata = state_evidence["artifact_statuses"][1]["metadata"]
    assert image_metadata["preview_kind"] == "image"
    assert image_metadata["image_format"] == "png"
    assert image_metadata["image_width"] == 8
    assert image_metadata["image_height"] == 6
    assert (
        state_evidence["artifact_statuses"][2]["metadata"]["preview_error"]
        is True
    )
    assert "resolved_path" not in json.dumps(state_evidence, sort_keys=True)
    assert str(tmp_path) not in json.dumps(state_evidence, sort_keys=True)
    assert state_export_readiness["state"] == "blocked"
    assert state_export_readiness["ready"] is False
    assert state_export_readiness["canonical_evidence_health"] == "warning"
    assert state_export_readiness["canonical_evidence_health_reason"] == (
        "preview_error"
    )
    assert state_export_readiness["canonical_evidence_issue_total"] == 1
    assert state_export_readiness["reasons"] == [
        "canonical_evidence_artifact_health_warning",
        "workflow_not_ready",
    ]
    assert {
        "label": "canonical_evidence",
        "value": (
            "linked; artifacts=3/3; missing=0; preview_errors=1; "
            "health=warning; reason=preview_error; issues=1"
        ),
    } in state_result.preview_payload["context_chips"]
    assert {
        "label": "export_readiness",
        "value": (
            "blocked; ready=false; "
            "reasons=canonical_evidence_artifact_health_warning,workflow_not_ready; "
            "evidence=warning; evidence_reason=preview_error; issues=1"
        ),
    } in state_result.preview_payload["context_chips"]
    assert "canonical_evidence=linked" in state_result.message
    assert "export_readiness=blocked" in state_result.message

    context_evidence = context_result.preview_payload["snapshot"]["industrial"][
        "canonical_evidence"
    ]
    context_export_readiness = context_result.preview_payload["snapshot"][
        "industrial"
    ]["export_readiness"]
    assert (
        context_result.preview_payload["snapshot"]["workflow"]["workflow_ready"]
        is False
    )
    assert context_evidence == state_evidence
    assert context_export_readiness == state_export_readiness
    assert "resolved_path" not in json.dumps(context_evidence, sort_keys=True)
    assert str(tmp_path) not in json.dumps(context_evidence, sort_keys=True)
    assert "canonical_evidence=linked" in context_result.message
    assert "export_readiness=blocked" in context_result.message


def test_cv_state_redacts_invalid_canonical_evidence_artifact_refs(tmp_path):
    panel = _make_industrial_cv_panel_snapshot_source(
        plan=_make_industrial_plan(metric=True),
    )
    _attach_industrial_invalid_canonical_evidence(panel, tmp_path)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv", panel)

    state_result = runtime.preview_action(
        ActionRequest(kind="cv.explain_current_state")
    )

    state_evidence = state_result.preview_payload["cv_state"]["workspace"][
        "canonical_evidence"
    ]
    assert state_evidence["state"] == "degraded"
    assert state_evidence["hash_context_state"] == "invalid"
    assert state_evidence["task_card_hash"] == ""
    assert state_evidence["pipeline_spec_hash"] == "sha256:" + "b" * 64
    assert state_evidence["source_artifact_ref"] == "invalid_ref"
    assert state_evidence["artifact_status_counts"] == {
        "invalid_ref": 1,
        "present": 1,
    }
    assert state_evidence["artifact_issue_counts"] == {
        "invalid_ref": 1,
        "preview_error": 1,
    }
    assert state_evidence["artifact_issue_total"] == 2
    assert state_evidence["artifact_health"] == "blocked"
    assert state_evidence["artifact_health_reason"] == "invalid_ref"
    assert state_evidence["artifact_invalid_ref_count"] == 1
    assert state_evidence["artifact_preview_error_count"] == 1
    assert state_evidence["artifact_preview_kind_counts"] == {
        "artifact_ref_error": 1,
        "json_object": 1,
    }
    invalid_status = state_evidence["artifact_statuses"][1]
    assert invalid_status["artifact_ref"] == "invalid_ref"
    assert invalid_status["status"] == "invalid_ref"
    assert invalid_status["metadata"]["preview_kind"] == "artifact_ref_error"
    assert invalid_status["metadata"]["preview_error"] is True
    assert {
        "label": "canonical_evidence",
        "value": (
            "degraded; artifacts=1/2; missing=0; preview_errors=1; "
            "health=blocked; reason=invalid_ref; issues=2"
        ),
    } in state_result.preview_payload["context_chips"]
    assert str(tmp_path) not in json.dumps(state_evidence, sort_keys=True)
    assert "outside_source.json" not in json.dumps(state_evidence, sort_keys=True)


def test_cv_state_and_industrial_context_include_redacted_apply_preview():
    panel = _make_industrial_cv_panel_snapshot_source(
        plan=_make_industrial_plan(metric=True),
    )
    _attach_industrial_apply_preview(panel, unsupported_region=True)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv", panel)

    state_result = runtime.preview_action(
        ActionRequest(kind="cv.explain_current_state")
    )
    context_result = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )

    state_preview = state_result.preview_payload["cv_state"]["workspace"][
        "apply_preview"
    ]
    assert state_preview == {
        "available": True,
        "state": "invalid",
        "operation": "Industrial canonical markup apply",
        "target_kind": "element",
        "target_ref": "industrial_apply_element",
        "element_id": "industrial_apply_element",
        "feature_id": "",
        "markup_candidate_id": "industrial:assistant:apply",
        "decision_id": "review_assistant_apply_1",
        "cv_mode": "",
        "type_namespace": "",
        "type_catalog_id": "",
        "type_id": "",
        "create_elements": 0,
        "create_features": 0,
        "update_elements": 0,
        "update_features": 0,
        "delete_elements": 0,
        "delete_features": 0,
        "evidence_ref_count": 0,
        "blockers": ["unsupported_canonical_target_kind"],
        "duplicate_locations": [],
        "unsupported_canonical_target_kind": "region_id",
        "artifact_check_state": "",
        "artifact_health": "unknown",
        "artifact_health_reason": "unknown",
        "artifact_issue_total": 0,
        "artifact_issue_counts": {},
        "artifact_status_counts": {},
        "error_present": True,
    }
    assert {
        "label": "apply_preview",
        "value": (
            "invalid; blockers=unsupported_canonical_target_kind; "
            "health=unknown; reason=unknown; issues=0; error=true; "
            "target=region_id"
        ),
    } in state_result.preview_payload["context_chips"]
    assert "apply_preview=invalid" in state_result.message
    assert "unsupported_canonical_target_kind" in state_result.message

    context_preview = context_result.preview_payload["snapshot"]["industrial"][
        "apply_preview"
    ]
    assert context_preview == state_preview
    assert "apply_preview=invalid" in context_result.message
    assert "unsupported_canonical_target_kind" in context_result.message


def test_cv_state_apply_preview_redacts_path_like_identifiers():
    panel = _make_industrial_cv_panel_snapshot_source(
        plan=_make_industrial_plan(metric=True),
    )
    _attach_industrial_apply_preview(panel, unsafe_identifiers=True)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv", panel)

    state_result = runtime.preview_action(
        ActionRequest(kind="cv.explain_current_state")
    )
    context_result = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )

    state_preview = state_result.preview_payload["cv_state"]["workspace"][
        "apply_preview"
    ]
    assert state_preview["available"] is True
    assert state_preview["state"] == "blocked"
    assert state_preview["element_id"] == ""
    assert state_preview["markup_candidate_id"] == ""
    assert state_preview["decision_id"] == ""
    assert state_preview["cv_mode"] == ""
    assert state_preview["type_namespace"] == ""
    assert state_preview["type_catalog_id"] == ""
    assert state_preview["type_id"] == ""
    assert state_preview["blockers"] == [
        "cv_mode_mismatch",
        "type_catalog_id_mismatch",
    ]
    assert "C:/private" not in json.dumps(state_preview, sort_keys=True)
    assert "C:/private" not in state_result.message

    context_preview = context_result.preview_payload["snapshot"]["industrial"][
        "apply_preview"
    ]
    assert context_preview == state_preview
    assert "C:/private" not in json.dumps(context_preview, sort_keys=True)
    assert "C:/private" not in context_result.message


def test_cv_state_snapshot_message_uses_mode_runtime_readiness_for_mismatch():
    panel = _make_cv_panel_snapshot_source()
    panel.mw = SimpleNamespace(
        settings_manager=_FakeSettingsManager(
            {
                "cv.app_mode": "general",
                "selector.app_mode": "industrial",
            }
        )
    )
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    runtime.attach("cv", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.explain_current_state"))

    state = result.preview_payload["cv_state"]
    chips = result.preview_payload["context_chips"]
    assert state["app_mode"]["cv_mode"] == "general"
    assert state["app_mode"]["selector_mode"] == "industrial"
    assert state["app_mode"]["aligned"] is False
    assert state["app_mode"]["ready"] is False
    assert state["app_mode"]["cv_mode_profile"]["workflow_ready"] is True
    assert state["program_runtime"]["program_mode"] == ""
    assert state["program_runtime"]["program_mode_profile"] == {}
    assert state["program_runtime"]["ready"] is False
    assert {
        "source": "alignment",
        "code": "cv_selector_mode_mismatch",
        "cv_mode": "general",
        "selector_mode": "industrial",
        "severity": "error",
    } in state["app_mode"]["blocking_reasons"]
    assert {
        "label": "mode_runtime",
        "value": "ready=false; reason=cv_selector_mode_mismatch; blockers=2",
    } in chips
    assert {
        "label": "program_runtime",
        "value": "ready=false; reason=cv_selector_mode_mismatch; blockers=3",
    } in chips
    assert {
        "label": "selector_workflow",
        "value": "foundation; ready=false; reason=industrial_core_workflow_not_ready",
    } in chips
    assert {"label": "cv_workflow", "value": ""} not in chips
    assert "cv_mode=general" in result.message
    assert "mode_ready=false" in result.message
    assert "mode_reason=cv_selector_mode_mismatch" in result.message
    assert "program_ready=false" in result.message
    assert "program_reason=cv_selector_mode_mismatch" in result.message
    assert "workflow_ready=true" in result.message


def test_cv_state_snapshot_reports_mode_backend_missing_without_general_fallback():
    panel = _make_cv_panel_snapshot_source()
    del panel.mw
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.explain_current_state"))

    app_mode = result.preview_payload["cv_state"]["app_mode"]
    program_runtime = result.preview_payload["cv_state"]["program_runtime"]
    warnings = result.preview_payload["cv_state"]["warnings"]
    assert app_mode["cv_mode"] == ""
    assert program_runtime["program_mode"] == ""
    assert program_runtime["ready"] is False
    assert "cv_app_mode_settings_backend_missing" in app_mode["errors"]
    assert "selector_mode_settings_backend_missing" in app_mode["errors"]
    assert "cv.app_mode.settings_backend_missing" in warnings
    assert "selector.app_mode.settings_backend_missing" in warnings


def _make_cv_payload_inspection_panel_snapshot_source():
    from screen_selector.cv.methods.core.types import CVFrame

    panel = _make_cv_panel_snapshot_source()
    panel._pipeline_step_previews = [
        {
            "idx": 1,
            "id": "node_blur",
            "type": "preprocess_gaussian_blur",
            "title": "Blur",
            "family": "image_to_image",
            "status": "ok",
            "runtime_state": "ok",
            "ms": 3.5,
            "input_payloads": [
                {
                    "port_key": "image",
                    "kind": "image",
                    "summary": "input 100x50",
                    "available": True,
                    "debug": {"shape": [50, 100, 3], "dtype": "uint8"},
                }
            ],
            "output_payloads": [
                {
                    "port_key": "image",
                    "kind": "image",
                    "summary": "blurred 100x50",
                    "available": True,
                    "debug": {"shape": [50, 100, 3], "dtype": "uint8"},
                }
            ],
        }
    ]
    panel._pipeline_frame = CVFrame(
        metrics={
            "runtime": "advanced_method_flow",
            "method_flow_execution": "ok",
        },
        artifacts={
            "method_flow_edge_payloads": [
                {
                    "id": "edge_source_blur",
                    "source_node_title": "Source",
                    "source_port_key": "image",
                    "target_node_title": "Blur",
                    "target_port_key": "image",
                    "kind": "image",
                    "state": "available",
                    "summary": "input image",
                    "available": True,
                    "debug": {"shape": [50, 100, 3], "dtype": "uint8"},
                }
            ]
        },
    )
    return panel


def test_runtime_routes_cv_explain_task_without_llm(tmp_path):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    cv_panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv", cv_panel)
    context = cv_ui.build_cv_agent_context(cv_panel)

    response = runtime.accept_user_task(
        "объясни текущее состояние CV",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_current_state"
    assert response.diagnostics["status"] == "preview"
    assert "Текущее состояние CV" in response.answer
    assert "Edges" in response.answer
    rows = load_recent_history(tmp_path / "history.jsonl")
    assert rows[0]["event"] == "action_preview"
    assert rows[0]["action_kind"] == "cv.explain_current_state"


def test_cv_adapter_explain_method_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.explain_method"))

    assert result.preview_payload["method_summary"]["method"] == "Edges"
    assert result.preview_payload["method_summary"]["params_count"] == 2


def test_cv_adapter_explain_pipeline_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.explain_pipeline"))

    assert result.preview_payload["pipeline_summary"]["runtime_mode"] == "pipeline_graph"
    assert result.preview_payload["pipeline_summary"]["linear_steps"] == 2
    assert result.preview_payload["pipeline_summary"]["graph_nodes"] == 2


def test_cv_adapter_validate_pipeline_preview_reports_invalid_steps():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_invalid_cv_pipeline_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.validate_pipeline"))

    summary = result.preview_payload["pipeline_validation"]
    assert summary["status"] == "invalid"
    assert summary["invalid_steps"] >= 1
    assert any("Terminal step must be last." in item for item in summary["errors"])


def test_cv_adapter_explain_graph_validation_preview_reports_blockers():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_invalid_cv_graph_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.explain_graph_validation"))

    summary = result.preview_payload["graph_validation"]
    assert summary["compatible"] is False
    assert summary["finding_counts"]["blocker"] >= 1
    assert any("Unknown graph node type" in item["message"] for item in summary["findings"])


def test_cv_adapter_summarize_runtime_trace_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_runtime_trace_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.summarize_runtime_trace"))

    summary = result.preview_payload["runtime_trace_summary"]
    assert summary["runtime_kind"] == "linear_pipeline"
    assert summary["trace_len"] == 2
    assert summary["warning_steps"] == 1
    assert summary["issue_steps"] == 0
    assert summary["last_steps"][-1]["type"] == "contours_detect"


def test_cv_repro_runtime_trace_is_redacted_and_bounded():
    from ai_agent.adapters.cv import _metadata_only_runtime_trace

    panel = SimpleNamespace(
        _pipeline_step_previews=[
            {
                "idx": index,
                "id": f"private-node-{index}",
                "title": f"private title {index}",
                "type": "canny",
                "status": "ok",
                "issues": [{"code": "mask_input_missing", "message": "private"}],
                "warnings": ["private warning"],
            }
            for index in range(70)
        ]
    )

    rows = _metadata_only_runtime_trace(panel)

    assert len(rows) == 64
    assert rows[0]["idx"] == 6
    assert rows[-1]["idx"] == 69
    assert set(rows[0]) == {
        "idx",
        "type",
        "status",
        "ms",
        "issue_codes",
        "warning_count",
    }
    assert rows[0]["issue_codes"] == ["mask_input_missing"]
    assert rows[0]["warning_count"] == 1


def test_cv_adapter_explain_node_payload_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_payload_inspection_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.explain_node_payload",
            input_payload={"node_id": "node_blur"},
        )
    )

    payload = result.preview_payload
    assert payload["context_summary"]["input_payload_count"] == 1
    assert payload["context_summary"]["output_payload_count"] == 1
    assert payload["context_summary"]["node_type"] == "preprocess_gaussian_blur"
    assert "Payload details" in payload["payload_text"]
    assert "Inputs:" in payload["payload_text"]
    assert "Outputs:" in payload["payload_text"]
    assert "blurred 100x50" in payload["payload_text"]


def test_cv_adapter_explain_edge_payload_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_payload_inspection_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.explain_edge_payload",
            input_payload={"edge_id": "edge_source_blur"},
        )
    )

    payload = result.preview_payload
    assert payload["context_summary"]["kind"] == "image"
    assert payload["context_summary"]["source_node_title"] == "Source"
    assert payload["context_summary"]["target_node_title"] == "Blur"
    assert "Payload details" in payload["payload_text"]
    assert "Connection: Source:image -> Blur:image" in payload["payload_text"]
    assert "input image" in payload["payload_text"]


def test_cv_adapter_explain_result_artifacts_preview():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    cv_panel = _make_cv_payload_inspection_panel_snapshot_source()
    runtime.attach("cv_panel", cv_panel)

    result = runtime.preview_action(ActionRequest(kind="cv.explain_result_artifacts"))

    payload = result.preview_payload
    assert payload["outputs"]["has_mask"] is True
    assert payload["outputs"]["contours_count"] == 2
    assert payload["outputs"]["detections_count"] == 1
    assert payload["context_summary"]["metrics_count"] >= 2
    assert payload["context_summary"]["runtime_artifact_count"] >= 1
    assert any(item["key"] == "method_flow_edge_payloads" for item in payload["runtime_artifacts"])


def test_cv_adapter_export_repro_bundle_preview_and_apply(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    cv_panel = _make_cv_payload_inspection_panel_snapshot_source()
    cv_panel.mw = SimpleNamespace(
        settings_manager=_FakeSettingsManager(
            {
                "cv.app_mode": "industrial",
                "selector.app_mode": "industrial",
            }
        )
    )
    cv_panel.pipeline_editor = _GraphDraftPipelineEditorSpy()
    cv_panel.pipeline_editor._spec = _PipelineEditorSpy().get_spec()
    cv_panel._last_execution_recipe_hash = "ab" * 32
    cv_panel._pipeline_step_previews[0]["issues"] = [
        {
            "code": "mask_input_missing",
            "message": r"private source C:\users\example\frame.png",
            "details": {"source_text": "sensitive runtime text"},
        },
        "legacy message without a code",
    ]
    cv_panel._pipeline_step_previews[0]["warnings"] = [
        "private warning text"
    ]
    runtime.attach("cv_panel", cv_panel)
    request_payload = {"export_root": str(tmp_path / "cv_repro")}

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.export_repro_bundle",
            input_payload=request_payload,
        )
    )
    result = runtime.apply_action(
        ActionRequest(
            kind="cv.export_repro_bundle",
            input_payload=request_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.requires_confirmation is True
    assert preview.preview_payload["metadata_only"] is True
    assert preview.preview_payload["context_summary"]["graph_nodes"] >= 2
    assert preview.preview_payload["program_runtime"] == {
        "cv_mode": "industrial",
        "selector_mode": "industrial",
        "mode_runtime_ready": False,
        "program_mode": "industrial",
        "program_runtime_ready": False,
        "program_runtime_reason": "industrial_core_workflow_not_ready",
        "program_runtime_blockers": 2,
    }
    assert preview.preview_payload["context_summary"]["program_mode"] == "industrial"
    assert (
        preview.preview_payload["context_summary"]["program_runtime_ready"]
        is False
    )
    assert (
        preview.preview_payload["context_summary"]["program_runtime_reason"]
        == "industrial_core_workflow_not_ready"
    )
    assert "program=industrial" in preview.message
    assert "program_ready=false" in preview.message
    assert "reason=industrial_core_workflow_not_ready" in preview.message
    bundle_dir = Path(result.output_payload["bundle_dir"])
    assert bundle_dir.name == preview.preview_payload["bundle_name"]
    assert preview.preview_payload["bundle_name"] in preview.message
    assert bundle_dir.is_dir()
    assert (bundle_dir / "agent_cv_repro_manifest.json").is_file()
    assert (bundle_dir / "cv_state.json").is_file()
    assert (bundle_dir / "pipeline_spec.json").is_file()
    assert (bundle_dir / "graph_spec.json").is_file()
    assert (bundle_dir / "runtime_trace.json").is_file()
    assert (bundle_dir / "result_artifacts.json").is_file()
    manifest = json.loads(
        (bundle_dir / "agent_cv_repro_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["program_runtime"]["program_mode"] == "industrial"
    assert manifest["program_runtime"]["program_runtime_ready"] is False
    assert manifest["program_runtime"]["program_runtime_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    support = manifest["support_diagnostics"]
    from screen_selector.cv.pipeline.method_graph_ui.compiler import (
        compile_graph_spec,
    )
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        graph_spec_semantic_digest,
    )
    from screen_selector.cv.pipeline.models import (
        canonicalize_pipeline_spec,
        pipeline_spec_semantic_digest,
    )

    assert support["identity_scope"] == {
        "specs_and_plan": "current_authored_drafts",
        "recipe": "last_accepted_result",
    }
    assert support["digests"] == {
        "current_linear_spec_sha256": pipeline_spec_semantic_digest(
            canonicalize_pipeline_spec(cv_panel.pipeline_editor.get_spec())
        ),
        "current_graph_spec_sha256": graph_spec_semantic_digest(
            cv_panel.pipeline_editor.get_graph_spec()
        ),
        "current_graph_plan_sha256": compile_graph_spec(
            cv_panel.pipeline_editor.get_graph_spec()
        ).plan_digest,
        "last_accepted_recipe_sha256": "ab" * 32,
    }
    assert "mask_input_missing" in support["issue_codes"]
    assert "runtime_issue_uncoded" in support["issue_codes"]
    assert support["trace_summary"] == {
        "entries_total": 1,
        "entries_included": 1,
        "entries_omitted": 0,
        "status_counts": {"ok": 1},
        "warning_entries": 1,
        "issue_entries": 1,
    }
    runtime_trace = json.loads(
        (bundle_dir / "runtime_trace.json").read_text(encoding="utf-8")
    )
    assert runtime_trace == [
        {
            "idx": 1,
            "type": "preprocess_gaussian_blur",
            "status": "ok",
            "ms": 3.5,
            "issue_codes": [
                "mask_input_missing",
                "runtime_issue_uncoded",
            ],
            "warning_count": 1,
        }
    ]
    exported_support_text = json.dumps(
        {
            "manifest": manifest,
            "runtime_trace": runtime_trace,
        },
        ensure_ascii=False,
    )
    assert "private source" not in exported_support_text
    assert "sensitive runtime text" not in exported_support_text
    assert "private warning text" not in exported_support_text
    state = json.loads((bundle_dir / "cv_state.json").read_text(encoding="utf-8"))
    assert state["program_runtime"]["program_mode"] == "industrial"
    assert state["program_runtime"]["ready"] is False


def test_cv_adapter_list_snippets_filters_by_query():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_graph_draft_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.list_snippets",
            input_payload={"query": "ocr"},
        )
    )

    payload = result.preview_payload
    assert payload["context_summary"]["matched_count"] >= 2
    assert all(
        "ocr"
        in " ".join(
            [
                item["snippet_id"],
                item["title"],
                item["description"],
                " ".join(item["keywords"]),
            ]
        ).lower()
        for item in payload["snippets"]
    )


def test_cv_adapter_suggest_method_filters_by_output_kind():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_graph_draft_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.suggest_method",
            input_payload={"output_kind": "text"},
        )
    )

    payload = result.preview_payload
    assert payload["context_summary"]["returned_count"] >= 1
    assert all("text" in item["output_kinds"] for item in payload["suggestions"])
    assert any(item["step_type"] == "text_ocr" for item in payload["suggestions"])


def test_cv_adapter_suggest_method_uses_requested_cv_mode():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_graph_draft_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.suggest_method",
            input_payload={
                "cv_mode": "industrial",
                "query": "threshold",
            },
        )
    )

    payload = result.preview_payload
    step_types = {item["step_type"] for item in payload["suggestions"]}
    assert payload["filters"]["cv_mode"] == "industrial"
    assert "threshold_mask" in step_types
    assert "text_ocr" not in step_types


def test_cv_adapter_compare_methods_returns_descriptor_differences():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_graph_draft_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.compare_methods",
            input_payload={"methods": ["canny", "text_ocr"]},
        )
    )

    payload = result.preview_payload
    assert [item["step_type"] for item in payload["methods"]] == ["canny", "text_ocr"]
    assert payload["comparison"]["terminal_in_pipeline"]["text_ocr"] is True
    assert "preview" in payload["context_summary"]["shared_output_kinds"]


def test_cv_adapter_compare_methods_uses_current_program_mode():
    panel = _make_graph_draft_cv_panel_snapshot_source()
    panel.mw.settings_manager.values["cv.app_mode"] = "industrial"
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.compare_methods",
            input_payload={"methods": ["threshold_mask", "find_contours"]},
        )
    )

    assert result.error_code == ""
    assert [item["step_type"] for item in result.preview_payload["methods"]] == [
        "threshold_mask",
        "find_contours",
    ]


def test_cv_adapter_routes_industrial_validate_plan_to_mode_provider():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach(
        "cv_panel",
        _make_industrial_cv_panel_snapshot_source(plan=_make_industrial_plan()),
    )

    result = runtime.preview_action(ActionRequest(kind="cv.industrial.validate_plan"))

    assert result.status.value == "preview"
    assert result.preview_payload["cv_mode"] == "industrial"
    validation = result.preview_payload["validation"]
    assert validation["status"] == "invalid"
    assert any(
        item["code"] == "missing_world_transform"
        for item in validation["diagnostics"]
    )
    assert result.message.startswith("Industrial CV plan validation:")


def test_cv_adapter_blocks_industrial_validate_without_plan_context():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_industrial_cv_panel_snapshot_source())

    result = runtime.preview_action(ActionRequest(kind="cv.industrial.validate_plan"))

    assert result.status.value == "blocked"
    assert result.error_code == "agent.cv.industrial.context_missing"
    assert result.output_payload["cv_mode"] == "industrial"


def test_cv_adapter_applies_readonly_industrial_context_without_mutation():
    plan = _make_industrial_plan(metric=True)
    panel = _make_industrial_cv_panel_snapshot_source(plan=plan)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", panel)

    result = runtime.apply_action(ActionRequest(kind="cv.industrial.explain_context"))

    assert result.status.value == "applied"
    assert result.output_payload["cv_mode"] == "industrial"
    _assert_industrial_program_runtime_blocked(result.output_payload)
    snapshot = result.output_payload["snapshot"]
    assert snapshot["cv_mode"] == "industrial"
    assert snapshot["workflow"]["maturity"] == "foundation"
    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["workflow"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert snapshot["industrial"]["action_count"] == 1
    assert "maturity=foundation" in result.message
    assert "full_workflow=false" in result.message
    assert panel.industrial_cv_plan is plan


def test_cv_adapter_previews_and_applies_industrial_create_plan_draft():
    plan = _make_industrial_plan(metric=True)
    panel = _make_industrial_cv_panel_snapshot_source()
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]
    payload = {
        "draft_plan": plan.to_dict(),
        "expected_context_revision": revision,
    }

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.create_plan_draft",
            input_payload=payload,
        )
    )
    blocked = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.create_plan_draft",
            input_payload=payload,
            preview_token=preview.preview_token,
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.create_plan_draft",
            input_payload=payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.requires_confirmation is True
    assert blocked.status.value == "blocked"
    assert applied.status.value == "applied"
    assert panel.industrial_cv_plan.to_dict() == plan.to_dict()
    assert applied.output_payload["revert_token"]["previous_plan"] is None

    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status.value == "applied"
    assert getattr(panel, "industrial_cv_plan", None) is None


def test_cv_adapter_previews_and_applies_industrial_preset_plan_draft():
    import numpy as np

    panel = _make_industrial_cv_panel_snapshot_source()
    image = np.zeros((64, 80, 3), dtype=np.uint8)
    image[12:30, 14:32] = 255
    panel.industrial_cv_input_frames = {"frame": image}
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]
    payload = {
        "natural_language_task": "Count the parts in the selected area.",
        "expected_context_revision": revision,
        "task_card": {
            "task_id": "count_parts_in_roi",
            "source_ref": "frame",
            "goal": "Find and count parts in the selected area.",
            "target_type": "PART",
            "roi": {
                "space": "image_px",
                "x": 4,
                "y": 6,
                "width": 40,
                "height": 30,
            },
        },
    }

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.create_preset_plan_draft",
            input_payload=payload,
        )
    )

    assert preview.status.value == "preview"
    assert preview.requires_confirmation is True
    assert preview.preview_payload["preset"]["preset_id"] == "count_parts"
    assert preview.preview_payload["preset_selection"]["state"] == "selected"
    assert preview.preview_payload["preset_selection"][
        "selected_preset_id"
    ] == "count_parts"
    assert preview.preview_payload["dry_run"]["state"] == "ready"
    assert preview.preview_payload["dry_run"]["can_apply_plan"] is True
    assert preview.preview_payload["dry_run"]["effects"] == {
        "side_effect_steps_allowed": False,
        "run_persisted": False,
        "plan_applied": False,
        "canonical_markup_mutated": False,
    }
    assert getattr(panel, "industrial_cv_plan", None) is None
    assert preview.preview_payload["pipeline_specs"][0]["pipeline_spec"][
        "cv_mode"
    ] == "industrial"

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.create_preset_plan_draft",
            input_payload=payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status.value == "applied"
    assert applied.output_payload["dry_run"]["state"] == "ready"
    assert getattr(panel, "industrial_cv_plan_dry_run_preview", None) is None
    assert panel.industrial_cv_plan.metadata["preset_id"] == "count_parts"
    assert panel.industrial_cv_plan.metadata["task_card"]["task_id"] == (
        "count_parts_in_roi"
    )
    assert panel.industrial_cv_plan.metadata["task_card_hash"].startswith(
        "sha256:"
    )
    assert applied.output_payload["revert_token"]["previous_plan"] is None

    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status.value == "applied"
    assert getattr(panel, "industrial_cv_plan", None) is None


def test_cv_adapter_blocks_industrial_preset_plan_without_dry_run_inputs():
    panel = _make_industrial_cv_panel_snapshot_source()
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.industrial.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.create_preset_plan_draft",
            input_payload={
                "preset_id": "count_parts",
                "expected_context_revision": revision,
                "task_card": {
                    "task_id": "missing-source",
                    "source_ref": "frame",
                    "goal": "Count parts.",
                    "target_type": "PART",
                    "roi": {
                        "space": "image_px",
                        "x": 0,
                        "y": 0,
                        "width": 20,
                        "height": 20,
                    },
                },
            },
        )
    )

    assert preview.status.value == "blocked"
    assert preview.error_code == "agent.cv.industrial.dry_run_input_invalid"
    assert preview.output_payload["dry_run"]["state"] == "blocked"
    assert getattr(panel, "industrial_cv_plan", None) is None


def test_cv_adapter_blocks_industrial_mutating_actions_when_policy_gate_is_disabled():
    plan = _make_industrial_plan(metric=True)
    panel = _make_industrial_cv_panel_snapshot_source()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(
        {"ai_agent.policy.cv_mode_plan_mutation_enabled": False}))
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.create_plan_draft",
            input_payload={
                "draft_plan": plan.to_dict(),
                "expected_context_revision": "sha256:" + "0" * 64,
            },
        )
    )

    assert result.status.value == "blocked"
    assert result.error_code == "agent.policy_disabled"
    assert result.output_payload["policy_gate"] == "cv_mode_plan_mutation"
    assert getattr(panel, "industrial_cv_plan", None) is None


def test_cv_adapter_applies_industrial_patch_plan_draft_with_revision_and_revert():
    original = _make_industrial_plan(metric=True)
    replacement_payload = original.to_dict()
    replacement_payload["plan_id"] = "assistant-industrial-plan-v2"
    panel = _make_industrial_cv_panel_snapshot_source(plan=original)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.industrial.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.patch_plan_draft",
            input_payload={
                "draft_plan": replacement_payload,
                "expected_context_revision": revision,
            },
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.patch_plan_draft",
            input_payload={
                "draft_plan": replacement_payload,
                "expected_context_revision": revision,
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.requires_confirmation is True
    assert applied.status.value == "applied"
    assert panel.industrial_cv_plan.plan_id == "assistant-industrial-plan-v2"
    assert applied.output_payload["revert_token"]["previous_plan"] == original.to_dict()

    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status.value == "applied"
    assert panel.industrial_cv_plan.to_dict() == original.to_dict()


def test_cv_adapter_rejects_industrial_patch_plan_draft_with_stale_revision():
    original = _make_industrial_plan(metric=True)
    replacement_payload = original.to_dict()
    replacement_payload["plan_id"] = "assistant-industrial-plan-v2"
    panel = _make_industrial_cv_panel_snapshot_source(plan=original)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.patch_plan_draft",
            input_payload={
                "draft_plan": replacement_payload,
                "expected_context_revision": "sha256:" + "0" * 64,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.context_stale"
    assert panel.industrial_cv_plan.to_dict() == original.to_dict()


def test_cv_adapter_previews_and_applies_industrial_candidate_decision_draft():
    plan = _make_industrial_plan(metric=True)
    run = _make_industrial_run(plan)
    panel = _make_industrial_cv_panel_snapshot_source(plan=plan, run=run)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.industrial.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    draft = _industrial_review_draft_payload()

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.create_review_draft",
            input_payload={
                "review_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.create_review_draft",
            input_payload={
                "review_draft": draft,
                "expected_context_revision": revision,
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.requires_confirmation is True
    assert applied.status.value == "applied"
    assert applied.output_payload["review_draft"]["decision"] == "accepted"
    assert panel.industrial_cv_review_draft.decision == "accepted"


def test_cv_adapter_blocks_industrial_export_draft_until_workflow_is_ready():
    plan = _make_industrial_plan(metric=True)
    run = _make_industrial_run(plan)
    panel = _make_industrial_cv_panel_snapshot_source(plan=plan, run=run)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.industrial.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    draft = _industrial_export_draft_payload()

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.industrial.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    assert preview.status.value == "blocked"
    assert preview.error_code == "agent.cv.industrial.workflow_not_ready"
    _assert_industrial_program_runtime_blocked(preview.output_payload)
    assert applied.status.value == "blocked"
    assert applied.error_code == "agent.cv.industrial.workflow_not_ready"
    assert applied.output_payload["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    _assert_industrial_program_runtime_blocked(applied.output_payload)
    assert getattr(panel, "industrial_cv_export_draft", None) is None


def test_cv_adapter_applies_industrial_canonical_markup_patch_draft():
    import cv2
    import numpy as np

    from screen_selector.cv.industrial.domain.actions import (
        IndustrialAction,
        IndustrialActionStep,
    )
    from screen_selector.cv.industrial.domain.coordinates import SpatialContract
    from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
    from screen_selector.cv.industrial.domain.markup import (
        map_industrial_run_to_markup_refs,
    )
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
    from screen_selector.cv.industrial.execution.runner import (
        IndustrialCvPlanRunner,
        IndustrialCvPlanRunnerConfig,
    )

    image = np.zeros((96, 128, 3), dtype=np.uint8)
    cv2.rectangle(image, (18, 20), (64, 60), (255, 255, 255), -1)
    plan = IndustrialCvPlan(
        plan_id="industrial-adapter-markup-plan",
        spatial=SpatialContract(mm_per_pixel=0.5),
        actions=(
            IndustrialAction(
                action_id="ia-markup",
                action_type="measure_component",
                source_ref="frame",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="components",
                        step_type="connected_components",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"selection_policy": "largest"},
                    ),
                ),
            ),
        ),
    )
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": image}),
    ).run
    ref = next(
        item
        for item in map_industrial_run_to_markup_refs(run).refs
        if item.evidence_kind == "component"
    )
    review = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_industrial_adapter",
        "run_id": run.run_id,
        "artifact_ref": "artifacts/components.jsonl",
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
        "notes": "Promote adapter component.",
    }
    panel = _make_industrial_cv_panel_snapshot_source(plan=plan, run=run)
    runtime = AIAgentRuntime(settings_manager=_industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.industrial.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]

    reviewed_preview = runtime.preview_action(ActionRequest(
            kind="cv.industrial.prepare_markup_promotion_patch",
            input_payload={'markup_refs_ref': 'artifacts/markup_refs.json', 'target_ref': 'industrial_component_adapter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'review': review}),
            confirmed=False,
        ))
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.industrial.prepare_markup_promotion_patch",
            input_payload={'markup_refs_ref': 'artifacts/markup_refs.json', 'target_ref': 'industrial_component_adapter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'review': review}),
            confirmed=True,
            preview_token=reviewed_preview.preview_token,
        )
    )

    assert applied.status.value == "applied"
    patch = applied.output_payload["promotion_patch"]
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert panel.industrial_cv_markup_promotion_patch["markup_candidate_id"] == (
        ref.markup_candidate_id
    )


def test_cv_adapter_dispatches_general_image_create_markup_refs():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.general.create_markup_refs",
            input_payload={
                "source_id": "general_adapter_source",
                "artifact_ref": "artifacts/general_candidates.json",
                "candidates": [
                    {
                        "candidate_id": "general_object",
                        "evidence_kind": "object_detection",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    assert result.status.value == "preview"
    assert result.preview_payload["cv_mode"] == "general"
    markup_refs = result.preview_payload["markup_refs"]
    assert markup_refs["type_catalog_id"] == "general_image"
    assert markup_refs["refs"][0]["type_id"] == "OBJECT"


def test_cv_adapter_dispatches_gui_automation_create_markup_refs():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_panel_snapshot_source())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.gui_automation.create_markup_refs",
            input_payload={
                "source_id": "gui_adapter_source",
                "artifact_ref": "artifacts/gui_candidates.json",
                "candidates": [
                    {
                        "candidate_id": "save_button",
                        "evidence_kind": "click_target",
                        "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                    }
                ],
            },
        )
    )

    assert result.status.value == "preview"
    assert result.preview_payload["cv_mode"] == "gui_automation"
    markup_refs = result.preview_payload["markup_refs"]
    assert markup_refs["type_catalog_id"] == "gui_automation"
    assert markup_refs["refs"][0]["type_id"] == "REGION"


def test_cv_adapter_general_image_review_draft_preview_requires_confirmation():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_general_adapter",
        "source_id": "general_adapter_source",
        "markup_candidate_id": "candidate_general_adapter",
        "type_catalog_id": "general_image",
        "type_id": "OBJECT",
        "decision": "accepted",
    }
    context = runtime.preview_action(
        ActionRequest(
            kind="cv.general.explain_context",
            input_payload={}, context=AgentContextSnapshot(source="cv", metadata={'review': review}),
        )
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.general.create_review_draft",
            input_payload={
                "review_draft": review,
                "expected_context_revision": revision,
            },
        )
    )
    blocked = runtime.apply_action(
        ActionRequest(
            kind="cv.general.create_review_draft",
            input_payload={
                "review_draft": review,
                "expected_context_revision": revision,
            },
            preview_token=preview.preview_token,
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.general.create_review_draft",
            input_payload={
                "review_draft": review,
                "expected_context_revision": revision,
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.requires_confirmation is True
    assert blocked.status.value == "blocked"
    assert blocked.requires_confirmation is True
    assert applied.status.value == "applied"
    assert applied.output_payload["revert_token"]["previous_draft"] is None
    assert panel.general_image_cv_review_draft["decision_id"] == "review_general_adapter"

    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status.value == "applied"
    assert getattr(panel, "general_image_cv_review_draft", None) is None


def test_cv_adapter_gui_automation_promotion_patch_applies_and_reverts():
    from screen_selector.cv.mode_markup import (
        ModeMarkupRefPackage,
        make_mode_markup_ref,
    )

    ref = make_mode_markup_ref(
        source_id="gui_adapter_source",
        catalog_id="gui_automation",
        type_value="REGION",
        evidence_kind="click_target",
        evidence_id="save_button",
        source_artifact_ref="artifacts/gui_candidates.json",
        geometry={
            "type": "bbox",
            "space": "frame_px",
            "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
        },
    )
    package = ModeMarkupRefPackage(
        source_id="gui_adapter_source",
        type_catalog_id="gui_automation",
        refs=(ref,),
    )
    review = {
        "schema_version": "cv-mode-markup-review-decision.v2",
        "decision_id": "review_gui_adapter",
        "source_id": "gui_adapter_source",
        "artifact_ref": "artifacts/gui_candidates.json",
        "markup_candidate_id": ref.markup_candidate_id,
        "type_catalog_id": "gui_automation",
        "type_id": "REGION",
        "decision": "accepted",
    }
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(
            kind="cv.gui_automation.explain_context",
            input_payload={}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict(), 'review': review}),
        )
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    reviewed_preview = runtime.preview_action(ActionRequest(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            input_payload={'markup_refs_ref': 'sources/gui_adapter_source/artifacts/markup_refs.json', 'target_ref': 'save_button_adapter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict(), 'review': review}),
            confirmed=False,
        ))
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            input_payload={'markup_refs_ref': 'sources/gui_adapter_source/artifacts/markup_refs.json', 'target_ref': 'save_button_adapter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict(), 'review': review}),
            confirmed=True,
            preview_token=reviewed_preview.preview_token,
        )
    )

    assert applied.status.value == "applied"
    assert panel.gui_automation_cv_markup_promotion_patch["element_id"] == (
        "save_button_adapter"
    )
    assert panel.gui_automation_cv_markup_promotion_patch == reviewed_preview.preview_payload["promotion_patch"]
    assert (
        panel.gui_automation_cv_markup_promotion_patch["markup_refs_ref"]
        == "sources/gui_adapter_source/artifacts/markup_refs.json"
    )
    assert (
        panel.gui_automation_cv_markup_promotion_patch["operations"][0]["payload"][
            "properties"
        ]["mode_package_ref"]
        == "sources/gui_adapter_source/artifacts/markup_refs.json"
    )
    assert applied.output_payload["revert_token"]["previous_draft"] is None

    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status.value == "applied"
    assert getattr(panel, "gui_automation_cv_markup_promotion_patch", None) is None


def test_cv_adapter_ground_robotics_promotion_patch_is_blocked_while_mode_is_deferred():
    from screen_selector.cv.ground_robotics.domain.markup import (
        map_ground_robotics_evidence_to_markup_refs,
    )

    package = map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_adapter",
                    "frame_id": "frame_1",
                    "bbox": {"x": 4, "y": 6, "w": 12, "h": 14},
                }
            ]
        },
        source_id="ground_adapter_source",
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_adapter",
        "source_id": "ground_adapter_source",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
    }
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.explain_context",
            input_payload={}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict(), 'review': review}),
        )
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.ground_robotics.prepare_markup_promotion_patch",
            input_payload={'markup_refs_ref': 'sources/ground_adapter_source/artifacts/markup_refs.json', 'element_id': 'ground_obstacle_adapter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict(), 'review': review}),
            confirmed=True,
        )
    )

    _assert_ground_robotics_workflow_not_ready(applied)
    assert getattr(panel, "ground_robotics_cv_markup_promotion_patch", None) is None


def test_cv_adapter_ground_robotics_review_draft_is_blocked_while_mode_is_deferred():
    from screen_selector.cv.ground_robotics.domain.markup import (
        map_ground_robotics_evidence_to_markup_refs,
    )

    package = map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_adapter",
                    "frame_id": "frame_1",
                    "bbox": {"x": 4, "y": 6, "w": 12, "h": 14},
                }
            ]
        },
        source_id="ground_adapter_source",
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_adapter_mismatch",
        "source_id": "other_ground_source",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
    }
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.explain_context",
            input_payload={}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict()}),
        )
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.create_review_draft",
            input_payload={'review_draft': review, 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'markup_refs': package.to_dict()}),
        )
    )

    _assert_ground_robotics_workflow_not_ready(result)
    assert getattr(panel, "ground_robotics_cv_review_draft", None) is None


def test_cv_adapter_ground_robotics_create_plan_draft_is_blocked_while_mode_is_deferred():
    plan = _make_ground_robotics_plan()
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.create_plan_draft",
            input_payload={"draft_plan": plan},
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.ground_robotics.create_plan_draft",
            input_payload={"draft_plan": plan},
            confirmed=True,
        )
    )

    assert preview.status.value == "blocked"
    assert preview.error_code == "agent.cv.domain_action_unavailable"
    assert applied.status.value == "blocked"
    assert applied.error_code == "agent.cv.domain_action_unavailable"
    assert getattr(panel, "ground_robotics_cv_plan", None) is None


def test_cv_adapter_ground_robotics_create_plan_draft_sensor_mismatch_is_blocked_while_mode_is_deferred():
    plan = _make_ground_robotics_plan()
    plan["sensor_bundle_ref"] = "sources/other_ground_adapter/sensor_bundle.json"
    plan["actions"][0][
        "source_bundle_ref"
    ] = "sources/other_ground_adapter/sensor_bundle.json"
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
    }
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.create_plan_draft",
            input_payload={"draft_plan": plan},
        )
    )

    assert result.status.value == "blocked"
    assert result.error_code == "agent.cv.domain_action_unavailable"
    assert getattr(panel, "ground_robotics_cv_plan", None) is None


def test_cv_adapter_ground_robotics_patch_plan_draft_is_blocked_while_mode_is_deferred():
    original = _make_ground_robotics_plan()
    replacement = _make_ground_robotics_plan()
    replacement["plan_id"] = "assistant-ground-plan-v2"
    replacement["actions"][0]["steps"].append(
        {"step_id": "extract", "step_type": "extract_contours"}
    )
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_plan = original
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.ground_robotics.patch_plan_draft",
            input_payload={
                "draft_plan": replacement,
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    _assert_ground_robotics_workflow_not_ready(applied)
    assert panel.ground_robotics_cv_plan == original


def test_cv_adapter_ground_robotics_export_draft_is_blocked_while_mode_is_deferred():
    draft = _make_ground_robotics_export_draft()
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.ground_robotics.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    _assert_ground_robotics_workflow_not_ready(applied)
    assert getattr(panel, "ground_robotics_cv_export_draft", None) is None


def test_cv_adapter_ground_robotics_export_draft_sensor_mismatch_is_blocked_while_mode_is_deferred():
    draft = _make_ground_robotics_export_draft()
    draft["sensor_bundle_ref"] = "sources/other_ground_adapter/sensor_bundle.json"
    draft["source_refs"] = ["sources/other_ground_adapter/sensor_bundle.json"]
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
    }
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )

    _assert_ground_robotics_workflow_not_ready(result)
    assert getattr(panel, "ground_robotics_cv_export_draft", None) is None


def test_cv_adapter_ground_robotics_export_draft_source_ref_check_is_blocked_while_mode_is_deferred():
    draft = _make_ground_robotics_export_draft()
    draft["source_refs"] = ["sources/other_ground_adapter/sensor_bundle.json"]
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
    }
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )

    _assert_ground_robotics_workflow_not_ready(result)
    assert getattr(panel, "ground_robotics_cv_export_draft", None) is None


def test_cv_adapter_ground_robotics_export_draft_mcap_check_is_blocked_while_mode_is_deferred():
    draft = _make_ground_robotics_export_draft()
    draft.setdefault("metadata", {})["requested_formats"] = ["mcap"]
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )
    revision = context.preview_payload["snapshot"]["context_revision"]

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.ground_robotics.prepare_export_draft",
            input_payload={'export_draft': draft, 'requested_formats': ['mcap'], 'expected_context_revision': revision},
        )
    )

    _assert_ground_robotics_workflow_not_ready(result)
    assert getattr(panel, "ground_robotics_cv_export_draft", None) is None


def test_cv_adapter_ground_robotics_explain_context_includes_mcap_preflight():
    runtime = AIAgentRuntime(settings_manager=_ground_robotics_policy_settings())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_mcap_preflight = {
        "run_id": "ground_adapter_run",
        "run_ref": "runs/ground_adapter_run/run.json",
        "available": False,
        "capability": {
            "backend_id": "ground_robotics_mcap_writer_scaffold",
            "reason": "mcap_schema_channel_serialization_not_implemented",
        },
        "preflight": {
            "channels": [{"topic": "/tf", "schema_name": "tf2_msgs/TFMessage"}],
            "missing_serializers": ["trajectory"],
        },
    }
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_context")
    )

    summary = result.preview_payload["snapshot"]["ground_robotics"]["mcap_preflight"]
    assert summary["available"] is False
    assert summary["backend_id"] == "ground_robotics_mcap_writer_scaffold"
    assert summary["missing_serializers"] == ["trajectory"]


def test_cv_adapter_ground_robotics_summarize_run_uses_panel_context():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_run = {
        "cv_mode": "ground_robotics",
        "run_id": "ground_adapter_run",
        "status": "needs_review",
        "artifact_refs": {"obstacles": "artifacts/obstacles.jsonl"},
        "outputs": {"obstacles": [{"obstacle_id": "obs_adapter"}]},
    }
    panel.ground_robotics_cv_review_decision = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_adapter_summary",
        "source_id": "ground_adapter_source",
        "artifact_ref": "artifacts/obstacles.jsonl",
        "markup_candidate_id": "ground_robotics:ground_adapter_source:obstacle:obs_adapter",
        "decision": "accepted",
    }
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.summarize_run")
    )

    assert result.status.value == "preview"
    assert result.preview_payload["run_summary"]["run_id"] == "ground_adapter_run"
    assert result.preview_payload["run_summary"]["obstacle_count"] == 1
    assert result.preview_payload["run_summary"]["review_state"] == "accepted"
    assert "Ground robotics CV run summary" in result.message


def test_cv_adapter_ground_robotics_validate_sensor_contracts_uses_panel_context():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_sensor_context = {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/ground_adapter/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            }
        ],
        "time_contract": {
            "clock_domains": ["robot_clock"],
            "sync_status": "ok",
            "max_delta_ns": 2000000,
        },
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map", "camera_front"],
            "missing_edges": [],
            "stale_edges": [],
            "source_ref": "artifacts/tf_tree.json",
        },
        "calibration_status": "valid",
        "robot_geometry_ref": "artifacts/robot_geometry.json",
        "depth_scale_type": "metric",
    }
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.validate_sensor_contracts")
    )

    validation = result.preview_payload["validation"]
    assert result.status.value == "preview"
    assert validation["status"] == "ok"
    assert validation["stream_count"] == 1
    assert "Ground robotics sensor contracts" in result.message


def test_cv_adapter_ground_robotics_validate_sensor_contracts_loads_persisted_context(tmp_path):
    from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_adapter_sensor_context",
    )
    sensor_context = {
        "cv_mode": "ground_robotics",
        "source_id": "ground_adapter_source",
        "sensor_bundle_ref": "sources/ground_adapter_source/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            }
        ],
        "time_contract": {"clock_domains": ["robot_clock"], "sync_status": "ok"},
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map", "camera_front"],
            "missing_edges": [],
            "stale_edges": [],
            "source_ref": "artifacts/tf_tree.json",
        },
        "calibration_status": "valid",
    }
    store.persist_sensor_context_evidence(
        source_id="ground_adapter_source",
        sensor_context=sensor_context,
    )
    panel.ground_robotics_cv_store_root = store.root
    panel.ground_robotics_cv_session_id = "session_ground_adapter_sensor_context"
    panel.ground_robotics_cv_source_id = "ground_adapter_source"
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.validate_sensor_contracts")
    )

    validation = result.preview_payload["validation"]
    assert result.status.value == "preview"
    assert validation["status"] == "ok"
    assert panel.ground_robotics_cv_sensor_context == {
        **sensor_context,
        "schema_version": "ground-robotics-sensor-bundle.v1",
    }
    assert panel.ground_robotics_cv_sensor_context_ref == (
        "sources/ground_adapter_source/sensor_bundle.json"
    )


def test_cv_adapter_ground_robotics_validate_sensor_contracts_loads_latest_context(tmp_path):
    from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_adapter_latest_sensor_context",
    )
    sensor_context = {
        "cv_mode": "ground_robotics",
        "source_id": "ground_adapter_latest_source",
        "sensor_bundle_ref": "sources/ground_adapter_latest_source/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            }
        ],
        "time_contract": {"clock_domains": ["robot_clock"], "sync_status": "ok"},
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map"],
            "missing_edges": [],
            "stale_edges": [],
        },
        "calibration_status": "valid",
    }
    source_ref = store.persist_sensor_context_evidence(
        source_id="ground_adapter_latest_source",
        sensor_context=sensor_context,
    )
    panel.ground_robotics_cv_store_root = store.root
    panel.ground_robotics_cv_session_id = "session_ground_adapter_latest_sensor_context"
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.validate_sensor_contracts")
    )

    assert result.status.value == "preview"
    assert result.preview_payload["validation"]["status"] == "ok"
    assert panel.ground_robotics_cv_source_id == "ground_adapter_latest_source"
    assert panel.ground_robotics_cv_sensor_context_ref == source_ref


def test_cv_adapter_ground_robotics_validate_sensor_contracts_requires_source_selection(
    tmp_path,
):
    from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_adapter_ambiguous_sensor_context",
    )
    first = {
        "cv_mode": "ground_robotics",
        "source_id": "ground_adapter_source_a",
        "sensor_bundle_ref": "sources/ground_adapter_source_a/sensor_bundle.json",
        "streams": [],
        "time_contract": {"clock_domains": ["robot_clock"], "sync_status": "ok"},
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map"],
            "missing_edges": [],
            "stale_edges": [],
        },
        "calibration_status": "valid",
    }
    second = {
        **first,
        "source_id": "ground_adapter_source_b",
        "sensor_bundle_ref": "sources/ground_adapter_source_b/sensor_bundle.json",
    }
    store.persist_sensor_context_evidence(
        source_id="ground_adapter_source_a",
        sensor_context=first,
    )
    store.persist_sensor_context_evidence(
        source_id="ground_adapter_source_b",
        sensor_context=second,
    )
    panel.ground_robotics_cv_store_root = store.root
    panel.ground_robotics_cv_session_id = (
        "session_ground_adapter_ambiguous_sensor_context"
    )
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.validate_sensor_contracts")
    )

    assert result.status.value == "failed"
    assert result.error_code == (
        "agent.cv.ground_robotics.sensor_contract_invalid"
    )
    assert not hasattr(panel, "ground_robotics_cv_source_id")
    assert not hasattr(panel, "ground_robotics_cv_sensor_context_ref")


def test_cv_adapter_ground_robotics_explain_map_uses_panel_run_context():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_run = {
        "cv_mode": "ground_robotics",
        "run_id": "ground_adapter_map",
        "map_state": "ready",
        "artifact_refs": {"map": "artifacts/map.json"},
        "outputs": {
            "map_summary": {
                "map_id": "map_adapter",
                "frame_id": "map",
                "resolution": 0.1,
                "unknown_policy": "preserve_unknown",
                "unknown_cell_count": 7,
            }
        },
    }
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(kind="cv.ground_robotics.explain_map")
    )

    summary = result.preview_payload["map_summary"]
    assert result.status.value == "preview"
    assert summary["map_id"] == "map_adapter"
    assert summary["unknown_policy"] == "preserve_unknown"
    assert summary["artifact_refs"] == ["artifacts/map.json"]
    assert "Ground robotics map" in result.message


def test_cv_adapter_generic_mode_promotion_rejects_missing_patch_payload():
    adapter = CVAgentAdapter(
        _make_cv_panel_snapshot_source(),
        provider_registry=_FakeModeProviderRegistry(
            _FakeModeProvider({"kind": "cv.gui_automation.prepare_markup_promotion_patch"})
        ),
    )
    spec = ActionSpec(
        kind="cv.gui_automation.prepare_markup_promotion_patch",
        competence="cv",
        title="Prepare GUI automation markup promotion patch",
        permission_required=True,
    )

    request = ActionRequest(kind=spec.kind, confirmed=True)
    preview = adapter.preview(request, spec)
    result = adapter.apply(
        replace(request, preview_token=preview.preview_token), spec)


    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.mode_draft_invalid"
    assert "promotion_patch" in result.message


def test_cv_adapter_generic_mode_promotion_reports_setter_failure(monkeypatch):
    from screen_selector.cv.panel import gui_automation_workspace as workspace

    panel = SimpleNamespace()

    def refresh(panel):
        if panel.gui_automation_cv_markup_promotion_patch:
            raise RuntimeError("setter boom")

    monkeypatch.setattr(workspace, "refresh_gui_automation_cv_workspace", refresh)

    adapter = CVAgentAdapter(
        panel,
        provider_registry=_FakeModeProviderRegistry(
            _FakeModeProvider(
                {
                    "kind": "cv.gui_automation.prepare_markup_promotion_patch",
                    "context_revision": "sha256:" + "0" * 64,
                    "promotion_patch": {
                        "schema_version": "cv-mode-markup-promotion.v1",
                        "element_id": "save_button_adapter",
                    },
                }
            )
        ),
    )
    spec = ActionSpec(
        kind="cv.gui_automation.prepare_markup_promotion_patch",
        competence="cv",
        title="Prepare GUI automation markup promotion patch",
        permission_required=True,
    )

    request = ActionRequest(kind=spec.kind, confirmed=True)
    preview = adapter.preview(request, spec)
    result = adapter.apply(
        replace(request, preview_token=preview.preview_token), spec)


    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.mode_apply_draft_failed"
    assert "setter boom" in result.message
    assert panel.gui_automation_cv_markup_promotion_patch is None
    assert panel.gui_automation_cv_markup_promotion_patch_outcome is None
