from __future__ import annotations

import copy
from dataclasses import replace
import hashlib
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest
from runtime.qt_jobs import CancellationToken, JobCancelled, JobRequest

from screen_selector.cv.async_ops import processing as cv_processing
from screen_selector.cv.async_ops.processing import execute_cv_apply_request
from screen_selector.cv.panel.apply_handler import (
    _build_result_ready_payload,
    capture_apply_request,
    _remember_accepted_apply_identity,
)
from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
)
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import (
    CVPanelInputSnapshot,
    LocalCVPanelSettingsPort,
)
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.models import (
    deserialize_graph_spec_strict,
    GraphOutputBinding,
    GraphSpec,
    graph_spec_semantic_digest,
    new_graph_edge,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.graph_recipe import (
    build_graph_execution_recipe,
)
from screen_selector.cv.pipeline import engine as pipeline_engine
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    StepSpec,
    deserialize_pipeline_spec_strict,
)
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionRecipeGraph,
)
from screen_selector.cv.result_store.recipe_persistence import (
    CVRecipePersistenceError,
    load_codegen_recipe_ir_from_run,
    load_verified_recipe_for_run,
    terminal_recipe_node_id,
)
from screen_selector.cv.result_store.contracts import ResultManifest
from screen_selector.cv.result_store.store import save_result
from screen_selector.cv.results import cv_saver
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from project_core import canonical_json_bytes
from project_core.storage import ArtifactStore

from test_cv_panel_roles import _presentation


def _branched_graph(*, condition: bool = True) -> GraphSpec:
    return GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="result"),
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "const_bool",
                node_id="condition",
                params={"value": condition},
            ),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.5},
            ),
            build_graph_node("if_image", node_id="branch"),
            build_graph_node("merge_image", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge(
                "source",
                "image",
                "gamma",
                "image",
                edge_id="edge-source-gamma",
            ),
            new_graph_edge(
                "condition",
                "value",
                "branch",
                "condition",
                edge_id="edge-condition-branch",
            ),
            new_graph_edge(
                "gamma",
                "image",
                "branch",
                "true_image",
                edge_id="edge-gamma-branch",
            ),
            new_graph_edge(
                "source",
                "image",
                "branch",
                "false_image",
                edge_id="edge-source-branch",
            ),
            new_graph_edge(
                "branch",
                "image",
                "merge",
                "images",
                edge_id="edge-branch-merge",
            ),
            new_graph_edge(
                "source",
                "image",
                "merge",
                "images",
                edge_id="edge-source-merge",
                input_order=1,
            ),
            new_graph_edge(
                "merge",
                "image",
                "result",
                "image",
                edge_id="edge-merge-result",
            ),
        ],
        cv_mode="general",
        execution_family="frame",
    )


def _capture_graph_request(graph: GraphSpec | None, *, pipeline_spec=None, point_prompt=None, settings_snapshot=None,
                           force_save=True, explicit_run=False):
    snapshot = CVPanelInputSnapshot(
        image=np.zeros((8, 9, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 9.0, 8.0),
        canonical_source_ref="source",
        source_revision=1,
        context_revision=2,
    )
    context = CVPanelExecutionContext.main_roi(
        owner_id="main-roi",
        context_token=CVExecutionContextToken(
            owner_id="main-roi",
            source_revision=1,
            context_revision=2,
            request_revision=0,
        ),
    )
    context = replace(context, method_catalog_mode="general")
    panel = SimpleNamespace(
        execution_context=context,
        context_ports=SimpleNamespace(
            recipe=DefaultCVPanelRecipePort(),
            settings=LocalCVPanelSettingsPort(runtime_snapshot=settings_snapshot or {}),
        ),
        pipeline_editor=SimpleNamespace(
            get_runtime_graph_spec=lambda: graph,
            get_spec=lambda: pipeline_spec,
        ),
        current_selection_context_token=lambda: SimpleNamespace(
            stable_key="source:1:context:2"
        ),
        _auto_save_on_apply=True,
    )
    return capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Pipeline",
        ui_mode=UI_MODE_PIPELINE_GRAPH if graph is not None else UI_MODE_PIPELINE_LINEAR,
        pipeline_runtime="frame",
        force_save=force_save,
        explicit_run=explicit_run,
        is_full_image=True,
        show_warning_dialogs=False,
        point_prompt=point_prompt,
        execution_mode="point_prompt" if point_prompt is not None else "ui",
        point_prompt_request=(
            {"schema_version": "cv-point-prompt-candidate-request.v1", "request_id": "composition-point"}
            if point_prompt is not None else None
        ),
    )


def _execute_request(request):
    job_request = JobRequest(
        job_id="graph-recipe-job",
        operation="cv_apply:graph-recipe",
        generation=1,
        context_revision=request.context_revision,
        created_monotonic=time.monotonic(),
        deadline_monotonic=None,
    )
    return execute_cv_apply_request(
        job_request,
        CancellationToken(job_request),
        request,
    )


