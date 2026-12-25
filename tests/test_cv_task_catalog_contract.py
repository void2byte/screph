from __future__ import annotations

import json

import numpy as np
import pytest

from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.compiler import (
    compile_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
)
from screen_selector.cv.result_store.contracts import ConfigSnapshot
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionRecipeGraph,
)
from screen_selector.cv.results.run_snapshot_builder import (
    build_config_snapshot,
)
from screen_selector.cv.task_catalog.builtins import (
    build_builtin_task_catalog,
)
from screen_selector.cv.task_catalog.service import TaskCatalogService


_LINEAR_CASE = (
    "cv.detect_edges_contours",
    "cv.recipe.detect_edges_contours.canny",
)
_GRAPH_CASE = (
    "cv.extract_text",
    "cv.recipe.extract_text.ocr_cleanup_graph",
)


def _service() -> TaskCatalogService:
    return TaskCatalogService(build_builtin_task_catalog())


def _input_snapshot() -> CVPanelInputSnapshot:
    return CVPanelInputSnapshot(
        image=np.zeros((8, 9, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 9.0, 8.0),
        canonical_source_ref="catalog-contract-source",
        source_revision=2,
        context_revision=3,
    )


def _capture_execution_recipe(
    draft: PipelineSpec | GraphSpec,
    *,
    recipe_id: str,
) -> tuple[CVExecutionRecipeGraph, dict]:
    is_linear = isinstance(draft, PipelineSpec)
    payload = (
        serialize_pipeline_spec(draft)
        if is_linear
        else serialize_graph_spec(draft)
    )
    recipe = DefaultCVPanelRecipePort().capture(
        panel=object(),
        input_snapshot=_input_snapshot(),
        mode="Pipeline",
        ui_mode="pipeline_graph",
        params={},
        pipeline_json=json.dumps(payload) if is_linear else "",
        method_flow_json=json.dumps(payload) if not is_linear else "",
        settings_snapshot={},
        recipe_id=f"task-catalog-contract:{recipe_id}",
        presentation=False,
    )
    return recipe, payload


@pytest.mark.parametrize("task_id,recipe_id", (_LINEAR_CASE, _GRAPH_CASE))
def test_catalog_draft_compiler_recipe_and_result_metadata_contract(
    task_id: str,
    recipe_id: str,
):
    service = _service()
    draft = service.create_native_draft(task_id, recipe_id=recipe_id)
    compiled = service.compile_native_plan(task_id, recipe_id=recipe_id)

    assert compiled.compatible
    assert compiled.catalog_binding.state is CVCatalogBindingState.RESOLVED

    execution_recipe, authored_payload = _capture_execution_recipe(
        draft,
        recipe_id=recipe_id,
    )
    provenance = execution_recipe.execution_settings["catalog_provenance"]
    assert provenance["task_id"] == task_id
    assert provenance["recipe_id"] == recipe_id
    assert provenance["catalog_identity"] == compiled.catalog_binding.identity

    applied_config = {
        "execution_recipe_graph": execution_recipe.to_dict(),
        (
            "linear_pipeline"
            if isinstance(draft, PipelineSpec)
            else "advanced_method_flow"
        ): authored_payload,
    }
    snapshot = build_config_snapshot(
        mode="Pipeline",
        applied_config=applied_config,
    )
    restored = ConfigSnapshot.from_dict(snapshot.to_dict())
    persisted_recipe = CVExecutionRecipeGraph.from_dict(
        restored.execution_recipe_graph
    )

    assert (
        persisted_recipe.execution_settings["catalog_provenance"]
        == provenance
    )
    assert persisted_recipe.recipe_hash == execution_recipe.recipe_hash


def test_builtin_catalog_mvp_scope_is_seven_tasks_and_eight_recipes():
    registry = build_builtin_task_catalog()

    assert len(registry.tasks()) == 7
    assert len(registry.recipes()) == 8


def test_catalog_binding_is_invalidated_after_linear_draft_edit():
    draft = _service().create_native_draft(
        _LINEAR_CASE[0],
        recipe_id=_LINEAR_CASE[1],
    )
    draft.steps[0].params["threshold1"] = 51

    compiled = compile_pipeline_spec(draft)

    assert compiled.compatible
    assert compiled.catalog_binding.state is CVCatalogBindingState.UNRESOLVED
    assert "catalog_authored_spec_changed" in compiled.catalog_binding.issues


def test_catalog_binding_is_invalidated_after_method_graph_draft_edit():
    draft = _service().create_native_draft(
        _GRAPH_CASE[0],
        recipe_id=_GRAPH_CASE[1],
    )
    gamma = next(
        node
        for node in draft.nodes
        if node.node_type == "preprocess_gamma"
    )
    gamma.params["gamma"] = 1.1

    compiled = compile_graph_spec(draft)

    assert compiled.compatible
    assert compiled.catalog_binding.state is CVCatalogBindingState.UNRESOLVED
    assert "catalog_authored_spec_changed" in compiled.catalog_binding.issues
