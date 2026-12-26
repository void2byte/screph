"""Publish named graph ports in a batch and review the exact saved code."""

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from ai_agent import ActionRequest
from ai_agent.adapters.cv_pipeline_authoring import PROTECTED_CODE_PARAMS
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from ai_agent.chat.task_state import _outcome_summary
from ai_agent.contracts import ActionStatus
from tests.agent_test_doubles import apply_previewed_action
from tests.test_ai_agent_cv_graph_patch_apply import _DisconnectedGraphPipelineEditor, _runtime_with_panel


SOURCE = """INPUTS = {'left': 'image', 'right': 'image'}
OUTPUTS = {'one': 'image', 'two': 'image'}

def process(inputs):
    return {'one': inputs['left'], 'two': inputs['right']}
"""


def _patch(*operations):
    return ActionRequest("cv.patch_graph_spec", {"operations": list(operations)})


@pytest.mark.parametrize("example,nodes,edges,publications", [
    ("vote", 8, 13, 1), ("split", 9, 14, 1), ("blend", 7, 15, 3),
])
def test_documented_mcp_graph_patches_remain_applicable(example, nodes, edges, publications):
    examples = Path(__file__).resolve().parent / "cv_fixtures/graph_patches"
    payload = json.loads((examples / f"{example}.json").read_text(encoding="utf-8"))
    request = ActionRequest("cv.patch_graph_spec", payload)
    Draft202012Validator(cv_workflow_input_schemas()[request.kind]).validate(payload)
    runtime, _ = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    result = apply_previewed_action(runtime, request)
    assert result.status is ActionStatus.APPLIED, result.message
    graph = runtime.apply_action(ActionRequest("cv.inspect_graph", {})).output_payload
    assert graph["validation"]["compatible"], graph["validation"]
    assert len(graph["nodes"]) == nodes and len(graph["edges"]) == edges
    receipts = _outcome_summary(result)["code_publications"]
    scripts = {n["id"]: n["params"] for n in graph["nodes"] if n["node_type"] == "python_code"}
    assert len(receipts) == len(scripts) == publications
    for row in receipts:
        assert not row["trusted_code"]
        assert row["source_digest"] == scripts[row["node_id"]]["source_digest"]
        assert row["source_contract_digest"] == scripts[row["node_id"]]["source_contract_digest"]


def _draft(**overrides):
    return _patch(
        {"op": "add_node", "node_type": "python_code", "as": "code"},
        {"op": "publish_code", "node_id": "$code", "source": SOURCE, "expected_source_revision": 0, **overrides},
        *({"op": "connect", "source_node_id": "source_image", "source_port_key": "image",
           "target_node_id": "$code", "target_port_key": port} for port in ("left", "right")),
        {"op": "connect", "source_node_id": "$code", "source_port_key": "two",
         "target_node_id": "result_output", "target_port_key": "image"},
    )


@pytest.fixture
def published():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    request = _draft()
    Draft202012Validator(cv_workflow_input_schemas()[request.kind]).validate(request.input_payload)
    result = apply_previewed_action(runtime, request)
    assert result.status is ActionStatus.APPLIED, result.message
    receipt, = result.output_payload["code_publications"]
    identity, = _outcome_summary(result)["code_publications"]
    assert identity == {key: receipt[key] for key in (
        "node_id", "source_digest", "source_contract_digest", "revision", "trusted_code")}
    assert receipt["revision"] == 1 and not receipt["trusted_code"]
    assert [port["key"] for port in receipt["inputs"]] == ["left", "right"]
    assert [port["key"] for port in receipt["outputs"]] == ["one", "two"]
    review = ActionRequest("cv.review_pipeline_code", {
        key: receipt[key] for key in ("node_id", "source_digest", "source_contract_digest")
    })
    return runtime, panel, review


def _params(panel):
    return next(node.params for node in panel.pipeline_editor.get_graph_spec().nodes if node.node_type == "python_code")