@pytest.mark.parametrize("explicit_run,automatic", [(True, False), (False, False), (False, True)])
def test_transient_run_executes_reviewed_code_with_owner_runtime(explicit_run, automatic):
    import sys
    from screen_selector.cv.pipeline.models import new_step
    from screen_selector.cv.programmable.contracts import default_params, publish_source

    params = publish_source(default_params("python_code"),
                            "def process(inputs):\n    return {'image': 255 - inputs['image']}\n")
    params["trusted_code"] = True
    request = _capture_graph_request(None, pipeline_spec=PipelineSpec(steps=[new_step("python_code", params)]),
        settings_snapshot={"runtime_dependencies": {"components": {"cv.runtime": {
            "selected_source": "custom", "custom_path": sys.executable}}}},
        force_save=False, explicit_run=explicit_run)
    request = replace(request, automatic=automatic)
    assert request.force_save is False and request.live_preview is (not explicit_run)
    result = _execute_request(request)
    assert np.all(result.frame.image == 255)
    assert result.frame.metrics["cv_save_requested"] is False
    assert result.frame.metrics["cv_result_kind"] == ("explicit_transient" if explicit_run else "live_preview")


def test_automatic_commit_does_not_authorize_python_preview(monkeypatch):
    import sys
    from screen_selector.cv.pipeline.models import new_step
    from screen_selector.cv.programmable.contracts import default_params, publish_source
    from screen_selector.cv.programmable import code_process
    monkeypatch.setattr(code_process, "execute_code", lambda *a, **k: pytest.fail("unexpected execution"))
    params = publish_source(default_params("python_code"), "def process(inputs):\n    return {'image': inputs['image']}\n")
    params["trusted_code"] = True
    request = _capture_graph_request(None, pipeline_spec=PipelineSpec(steps=[new_step("python_code", params)]),
        settings_snapshot={"runtime_dependencies": {"components": {"cv.runtime": {
            "selected_source": "custom", "custom_path": sys.executable}}}})
    result = _execute_request(replace(request, automatic=True))
    assert result.frame.normalized_status().value == "user_config_error"


@pytest.mark.parametrize("graph_runtime", [False, True], ids=["linear", "graph"])
@pytest.mark.parametrize("cancel_after", ["first", "last"])
def test_worker_cancellation_stops_remaining_methods(monkeypatch, graph_runtime, cancel_after):
    from screen_selector.cv.methods.core import registry as method_registry
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec

    spec = PipelineSpec(steps=[
        StepSpec(id="first", type="preprocess_gamma", params={"gamma": 0.5}),
        StepSpec(id="last", type="preprocess_gamma", params={"gamma": 2.0}),
    ])
    request = _capture_graph_request(
        pipeline_spec_to_graph_spec(spec) if graph_runtime else None,
        pipeline_spec=spec,
    )
    job = JobRequest(
        job_id="cancel-composition", operation="cv_apply", generation=1,
        context_revision=request.context_revision, created_monotonic=time.monotonic(),
        deadline_monotonic=None,
    )
    token = CancellationToken(job)
    method = method_registry.get_method_by_step_type("preprocess_gamma")
    original_run = method.run_node_result
    calls = []

    def run_and_cancel(frame, params, *, context):
        calls.append(context.step_id)
        result = original_run(frame, params, context=context)
        if context.step_id == cancel_after:
            token.cancel("cancelled during method")
        return result

    monkeypatch.setattr(method, "run_node_result", run_and_cancel)

    with pytest.raises(JobCancelled, match="cancelled during method"):
        execute_cv_apply_request(job, token, request)

    assert calls == (["first"] if cancel_after == "first" else ["first", "last"])


@pytest.mark.parametrize("graph_runtime", [False, True], ids=["linear", "graph"])
def test_worker_delivers_captured_point_to_composition(monkeypatch, graph_runtime):
    from screen_selector.cv.methods.core import registry as method_registry
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec

    spec = PipelineSpec(steps=[StepSpec(id="region", type="point_region_grow", params={})])
    graph = pipeline_spec_to_graph_spec(spec) if graph_runtime else None
    if graph is not None:
        source = next(node for node in graph.nodes if node.node_type == "source_point_prompt")
        method_node = next(node for node in graph.nodes if node.id == "region")
        point_input = next(port for port in method_node.inputs if port.kind == "point_prompt")
        graph.edges.append(new_graph_edge(source.id, source.outputs[0].key, method_node.id, point_input.key))
    request = _capture_graph_request(
        graph,
        pipeline_spec=spec,
        point_prompt=(4.0, 3.0),
    )
    method = method_registry.get_method_by_step_type("point_region_grow")
    original_run = method.run_node_result
    points = []

    def record_point(frame, params, *, context):
        point = frame.get_point_prompt()
        points.append((point.x, point.y) if point is not None else None)
        return original_run(frame, params, context=context)

    monkeypatch.setattr(method, "run_node_result", record_point)

    result = _execute_request(request)

    assert points == [(4.0, 3.0)]
    assert not result.frame.metrics.get("error")
    assert result.frame.mask is not None


def test_worker_returns_exact_recipe_captured_before_ui_changes(qtbot):
    panel = _presentation(qtbot, "transport")
    panel.mode_box.setCurrentIndex(1)
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    panel.method_params_editor.update_params({"threshold1": 21, "threshold2": 91})
    snapshot = panel.context_ports.input.capture_full_image(panel)
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    captured_hash = request.execution_recipe_hash
    captured_payload = json.loads(request.execution_recipe_json)

    panel.method_params_editor.update_params({"threshold1": 77, "threshold2": 177})

    job_request = JobRequest(
        job_id="test-job",
        operation="cv_apply:transport",
        generation=1,
        context_revision=request.context_revision,
        created_monotonic=time.monotonic(),
        deadline_monotonic=None,
    )
    result = execute_cv_apply_request(
        job_request,
        CancellationToken(job_request),
        request,
    )

    assert result.execution_recipe_hash == captured_hash
    assert result.request.execution_recipe_json == request.execution_recipe_json
    step = captured_payload["nodes"][-1]["steps"][0]
    assert step["params"]["threshold1"] == 21
    assert step["params"]["threshold2"] == 91
    assert panel.method_params_editor.get_params()["threshold1"] == 77


