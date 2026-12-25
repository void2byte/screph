"""A derived recipe hash can compare only after reconstructing the exact old recipe."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from application_test_lab.ros_film.agent_recipe_equivalence import project_recipe_hash
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage, CVExecutionRecipeGraph, CVExecutionRecipeInput,
    CVExecutionRecipeNode, CVExecutionRecipeStep,
)


def recipe(job, source, revision=5):
    return CVExecutionRecipeGraph(recipe_id="background-roi:" + job, cv_mode="general",
        lineage=CVExecutionLineage(source, revision, revision),
        inputs=(CVExecutionRecipeInput("input", "canonical_source", "image", source, revision, revision,
            shape=(658, 1380, 3), dtype="uint8", coordinate_space="canvas_image"),),
        nodes=(CVExecutionRecipeNode("pipeline", "main_roi_pipeline", ("input",),
            (CVExecutionRecipeStep("step-0", "Contours", {"blur": 5}),), "result"),))


def inputs(graph):
    identity = {"source_ref": "source-new", "roi": [166, 150, 1380, 658],
                "coordinate_space": "source_image_px", "source_revision": 5}
    old = recipe("old", "source-old")
    old_receipt = {"accepted": True, "request_id": "old", "element_id": "1",
        "element_uuid": "old-uuid", "execution_recipe_hash": old.recipe_hash}
    target = {**identity, "source_ref": "source-old", "element_id": "1", "element_uuid": "old-uuid"}
    def contract(value):
        return {"user_payload": {"task_context": {
            "accepted_receipt": {"execution_recipe_hash": value},
            "applied_recipe": {"execution_recipe_hash": value}},
            "tool_conversation": [{"tool": "cv.roi.status", "result": {
                "output": {"receipt": {"execution_recipe_hash": value}}}}]}}
    raw = {"task_context": {"context_snapshot": {"payload": {"metadata": {"roi_target": target}}},
        "task_memory": {"decisions": [{}, {"kind": "cv.roi.status", "decision": "job_observed",
            "correlation": {"job_id": "old"}, "output": {
                "job_id": "old", "state": "completed", "receipt": old_receipt}}]}}}
    archived = {"request": contract(old.recipe_hash), "original_user_prompt": json.dumps(raw)}
    return contract(graph.recipe_hash), archived, identity


@pytest.mark.parametrize("revision", [5, 2])
def test_hash_equivalence_proves_typed_source_and_job_changes_without_mutating_native_data(revision):
    fresh = recipe("new", "source-new", revision)
    current, archived, identity = inputs(fresh)
    identity["source_revision"] = revision
    untouched = deepcopy((current, archived, fresh.to_dict()))
    projected, audit = project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")
    assert projected == archived["request"]
    assert audit["current_recipe_hash"] == fresh.recipe_hash
    assert audit["native_receipt_modified"] is False
    assert audit["current_source_revision"] == revision
    assert audit["archived_source_revision"] == 5
    assert (current, archived, fresh.to_dict()) == untouched


@pytest.mark.parametrize("change", ["params", "shape", "settings", "provenance", "revision", "roi", "foreign_job", "foreign_source", "receipt"])
def test_equivalence_rejects_changed_computation_or_unowned_identity(change):
    fresh = recipe("new", "source-new")
    if change == "params":
        fresh = replace(fresh, nodes=(replace(fresh.nodes[0], steps=(replace(fresh.nodes[0].steps[0], params={"blur": 7}),)),))
    elif change == "shape":
        fresh = replace(fresh, inputs=(replace(fresh.inputs[0], shape=(657, 1380, 3)),))
    elif change == "settings":
        fresh = replace(fresh, execution_settings={"different": True})
    elif change == "provenance":
        fresh = replace(fresh, implementation_provenance={"backend_id": "different"})
    elif change == "revision":
        fresh = replace(fresh, lineage=replace(fresh.lineage, source_revision=6),
                        inputs=(replace(fresh.inputs[0], source_revision=6),))
    current, archived, identity = inputs(fresh)
    if change == "roi":
        identity["roi"] = [1, 2, 1380, 658]
    elif change == "foreign_job":
        fresh = replace(fresh, recipe_id="background-roi:other")
    elif change == "foreign_source":
        identity["source_ref"] = "other"
    elif change == "receipt":
        raw = json.loads(archived["original_user_prompt"])
        raw["task_context"]["task_memory"]["decisions"][1]["output"]["receipt"]["element_uuid"] = "foreign"
        archived["original_user_prompt"] = json.dumps(raw)
    with pytest.raises(ValueError):
        project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")


@pytest.mark.parametrize("change", ["owner_revision", "context_revision", "archived_zero", "archived_bool"])
def test_revision_projection_requires_exact_positive_owner_counters(change):
    fresh = recipe("new", "source-new")
    if change == "owner_revision":
        fresh = recipe("new", "source-new", 6)
    elif change == "context_revision":
        fresh = replace(fresh, lineage=replace(fresh.lineage, context_revision=6),
                        inputs=(replace(fresh.inputs[0], context_revision=6),))
    current, archived, identity = inputs(fresh)
    if change.startswith("archived_"):
        raw = json.loads(archived["original_user_prompt"])
        raw["task_context"]["context_snapshot"]["payload"]["metadata"]["roi_target"]["source_revision"] = (
            0 if change == "archived_zero" else True)
        archived["original_user_prompt"] = json.dumps(raw)
    with pytest.raises(ValueError):
        project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")


def test_new_general_admission_annotation_preserves_exact_computation_and_live_bytes():
    annotation = {"mode": "general", "context": "default", "api_version": 1}
    fresh = replace(recipe("new", "source-new"),
                    execution_settings={"processing_extension": annotation})
    current, archived, identity = inputs(fresh)
    before = deepcopy((current, archived, fresh.to_dict()))
    projected, audit = project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")
    assert projected == archived["request"]
    assert audit["admission_projection"]["annotation"] == annotation
    assert (current, archived, fresh.to_dict()) == before


@pytest.mark.parametrize("annotation", [
    {"mode": "industrial", "context": "default", "api_version": 1},
    {"mode": "general", "context": "custom", "api_version": 1},
    {"mode": "general", "context": "default", "api_version": 2},
    {"mode": "general", "context": "default", "api_version": True},
    {"mode": "general", "context": "default", "api_version": 1, "extra": True},
])
def test_projection_rejects_unknown_admission_annotations(annotation):
    fresh = replace(recipe("new", "source-new"),
                    execution_settings={"processing_extension": annotation})
    current, archived, identity = inputs(fresh)
    with pytest.raises(ValueError):
        project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")


@pytest.mark.parametrize("change", ["params", "settings", "runtime"])
def test_known_annotation_cannot_hide_algorithm_or_runtime_changes(change):
    fresh = replace(recipe("new", "source-new"), execution_settings={
        "processing_extension": {"mode": "general", "context": "default", "api_version": 1}})
    if change == "params":
        fresh = replace(fresh, nodes=(replace(fresh.nodes[0],
            steps=(replace(fresh.nodes[0].steps[0], params={"blur": 7}),)),))
    elif change == "settings":
        fresh = replace(fresh, execution_settings={**fresh.execution_settings, "changed": True})
    else:
        fresh = replace(fresh, implementation_provenance={"numpy_version": "changed"})
    current, archived, identity = inputs(fresh)
    with pytest.raises(ValueError):
        project_recipe_hash(current, archived, recipe=fresh, identity=identity, job_id="new")