def test_agent_can_publish_python_list_input_and_connect_two_producers():
    runtime, _ = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    request = _patch(
        {"op": "add_node", "node_type": "python_code", "as": "code"},
        {"op": "add_node", "node_type": "preprocess_gamma", "as": "gamma"},
        {"op": "publish_code", "node_id": "$code", "expected_source_revision": 0,
         "source": 'INPUTS = {"frames": "image+"}\nOUTPUTS = {"count": "values"}\n'
                   'def process(inputs): return {"count": len(inputs["frames"])}'},
        {"op": "connect", "source_node_id": "source_image", "source_port_key": "image",
         "target_node_id": "$gamma", "target_port_key": "image"},
        *({"op": "connect", "source_node_id": start, "source_port_key": "image",
           "target_node_id": "$code", "target_port_key": "frames"} for start in ("source_image", "$gamma")),
        {"op": "connect", "source_node_id": "$code", "source_port_key": "count",
         "target_node_id": "result_output", "target_port_key": "values"},
    )
    result = apply_previewed_action(runtime, request)
    assert result.status is ActionStatus.APPLIED, result.message
    receipt, = result.output_payload["code_publications"]
    assert receipt["inputs"][0]["multi_input"]
    graph = runtime.apply_action(ActionRequest("cv.inspect_graph", {})).output_payload
    assert graph["execution_runtime"] == {
        "runtime_id": "cv.runtime", "available": False, "issue_code": "runtime_required"}
    assert graph["validation"]["input_ports_by_node"][receipt["node_id"]]["missing"] == []
    assert len([e for e in graph["edges"] if e["target_node_id"] == receipt["node_id"]]) == 2


def test_agent_can_name_model_ports_and_use_them_in_the_same_patch():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    panel.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    described = runtime.apply_action(ActionRequest("cv.describe_operation", {"category": "node", "key": "ai_request"}))
    assert described.status is ActionStatus.APPLIED, described.message
    params = {
        "instruction": "Compare the images.",
        "contract": {
            "version": 1,
            "inputs": [{"key": key, "kind": "image"} for key in ("before", "after")],
            "outputs": [{"key": key, "kind": "text"} for key in ("summary", "details")],
        },
    }
    Draft202012Validator(described.output_payload["editable_patch_schema"]).validate(params)
    request = _patch(
        {"op": "add_node", "node_type": "ai_request", "as": "model", "params": params},
        *({"op": "connect", "source_node_id": "source_image", "source_port_key": "image",
           "target_node_id": "$model", "target_port_key": key} for key in ("before", "after")),
        {"op": "connect", "source_node_id": "$model", "source_port_key": "details",
         "target_node_id": "result_output", "target_port_key": "text"},
    )
    Draft202012Validator(cv_workflow_input_schemas()[request.kind]).validate(request.input_payload)
    result = apply_previewed_action(runtime, request)
    assert result.status is ActionStatus.APPLIED, result.message
    node = next(n for n in panel.pipeline_editor.get_graph_spec().nodes if n.node_type == "ai_request")
    assert not node.params["allow_image_upload"]
    assert [port.key for port in node.outputs] == ["summary", "details"]
    graph = runtime.apply_action(ActionRequest("cv.inspect_graph", {})).output_payload
    assert graph["validation"]["input_ports_by_node"][node.id]["connected"] == ["after", "before"]
    bad = {**params["contract"], "outputs": [{"key": "picked", "kind": "detections"}]}
    invalid = _patch({"op": "update_node", "node_id": node.id, "params": {"contract": bad}})
    assert runtime.preview_action(invalid).error_code == "agent.cv.graph_structured_params_invalid"