@pytest.mark.parametrize("force_save", [False, True], ids=["preview", "apply"])
def test_canny_worker_transports_nested_frozen_roi_context(qtbot, force_save):
    panel = _presentation(qtbot, "nested-roi")
    panel.mode_box.setCurrentIndex(1)
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    panel.method_params_editor.update_params({"threshold1": 30, "threshold2": 90})
    token = {
        "roi_window_px": {"x": 0, "y": 0, "w": 32, "h": 24},
        "selection_context": {"element_id": "cup", "source_revision": 2},
        "selection_geometry": {"type": "polygon", "points": [[2, 3], [28, 3], [28, 20]]},
    }
    expected = copy.deepcopy(token)
    image = np.zeros((24, 32, 3), dtype=np.uint8)
    image[6:18, 8:24] = 255
    snapshot = replace(
        panel.context_ports.input.capture_full_image(panel),
        image=image,
        roi_input_token=token,
    )
    token["roi_window_px"]["x"] = 99
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        force_save=force_save,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    assert request.roi_input_token() == expected
    detached = snapshot.roi_input_token_payload()
    detached["selection_geometry"]["points"][0][0] = 999
    assert snapshot.roi_input_token_payload() == expected
    result = _execute_request(request)
    assert not result.frame.metrics.get("error")
    assert result.frame.mask.shape == image.shape[:2]
    assert 0 < np.count_nonzero(result.frame.mask) < result.frame.mask.size
    assert result.request.roi_input_token() == expected


class _CaptureTimelinePlacement:
    def __init__(self, frame_index: int) -> None:
        self._frame_index = frame_index

    def to_dict(self) -> dict[str, object]:
        return {
            "timeline_id": "capture-timeline",
            "timeline_revision": 9,
            "clip_id": "clip-a",
            "timeline_frame_index": self._frame_index,
            "source_frame_ref": {
                "asset_id": "asset-a",
                "asset_revision_id": "revision-a",
                "source_frame_ordinal": self._frame_index + 20,
            },
        }


def test_capture_request_freezes_timeline_placement_for_result_ready(qtbot):
    panel = _presentation(qtbot, "timeline-result-provenance")
    panel.mode_box.setCurrentIndex(1)
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    snapshot = replace(
        panel.context_ports.input.capture_full_image(panel),
        roi_input_token={
            "capture_timeline_placement": _CaptureTimelinePlacement(4).to_dict()
        },
    )

    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    frozen_placement = request.roi_input_token()["capture_timeline_placement"]
    assert frozen_placement["timeline_frame_index"] == 4
    assert frozen_placement["source_frame_ref"]["source_frame_ordinal"] == 24

    _remember_accepted_apply_identity(panel, request, request.execution_recipe())
    payload = _build_result_ready_payload(panel)
    assert payload["timeline_placement"] == frozen_placement
    assert payload["roi_input_token"]["capture_timeline_placement"] == frozen_placement


def test_worker_clips_every_raster_result_to_frozen_roi_shape(monkeypatch):
    request = _capture_graph_request(_branched_graph())
    roi_shape_mask = np.zeros(request.image.shape[:2], dtype=np.uint8)
    roi_shape_mask[2:7, 2:8] = 255
    frozen_mask = np.array(roi_shape_mask, copy=True)
    frozen_mask.setflags(write=False)
    mask_digest = "sha256:" + hashlib.sha256(frozen_mask.tobytes()).hexdigest()
    shaped_request = replace(
        request,
        input_token_json=json.dumps(
            {"roi_shape_mask_sha256": mask_digest},
            sort_keys=True,
        ),
        roi_shape_mask=frozen_mask,
    )

    def _full_frame(*_args, **_kwargs):
        image = np.full(request.image.shape, 180, dtype=np.uint8)
        return CVFrame(
            image=image,
            base_image=image.copy(),
            mask=np.full(request.image.shape[:2], 255, dtype=np.uint8),
        )

    monkeypatch.setattr(cv_processing, "run_explicit_mode_frame", _full_frame)

    result = _execute_request(shaped_request)

    assert result.request.roi_shape_mask is frozen_mask
    assert not result.request.roi_shape_mask.flags.writeable
    assert np.all(result.frame.image[roi_shape_mask == 0] == 0)
    assert np.all(result.frame.image[roi_shape_mask > 0] == 180)
    assert np.all(result.frame.mask[roi_shape_mask == 0] == 0)
    assert np.all(result.frame.mask[roi_shape_mask > 0] == 255)
    assert result.frame.metrics["roi_shape_mask_applied"] is True
    assert result.frame.data["roi_shape_mask"]["sha256"] == mask_digest
    assert result.frame.contours


