"""Real industrial operations keep live evidence outside durable metrics."""
import json
from dataclasses import replace
from types import SimpleNamespace
import time

import numpy as np
import pytest

from project_core import canonical_json_bytes
from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.async_ops.processing import execute_cv_apply_request
from screen_selector.cv.industrial.runtime_resources import INDUSTRIAL_COMPONENT_MATERIAL_KEY
from screen_selector.cv.panel.apply_handler import capture_apply_request
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import LocalCVPanelSettingsPort
from screen_selector.cv.panel.execution_context import CVExecutionContextToken, CVPanelExecutionContext
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.results import cv_saver

from test_cv_background_persistence import completed_roi


@pytest.mark.parametrize("graph_runtime", [False, True], ids=["linear", "graph"])
def test_industrial_components_persist_json_metrics_and_retain_exact_live_material(completed_roi, graph_runtime, qapp):
    frozen, _old_request, _old_result, _source = completed_roi
    spec = PipelineSpec(cv_mode="industrial", steps=[
        StepSpec("threshold", "threshold_mask", params={"method": "fixed", "threshold": 128}),
        StepSpec("components", "connected_components", params={"connectivity": 8, "area_min": 10, "area_max": 1000}),
    ])
    graph = pipeline_spec_to_graph_spec(spec) if graph_runtime else None
    mode = "pipeline_graph" if graph_runtime else "pipeline_linear"
    snapshot = frozen.input_snapshot
    panel = SimpleNamespace(
        execution_context=replace(CVPanelExecutionContext.main_roi(owner_id=frozen.target.owner_id,
            context_token=CVExecutionContextToken(owner_id=frozen.target.owner_id,
                source_revision=7, context_revision=2, request_revision=0)),
            method_catalog_mode="industrial", method_catalog_submode="default"),
        context_ports=SimpleNamespace(recipe=DefaultCVPanelRecipePort(),
            settings=LocalCVPanelSettingsPort(runtime_snapshot={})),
        pipeline_editor=SimpleNamespace(get_runtime_graph_spec=lambda: graph, get_spec=lambda: spec),
        current_selection_context_token=lambda: SimpleNamespace(stable_key=frozen.target.context.stable_key),
        _auto_save_on_apply=True,
    )
    request = capture_apply_request(panel, input_snapshot=snapshot, mode="Pipeline", ui_mode=mode,
        pipeline_runtime=mode, force_save=True, explicit_run=True, is_full_image=False, show_warning_dialogs=False)
    job = JobRequest("transient-material-job", "cv_apply", 1, request.context_revision, time.monotonic(), None)
    result = execute_cv_apply_request(job, CancellationToken(job), request)
    frame = result.frame
    assert frame.normalized_status().value == "ok"
    material = frame.data[INDUSTRIAL_COMPONENT_MATERIAL_KEY]
    mask_before = material["component_mask"].copy()
    source_before = material["component_source_image"].copy()
    assert isinstance(material["component_mask"], np.ndarray)
    assert INDUSTRIAL_COMPONENT_MATERIAL_KEY not in frame.metrics
    canonical_json_bytes(frame.metrics)
    prepared = cv_saver.persist_background_cv_bundle(
        frozen=frozen, request=request, result=result, validate_target=lambda: None)
    assert prepared.run_id and prepared.entry.cv_run_id == prepared.run_id
    from pathlib import Path
    metrics = json.loads(Path(prepared.metadata["metrics_path"]).read_text(encoding="utf-8"))
    assert INDUSTRIAL_COMPONENT_MATERIAL_KEY not in metrics
    assert metrics["connected_components.industrial.connected_components.accepted_count"] == 1
    np.testing.assert_array_equal(material["component_mask"], mask_before)
    np.testing.assert_array_equal(material["component_source_image"], source_before)
    assert frame.data["industrial"]["component_evidence"]