def test_review_graph_code_requires_confirmation_and_supports_undo(published, monkeypatch):
    runtime, panel, review = published
    transitions = []
    transition = panel.pipeline_editor.apply_graph_spec_transition

    def observe(*args, **kwargs):
        transitions.append(panel._restoring_selection_analysis_state)
        return transition(*args, **kwargs)

    monkeypatch.setattr(panel.pipeline_editor, "apply_graph_spec_transition", observe)
    preview = runtime.preview_action(review)
    assert preview.requires_confirmation and preview.preview_payload["source"] == SOURCE
    assert not _params(panel)["trusted_code"]
    applied = runtime.apply_action(replace(review, confirmed=True, preview_token=preview.preview_token))
    assert applied.status is ActionStatus.APPLIED, applied.message
    assert applied.output_payload["review_receipt"]["node_id"] == review.input_payload["node_id"]
    assert _outcome_summary(applied)["review_receipt"] == {
        **review.input_payload, "revision": 1, "reviewed": True, "trusted_code": True}
    assert _params(panel)["trusted_code"]
    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status is ActionStatus.APPLIED, reverted.message
    assert not _params(panel)["trusted_code"]
    assert transitions == [True, True]
    assert not panel._restoring_selection_analysis_state


def test_review_graph_code_rejects_republication_during_review(published):
    runtime, panel, review = published
    preview = runtime.preview_action(review)
    changed = _patch({"op": "publish_code", "node_id": review.input_payload["node_id"],
                      "source": SOURCE + "# changed\n", "expected_source_revision": 1})
    assert apply_previewed_action(runtime, changed).status is ActionStatus.APPLIED
    stale = runtime.apply_action(replace(review, confirmed=True, preview_token=preview.preview_token))
    assert stale.error_code == "agent.cv.code_review_stale"
    assert runtime.preview_action(review).error_code == "agent.cv.code_review_invalid"
    assert not _params(panel)["trusted_code"]


@pytest.mark.parametrize("operation", [
    {"op": "publish_code", "expected_source_revision": 1, "source": SOURCE + "# new\n"},
    {"op": "update_node", "params": {"timeout_seconds": 5}},
])
def test_reviewed_graph_code_loses_trust_on_edit(published, operation):
    runtime, panel, review = published
    assert apply_previewed_action(runtime, review).status is ActionStatus.APPLIED
    edited = _patch({**operation, "node_id": review.input_payload["node_id"]})
    assert apply_previewed_action(runtime, edited).status is ActionStatus.APPLIED
    assert not _params(panel)["trusted_code"]


@pytest.mark.parametrize("overrides", [{"trusted_code": True}, {"expected_source_revision": 2}, {"source": "broken code"}])
def test_invalid_publication_keeps_original_graph(overrides):
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    preview = runtime.preview_action(_draft(**overrides))
    assert preview.status is ActionStatus.FAILED
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 2


def test_review_schema_requires_both_digests_and_exactly_one_target():
    validator = Draft202012Validator(cv_workflow_input_schemas()["cv.review_pipeline_code"])
    hashes = {"source_digest": "0" * 64, "source_contract_digest": "a" * 64}
    for key in ("step_id", "node_id"):
        validator.validate({key: "code", **hashes})
    assert not validator.is_valid(hashes)
    assert not validator.is_valid({"step_id": "step", "node_id": "node", **hashes})


def test_graph_code_description_and_patches_keep_trust_out_of_editable_params(published):
    from screen_selector.cv.programmable.contracts import default_params

    runtime, panel, review = published
    panel.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    result = runtime.apply_action(ActionRequest("cv.describe_operation", {"category": "node", "key": "python_code"}))
    assert result.status is ActionStatus.APPLIED
    assert not set(result.output_payload["editable_patch_schema"]["properties"]) & PROTECTED_CODE_PARAMS
    # A model-request contract passes the shared graph schema, but Python
    # contract changes must still go through source publication.
    values = {**_params(panel), "contract": default_params("ai_request")["contract"]}
    schema = Draft202012Validator(cv_workflow_input_schemas()["cv.patch_graph_spec"])
    for key in PROTECTED_CODE_PARAMS:
        value = values[key]
        edit = _patch({"op": "update_node", "node_id": review.input_payload["node_id"], "params": {key: value}})
        schema.validate(edit.input_payload)
        assert runtime.preview_action(edit).error_code == "agent.cv.graph_code_params_protected"
    malformed = _patch({"op": "update_node", "node_id": review.input_payload["node_id"],
                        "params": {" trusted_code ": True}})
    assert runtime.preview_action(malformed).error_code == "agent.invalid_tool_arguments"
    assert not _params(panel)["trusted_code"]