@pytest.mark.parametrize("kind", ["separate", "empty", "mask_only"])
def test_roi_clips_raster_without_replacing_declared_graph_outputs(kind):
    mask = np.zeros((12, 16), np.uint8)
    mask[2:6, 1:4] = mask[2:6, 9:13] = 255
    shape = np.full_like(mask, 255)
    shape[:, :2] = 0
    outline = np.array([[[2, 1]], [[14, 1]], [[14, 8]], [[2, 8]]], np.int32)
    contours = {"separate": [outline], "empty": [], "mask_only": None}[kind]
    outputs = ["mask"] if contours is None else ["mask", "contours"]
    frame = CVFrame(image=np.zeros((*mask.shape, 3), np.uint8), mask=mask, contours=contours,
                    data={"declared_result_kinds": outputs})

    result = cv_processing._clip_frame_to_roi_shape(frame, shape)

    np.testing.assert_array_equal(result.mask, mask & shape)
    assert result.contours is contours
    assert result.data["declared_result_kinds"] == outputs


def test_request_rejects_recipe_hash_tampering(qtbot):
    panel = _presentation(qtbot, "tamper")
    panel.mode_box.setCurrentIndex(1)
    panel.single_method_box.setCurrentIndex(
        panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    snapshot = panel.context_ports.input.capture_full_image(panel)
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    payload = json.loads(request.execution_recipe_json)
    payload["nodes"][-1]["steps"][0]["params"]["threshold1"] = 199

    with pytest.raises(ValueError, match="hash mismatch"):
        replace(request, execution_recipe_json=json.dumps(payload))


def test_pipeline_dispatch_uses_recipe_normalized_params(qtbot, monkeypatch):
    panel = _presentation(qtbot, "pipeline")
    panel.mode_box.setCurrentIndex(2)
    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="contrast",
                    type="preprocess_brightness_contrast",
                    params={"alpha": 9.0, "beta": 5},
                )
            ]
        )
    )
    snapshot = panel.context_ports.input.capture_full_image(panel)
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Pipeline",
        ui_mode="pipeline_linear",
        pipeline_runtime="frame",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    recipe_payload = json.loads(request.execution_recipe_json)
    dispatch_payload = json.loads(request.pipeline_json)
    compiled_plan = compile_pipeline_spec(
        deserialize_pipeline_spec_strict(dispatch_payload)
    )

    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="contrast",
                    type="preprocess_brightness_contrast",
                    params={"alpha": 0.2, "beta": -50},
                )
            ]
        )
    )

    assert recipe_payload["nodes"][-1]["steps"][0]["params"] == {
        "alpha": 3.0,
        "beta": 5,
    }
    assert dispatch_payload["steps"][0]["params"] == {"alpha": 3.0, "beta": 5}
    assert recipe_payload["execution_settings"][
        "compiled_plan_schema_version"
    ] == compiled_plan.plan_schema_version
    assert recipe_payload["execution_settings"]["execution_family"] == "frame"
    assert recipe_payload["execution_settings"]["compiled_plan_digest"] == (
        compiled_plan.plan_digest
    )
    assert recipe_payload["execution_settings"][
        "compiled_output_operation_id"
    ] == "contrast"
    assert recipe_payload["declared_output_contract"][
        "compiled_result_binding"
    ] == compiled_plan.result_binding.to_dict()
    assert "implementation_identity_unresolved" in (
        recipe_payload["reproducibility"]["issues"]
    )

    def _unexpected_recompile(*args, **kwargs):
        raise AssertionError("worker engine must execute the preflight plan")

    monkeypatch.setattr(
        pipeline_engine,
        "compile_pipeline_spec",
        _unexpected_recompile,
    )
    worker_result = _execute_request(request)
    assert worker_result.frame.metrics["compiled_plan_digest"] == (
        compiled_plan.plan_digest
    )
    assert worker_result.frame.metrics["compiled_result_binding"] == (
        compiled_plan.result_binding.to_dict()
    )
    assert worker_result.frame.metrics["compiled_result_outcome"][
        "state"
    ] == "present"


