"""Prove a recorded recipe hash from a fresh recipe and typed import identities."""
from copy import deepcopy
import json

from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph


def project_recipe_hash(current, archived_row, *, recipe, identity, job_id):
    context = current["user_payload"]["task_context"]
    archived = archived_row["request"]["user_payload"]["task_context"]
    current_hash = context["accepted_receipt"]["execution_recipe_hash"]
    archived_hash = archived["accepted_receipt"]["execution_recipe_hash"]
    if current_hash == archived_hash:
        return current, None
    if recipe is None:
        raise ValueError("Recipe equivalence requires the fresh full execution recipe")
    graph = CVExecutionRecipeGraph.from_dict(recipe.to_dict())
    current_revision = identity.get("source_revision")
    if (graph.recipe_hash != current_hash
            or context["applied_recipe"]["execution_recipe_hash"] != current_hash
            or archived["applied_recipe"]["execution_recipe_hash"] != archived_hash
            or graph.recipe_id != "background-roi:" + job_id
            or len(graph.inputs) != 1 or graph.inputs[0].source != "canonical_source"
            or graph.inputs[0].source_ref != identity["source_ref"]
            or graph.lineage.canonical_source_ref != identity["source_ref"]
            or type(current_revision) is not int or current_revision <= 0
            or any(type(value) is not int or value != current_revision for value in (
                graph.inputs[0].source_revision, graph.inputs[0].context_revision,
                graph.lineage.source_revision, graph.lineage.context_revision))):
        raise ValueError("Fresh recipe does not match the accepted original ROI owner")
    raw = json.loads(archived_row["original_user_prompt"])["task_context"]
    target = raw["context_snapshot"]["payload"]["metadata"]["roi_target"]
    observed = raw["task_memory"]["decisions"][1]
    receipt = observed["output"]["receipt"]
    archived_job = receipt["request_id"]
    archived_revision = target.get("source_revision")
    if (not isinstance(archived_job, str) or not archived_job
            or not isinstance(target["source_ref"], str) or not target["source_ref"]
            or type(archived_revision) is not int or archived_revision <= 0
            or target["roi"] != identity["roi"]
            or target["coordinate_space"] != identity["coordinate_space"]
            or observed["kind"] != "cv.roi.status" or observed["decision"] != "job_observed"
            or observed["correlation"] != {"job_id": archived_job}
            or observed["output"]["job_id"] != archived_job
            or observed["output"]["state"] != "completed" or receipt["accepted"] is not True
            or receipt["element_id"] != target["element_id"]
            or receipt["element_uuid"] != target["element_uuid"]
            or receipt["execution_recipe_hash"] != archived_hash):
        raise ValueError("Archived recipe identity is not its pinned original accepted receipt")
    candidate = graph.canonical_dict()
    candidate["recipe_id"] = "background-roi:" + archived_job
    candidate["inputs"][0]["source_ref"] = target["source_ref"]
    candidate["lineage"]["canonical_source_ref"] = target["source_ref"]
    for row in (candidate["inputs"][0], candidate["lineage"]):
        row["source_revision"] = archived_revision
        row["context_revision"] = archived_revision
    from application_test_lab.recorded_agent_demo.recipe_projection import verify_archive_hash
    admission_projection = verify_archive_hash(candidate, archived_hash)

    # These are comparison copies only. Neither current owner nor stored bytes
    # receive a historical recipe, receipt, ID or hash.
    projected = deepcopy(current)
    projected_context = projected["user_payload"]["task_context"]
    for key in ("accepted_receipt", "applied_recipe"):
        projected_context[key]["execution_recipe_hash"] = archived_hash
    for row in projected["user_payload"]["tool_conversation"]:
        if row.get("tool") == "cv.roi.status":
            status_receipt = row["result"]["output"]["receipt"]
            if status_receipt["execution_recipe_hash"] != current_hash:
                raise ValueError("Status receipt differs from the fresh verified recipe")
            status_receipt["execution_recipe_hash"] = archived_hash
    return projected, {"current_recipe_hash": current_hash, "archived_recipe_hash": archived_hash,
        "proof": "canonical_recipe_hash_after_exact_source_and_job_reconstruction",
        "current_source_revision": current_revision, "archived_source_revision": archived_revision,
        "native_receipt_modified": False, "admission_projection": admission_projection}