@pytest.mark.parametrize(
    (
        "captured_plan_digest",
        "tamper_result_binding",
        "expected_message",
    ),
    [
        ("", False, "missing"),
        ("0" * 64, False, "does not match"),
        (None, True, "result binding does not match"),
    ],
)
def test_linear_worker_rejects_unbound_compiled_plan(
    qtbot,
    monkeypatch,
    captured_plan_digest,
    tamper_result_binding,
    expected_message,
):
    panel = _presentation(qtbot, "linear-plan-mismatch")
    panel.mode_box.setCurrentIndex(2)
    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="contrast",
                    type="preprocess_brightness_contrast",
                    params={"alpha": 1.5, "beta": 4},
                )
            ]
        )
    )
    snapshot = panel.context_ports.input.capture_full_image(panel)
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Pipeline",
        ui_mode="pipeline_linear",
        pipeline_runtime="frame",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    recipe = request.execution_recipe()
    mismatched_recipe = replace(
        recipe,
        execution_settings={
            **dict(recipe.execution_settings),
            "compiled_plan_digest": (
                recipe.execution_settings["compiled_plan_digest"]
                if captured_plan_digest is None
                else captured_plan_digest
            ),
        },
        declared_output_contract=(
            {
                **dict(recipe.declared_output_contract),
                "compiled_result_binding": {},
            }
            if tamper_result_binding
            else dict(recipe.declared_output_contract)
        ),
    )
    mismatched_request = replace(
        request,
        execution_recipe_json=json.dumps(
            mismatched_recipe.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        execution_recipe_hash=mismatched_recipe.recipe_hash,
    )
    job_request = JobRequest(
        job_id="linear-plan-mismatch",
        operation="cv_apply:linear-plan-mismatch",
        generation=1,
        context_revision=request.context_revision,
        created_monotonic=time.monotonic(),
        deadline_monotonic=None,
    )

    def _unexpected_execution(*args, **kwargs):
        raise AssertionError("mismatched plan must fail before execution")

    monkeypatch.setattr(
        cv_processing,
        "run_explicit_mode_frame",
        _unexpected_execution,
    )
    with pytest.raises(RuntimeError, match=expected_message):
        execute_cv_apply_request(
            job_request,
            CancellationToken(job_request),
            mismatched_request,
        )


def test_linear_applied_config_uses_bound_dispatch_not_live_draft(qtbot):
    panel = _presentation(qtbot, "linear-applied")
    panel.mode_box.setCurrentIndex(2)
    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="accepted",
                    type="preprocess_brightness_contrast",
                    params={"alpha": 1.25, "beta": 7},
                ),
                StepSpec(
                    id="disabled",
                    type="preprocess_gamma",
                    params={"gamma": 0.4},
                    enabled=False,
                ),
            ]
        )
    )
    snapshot = panel.context_ports.input.capture_full_image(panel)
    request = capture_apply_request(
        panel,
        input_snapshot=snapshot,
        mode="Pipeline",
        ui_mode="pipeline_linear",
        pipeline_runtime="frame",
        force_save=True,
        is_full_image=True,
        show_warning_dialogs=False,
    )
    worker_result = _execute_request(request)
    _remember_accepted_apply_identity(panel, request, request.execution_recipe())
    expected_pipeline = json.loads(request.pipeline_json)

    panel.pipeline_editor.set_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="draft",
                    type="preprocess_brightness_contrast",
                    params={"alpha": 0.1, "beta": -50},
                )
            ]
        )
    )
    mode, applied_config = cv_saver._applied_config_for_accepted_result(
        panel,
        fallback_mode="Edges",
        metrics=dict(worker_result.frame.metrics or {}),
    )

    assert mode == "Pipeline"
    assert applied_config["linear_pipeline"] == expected_pipeline
    assert applied_config["linear_pipeline"]["steps"][1]["enabled"] is False
    assert "draft" not in request.pipeline_json


def test_codegen_recipe_keeps_exact_port_routes_and_order():
    from screen_selector.cv.result_store.recipe_persistence import build_codegen_recipe_ir
    from screen_selector.cv.pipeline.method_graph_ui.edit_ops import move_graph_edge

    graph = _branched_graph()

    def project():
        payload = json.loads(_capture_graph_request(graph).execution_recipe_json)
        ir = build_codegen_recipe_ir(payload).to_dict()
        assert ir["edges"] == payload["edges"]
        return {
            (edge["target_node_id"], edge["target_input"], edge["input_order"]):
            (edge["source_node_id"], edge["source_output"])
            for edge in ir["edges"]
        }

    first = project()
    assert first["branch", "true_image", 0] == ("gamma", "image")
    assert first["merge", "images", 0] == ("branch", "image")
    for edge in graph.edges:
        if edge.target_node_id == "branch" and edge.source_port_key == "image":
            edge.target_port_key = "false_image" if edge.target_port_key == "true_image" else "true_image"
    assert move_graph_edge(graph, "edge-source-merge", 0).ok
    second = project()
    assert second["branch", "true_image", 0] == ("source", "image")
    assert second["merge", "images", 0] == ("source", "image")


def test_graph_apply_recipe_preserves_structural_nodes_edges_and_output():
    graph = _branched_graph()
    request = _capture_graph_request(graph)
    compiled_plan = compile_graph_spec(graph)

    payload = json.loads(request.execution_recipe_json)
    node_by_id = {node["node_id"]: node for node in payload["nodes"]}
    assert payload["cv_mode"] == "general"
    assert node_by_id["source"]["kind"] == "source"
    assert node_by_id["condition"]["kind"] == "graph_source"
    assert node_by_id["gamma"]["kind"] == "method"
    assert node_by_id["branch"]["kind"] == "graph_control"
    assert node_by_id["merge"]["kind"] == "graph_control"
    assert node_by_id["result"]["kind"] == "graph_sink"
    assert node_by_id["method_flow_output"]["kind"] == "output"
    assert node_by_id["condition"]["params"]["params"] == {"value": True}
    assert node_by_id["method_flow_output"]["input_ids"] == ["result"]
    assert payload["root_node_id"] == "method_flow_output"
    assert payload["declared_output_contract"]["result_sink_node_id"] == "result"
    assert payload["declared_output_contract"][
        "compiled_result_binding"
    ] == compiled_plan.result_binding.to_dict()
    assert payload["execution_settings"]["spec_kind"] == "method_graph"
    assert payload["execution_settings"]["authoring_spec_id"] == graph.spec_id
    assert (
        payload["execution_settings"]["authoring_semantic_revision"]
        == graph.revision.semantic
    )
    assert (
        payload["execution_settings"]["authoring_semantic_digest"]
        == graph_spec_semantic_digest(graph)
    )
    assert payload["execution_settings"]["compiled_plan_digest"] == (
        compiled_plan.plan_digest
    )
    assert (
        payload["execution_settings"]["compiled_plan_schema_version"]
        == "0.4.0"
    )
    assert payload["reproducibility"] == {
        "status": "non_reproducible",
        "settings_scope": "descriptor_declared",
        "catalog_identity": "unresolved",
        "catalog_binding": {
            "state": "unresolved",
            "identity": "",
            "issues": ["catalog_identity_unresolved"],
            },
            "issues": [
                "catalog_identity_unresolved",
                "implementation_identity_unresolved",
            ],
        }
    assert terminal_recipe_node_id(
        CVExecutionRecipeGraph.from_dict(payload)
    ) == "method_flow_output"
    assert {
        (
            edge["source_node_id"],
            edge["source_output"],
            edge["target_node_id"],
            edge["target_input"],
        )
        for edge in payload["edges"]
    } == {
        ("source", "image", "gamma", "image"),
        ("condition", "value", "branch", "condition"),
        ("gamma", "image", "branch", "true_image"),
        ("source", "image", "branch", "false_image"),
        ("branch", "image", "merge", "images"),
        ("source", "image", "merge", "images"),
        ("merge", "image", "result", "image"),
    }
    assert payload["execution_settings"]["dispatch_payload_hashes"] == {
        "method_flow_json_sha256": hashlib.sha256(
            request.method_flow_json.encode("utf-8")
        ).hexdigest()
    }
    assert payload["execution_settings"]["dispatch_contract"] == {
        "mode": "Pipeline",
        "ui_mode": UI_MODE_PIPELINE_GRAPH,
        "pipeline_runtime": "frame",
    }
    worker_result = _execute_request(request)
    assert worker_result.execution_recipe_hash == request.execution_recipe_hash
    assert worker_result.frame.image is not None
    assert worker_result.frame.metrics.get("error") in (None, "")
    assert worker_result.frame.data["source_identity"] == {
        "canonical_source_ref": "source",
        "source_revision": 1,
        "context_revision": 2,
        "presentation_id": "",
        "material_revision": 0,
        "applied_pipeline_revision": 0,
    }

    tampered = json.loads(request.method_flow_json)
    condition_node = next(
        node for node in tampered["nodes"] if node["id"] == "condition"
    )
    condition_node["params"]["value"] = False
    with pytest.raises(ValueError, match="dispatch payload identity changed"):
        replace(
            request,
            method_flow_json=json.dumps(
                tampered,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )


def test_graph_recipe_rejects_cv_mode_mismatch_with_compiled_plan():
    graph = _branched_graph()
    snapshot = CVPanelInputSnapshot(
        image=np.zeros((8, 9, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 9.0, 8.0),
        canonical_source_ref="source",
        source_revision=1,
        context_revision=2,
    )

    with pytest.raises(ValueError, match="does not match the compiled plan"):
        build_graph_execution_recipe(
            builder=DefaultCVPanelRecipePort._builder_for_mode("general"),
            spec=graph,
            input_contract=snapshot.recipe_input(),
            recipe_id="mode-mismatch",
            cv_mode="industrial",
            lineage=snapshot.lineage,
            settings_snapshot={},
            presentation=False,
        )


def test_graph_recipe_hash_ignores_authored_collection_order():
    graph = _branched_graph()
    reordered = copy.deepcopy(graph)
    reordered.nodes.reverse()
    reordered.edges.reverse()

    first = _capture_graph_request(graph)
    second = _capture_graph_request(reordered)

    assert graph_spec_semantic_digest(graph) == (
        graph_spec_semantic_digest(reordered)
    )
    assert first.execution_recipe_hash == second.execution_recipe_hash


def test_graph_dispatch_recaptures_recipe_after_sparse_param_normalization():
    graph = _branched_graph()
    gamma = next(node for node in graph.nodes if node.id == "gamma")
    gamma.params = {}
    gamma.position = (440.0, 180.0)

    request = _capture_graph_request(graph)
    recipe = request.execution_recipe()
    dispatched = deserialize_graph_spec_strict(
        json.loads(request.method_flow_json)
    )
    worker_plan = compile_graph_spec(dispatched)

    assert next(node for node in dispatched.nodes if node.id == "gamma").params == {
        "gamma": 1.0,
    }
    assert recipe.execution_settings["compiled_plan_digest"] == (
        worker_plan.plan_digest
    )
    assert _execute_request(request).frame.metrics["compiled_plan_digest"] == (
        worker_plan.plan_digest
    )

    gamma.position = (760.0, 320.0)
    moved_request = _capture_graph_request(graph)
    moved_recipe = moved_request.execution_recipe()
    moved_plan = compile_graph_spec(
        deserialize_graph_spec_strict(
            json.loads(moved_request.method_flow_json)
        )
    )
    assert moved_recipe.execution_settings["compiled_plan_digest"] == (
        moved_plan.plan_digest
    )
    _execute_request(moved_request)


def test_graph_recipe_uses_only_typed_active_preview_binding():
    graph = _branched_graph()
    for preview_id in ("preview-a", "preview-b"):
        graph.nodes.append(
            build_graph_node("preview_output", node_id=preview_id)
        )
        graph.edges.append(
            new_graph_edge(
                "merge",
                "image",
                preview_id,
                "image",
                edge_id=f"edge-merge-{preview_id}",
            )
        )
    graph.output_binding = GraphOutputBinding(
        result_node_id="result",
        preview_node_id="preview-b",
    )

    payload = json.loads(
        _capture_graph_request(graph).execution_recipe_json
    )
    node_by_id = {node["node_id"]: node for node in payload["nodes"]}

    assert "preview-a" not in node_by_id
    assert "preview-b" in node_by_id
    assert node_by_id["method_flow_output"]["input_ids"] == [
        "result",
        "preview-b",
    ]
    assert payload["declared_output_contract"]["preview_sink_node_ids"] == [
        "preview-b"
    ]


def test_graph_recipe_hash_changes_with_structural_semantics():
    snapshot = CVPanelInputSnapshot(
        image=np.zeros((8, 9, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 9.0, 8.0),
        canonical_source_ref="source",
        source_revision=1,
        context_revision=2,
    )
    port = DefaultCVPanelRecipePort()

    def capture(graph: GraphSpec):
        return port.capture(
            panel=None,
            input_snapshot=snapshot,
            mode="Pipeline",
            ui_mode=UI_MODE_PIPELINE_GRAPH,
            params={},
            pipeline_json="",
            method_flow_json=json.dumps(serialize_graph_spec(graph)),
            settings_snapshot={},
            recipe_id="stable-recipe-id",
            presentation=False,
        )

    true_recipe = capture(_branched_graph(condition=True))
    false_recipe = capture(_branched_graph(condition=False))

    assert true_recipe.recipe_hash != false_recipe.recipe_hash


def _set_graph_condition_false(graph: GraphSpec) -> None:
    next(node for node in graph.nodes if node.id == "condition").params["value"] = False


def _set_method_param(graph: GraphSpec) -> None:
    next(node for node in graph.nodes if node.id == "gamma").params["gamma"] = 0.8


def _set_graph_execution_family(graph: GraphSpec) -> None:
    graph.execution_family = "temporal"


def _set_graph_cv_mode(graph: GraphSpec) -> None:
    graph.cv_mode = "industrial"


def _set_source_semantics(graph: GraphSpec) -> None:
    next(node for node in graph.nodes if node.id == "source").params[
        "channel_order"
    ] = "bgr"


def _set_sink_semantics(graph: GraphSpec) -> None:
    next(node for node in graph.nodes if node.id == "result").params[
        "selection"
    ] = "primary"


def _set_edge_port_binding(graph: GraphSpec) -> None:
    next(
        edge for edge in graph.edges if edge.id == "edge-merge-result"
    ).target_port_key = "mask"


def _add_preview_output_binding(graph: GraphSpec) -> None:
    graph.nodes.append(build_graph_node("preview_output", node_id="preview"))
    graph.edges.append(
        new_graph_edge(
            "merge",
            "image",
            "preview",
            "image",
            edge_id="edge-merge-preview",
        )
    )
    graph.output_binding = GraphOutputBinding(
        result_node_id="result",
        preview_node_id="preview",
    )


def _disable_control_source(graph: GraphSpec) -> None:
    next(node for node in graph.nodes if node.id == "condition").enabled = False


@pytest.mark.parametrize(
    "mutate",
    [
        _set_graph_condition_false,
        _set_method_param,
        _set_graph_cv_mode,
        _set_source_semantics,
        _set_sink_semantics,
        _add_preview_output_binding,
    ],
    ids=[
        "structural-param",
        "method-param",
        "cv-mode",
        "source-semantics",
        "sink-semantics",
        "output-binding",
    ],
)
def test_graph_apply_hash_changes_for_dispatch_semantics(mutate):
    baseline_graph = _branched_graph()
    changed_graph = copy.deepcopy(baseline_graph)
    mutate(changed_graph)

    baseline = _capture_graph_request(baseline_graph)
    changed = _capture_graph_request(changed_graph)

    assert changed.method_flow_json != baseline.method_flow_json
    assert changed.execution_recipe_hash != baseline.execution_recipe_hash


@pytest.mark.parametrize(
    "mutate",
    [_set_edge_port_binding, _disable_control_source],
    ids=["edge-port-binding", "disabled-required-source"],
)
def test_graph_recipe_capture_rejects_invalid_compiled_plan(mutate):
    graph = _branched_graph()
    mutate(graph)

    with pytest.raises(ValueError, match="compatible compiled plan"):
        _capture_graph_request(graph)


def test_frame_recipe_capture_rejects_temporal_execution_family():
    graph = _branched_graph()
    _set_graph_execution_family(graph)

    with pytest.raises(ValueError, match="temporal runtime"):
        _capture_graph_request(graph)


def test_graph_apply_persists_exact_dispatch_snapshot_and_recipe(
    tmp_path,
    monkeypatch,
):
    request = _capture_graph_request(_branched_graph())
    from screen_selector.cv.pipeline.method_graph_ui import (
        lazy_runtime as lazy_runtime_module,
    )

    def _unexpected_recompile(*args, **kwargs):
        raise AssertionError("graph runtime must execute the worker plan")

    monkeypatch.setattr(
        lazy_runtime_module,
        "compile_graph_spec",
        _unexpected_recompile,
    )
    worker_result = _execute_request(request)
    accepted_panel = SimpleNamespace()
    recipe = request.execution_recipe()
    _remember_accepted_apply_identity(accepted_panel, request, recipe)

    mode, applied_config = cv_saver._applied_config_for_accepted_result(
        accepted_panel,
        fallback_mode="Threshold",
        metrics=dict(worker_result.frame.metrics or {}),
    )
    expected_graph = json.loads(request.method_flow_json)
    assert worker_result.frame.metrics["compiled_plan_digest"] == (
        request.execution_recipe().execution_settings[
            "compiled_plan_digest"
        ]
    )
    assert mode == "Pipeline"
    assert applied_config["advanced_method_flow"] == expected_graph
    assert applied_config["advanced_runtime_selected"] is True

    snapshot = build_config_snapshot(
        mode=mode,
        applied_config=applied_config,
        runtime_name=str(worker_result.frame.metrics.get("runtime") or ""),
    )
    assert snapshot.run_kind == "advanced_method_flow"
    assert snapshot.advanced_method_flow_spec == expected_graph
    assert snapshot.execution_recipe_hash == request.execution_recipe_hash
    assert snapshot.reproducibility_status == "non_reproducible"

    saved = save_result(
        "graph-apply",
        {"x": 0, "y": 0, "w": 9, "h": 8, "source_image_id": "source"},
        {"type": "pipeline", "mode_key": "Pipeline"},
        np.array(worker_result.frame.image, copy=True),
        None,
        dict(worker_result.frame.metrics or {}),
        source_image=np.array(request.image, copy=True),
        config_snapshot=snapshot.to_dict(),
        primary_output_kind="cutout",
        session_dir=tmp_path,
    )
    manifest = ResultManifest.from_dict(
        json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    )
    run = manifest.cv_runs[0]
    store = ArtifactStore(tmp_path)
    persisted_snapshot = store.load_json(run.config_snapshot_ref)
    persisted_metrics = store.load_json(run.metrics_ref)
    assert run.status == "completed_non_reproducible"
    assert (
        persisted_snapshot["advanced_method_flow_spec"]
        == expected_graph
    )
    restored_recipe = load_verified_recipe_for_run(store, run)
    assert restored_recipe.recipe_hash == request.execution_recipe_hash
    assert restored_recipe.root_node_id == "method_flow_output"
    assert restored_recipe.declared_output_contract[
        "compiled_result_binding"
    ] == request.execution_recipe().declared_output_contract[
        "compiled_result_binding"
    ]
    assert persisted_metrics["compiled_result_binding"] == (
        restored_recipe.declared_output_contract[
            "compiled_result_binding"
        ]
    )
    assert persisted_metrics["compiled_result_outcome"]["state"] == "present"
    with pytest.raises(CVRecipePersistenceError, match="not codegen-ready"):
        load_codegen_recipe_ir_from_run(store, run)

    tampered_metrics = copy.deepcopy(persisted_metrics)
    tampered_metrics["compiled_result_outcome"]["payloads"][0][
        "state"
    ] = "unknown"
    store.resolve_ref(run.metrics_ref).write_text(
        canonical_json_bytes(tampered_metrics).decode("utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(
        CVRecipePersistenceError,
        match="invalid payload state",
    ):
        load_verified_recipe_for_run(store, run)

    tampered_metrics = copy.deepcopy(persisted_metrics)
    tampered_metrics["compiled_result_outcome"]["payloads"][0][
        "producer_id"
    ] = "other"
    store.resolve_ref(run.metrics_ref).write_text(
        canonical_json_bytes(tampered_metrics).decode("utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(
        CVRecipePersistenceError,
        match="does not match the recipe binding",
    ):
        load_verified_recipe_for_run(store, run)

    tampered_graph = copy.deepcopy(expected_graph)
    next(
        node for node in tampered_graph["nodes"] if node["id"] == "condition"
    )["params"]["value"] = False
    accepted_panel._last_applied_method_flow_json = json.dumps(
        tampered_graph,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    with pytest.raises(RuntimeError, match="does not match"):
        cv_saver._applied_config_for_accepted_result(
            accepted_panel,
            fallback_mode="Pipeline",
            metrics=dict(worker_result.frame.metrics or {}),
        )


@pytest.mark.parametrize(
    (
        "captured_plan_digest",
        "tamper_result_binding",
        "expected_message",
    ),
    [
        ("", False, "missing"),
        ("0" * 64, False, "does not match"),
        (None, True, "result binding does not match"),
    ],
)
def test_graph_worker_rejects_unbound_compiled_plan(
    monkeypatch,
    captured_plan_digest,
    tamper_result_binding,
    expected_message,
):
    request = _capture_graph_request(_branched_graph())
    recipe = request.execution_recipe()
    mismatched_recipe = replace(
        recipe,
        execution_settings={
            **dict(recipe.execution_settings),
            "compiled_plan_digest": (
                recipe.execution_settings["compiled_plan_digest"]
                if captured_plan_digest is None
                else captured_plan_digest
            ),
        },
        declared_output_contract=(
            {
                **dict(recipe.declared_output_contract),
                "compiled_result_binding": {},
            }
            if tamper_result_binding
            else dict(recipe.declared_output_contract)
        ),
    )
    mismatched_request = replace(
        request,
        execution_recipe_json=json.dumps(
            mismatched_recipe.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        execution_recipe_hash=mismatched_recipe.recipe_hash,
    )

    def _unexpected_execution(*args, **kwargs):
        raise AssertionError("mismatched graph plan must not execute")

    monkeypatch.setattr(
        cv_processing,
        "run_explicit_mode_frame",
        _unexpected_execution,
    )
    with pytest.raises(RuntimeError, match=expected_message):
        _execute_request(mismatched_request)
