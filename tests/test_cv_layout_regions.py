"""One declarative scheme follows independently moved observed boundaries."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from jsonschema import Draft202012Validator

from vision.cv_algorithms.layout_regions import build_layout_regions, layout_rules_schema
from screen_selector.cv.methods.layout_regions.method import LayoutRegionsCVMethod
from screen_selector.cv.methods.core.types import CVFrame, CVExecutionContext, CVExecutionMode, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from ai_agent.adapters.cv import _apply_graph_patch_operations, _normalize_graph_node_param_patch, _validate_structured_graph_params
from ai_agent.adapters.cv_parameter_schema import method_parameter_contract
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from ai_agent.adapters.cv_workflow import _frame_evidence
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus
from tests.test_ai_agent_cv_param_patch_routes import _runtime_with_cv_panel, _MethodParamsEditor


def rules():
    return {"version": 1, "regions": [{"name": "observed_panel", "boundaries": {
        side: {"kind": "candidate", "role": "separator", "orientation": "vertical" if side in {"left", "right"} else "horizontal",
               "edge": "min", "selection": "min" if side in {"left", "top"} else "max"}
        for side in ("left", "right", "top", "bottom")}}]}


def candidates(left, top, right, bottom):
    return [{"id": name, "role": "separator", "source": "line_rect_layout", "orientation": orientation,
             "score": .9, "bbox": box, "bbox_format": "xyxy"}
            for name, orientation, box in (
                ("left", "vertical", [left, top, left+1, bottom]),
                ("right", "vertical", [right, top, right+1, bottom]),
                ("top", "horizontal", [left, top, right, top+1]),
                ("bottom", "horizontal", [left, bottom, right, bottom+1]))]


def test_same_rules_follow_independently_moved_layouts_and_named_outputs():
    authored = rules()
    for shape, coords in (((120, 200), (20, 30, 160, 90)), ((190, 300), (65, 45, 250, 140))):
        rows = candidates(*coords)
        found, diagnostics, digest = build_layout_regions(shape, rows, authored)
        assert found[0]["bbox"] == list(coords)
        assert found[0]["label"] == "observed_panel" and found[0]["coordinate_space"] == "current_px"
        assert found[0]["layout_region"]["rules_sha256"] == digest
        assert diagnostics[0]["boundaries"]["right"]["candidate_ids"] == ["right"]
    many = deepcopy(authored)
    many["regions"] = [{**deepcopy(authored["regions"][0]), "name": f"semantic_{i}"} for i in range(5)]
    assert len(build_layout_regions((120, 200), candidates(20, 30, 160, 90), many)[0]) == 5


def test_candidates_are_filtered_and_repeated_edge_coordinates_are_not_order_dependent():
    authored = rules()
    authored["regions"][0]["boundaries"]["left"].update(selection="unique", center_x_max=.3, height_min=.3, score_min=.8)
    rows = candidates(20, 30, 160, 90)
    rows += [{**rows[0], "id": "duplicate"}, {**rows[0], "id": "noise", "score": .2, "bbox": [5, 40, 6, 42]}]
    first = build_layout_regions((120, 200), rows, authored)[0]
    second = build_layout_regions((120, 200), rows[::-1], authored)[0]
    assert first == second
    assert first[0]["layout_region"]["boundaries"]["left"]["candidate_ids"] == ["duplicate", "left"]


def test_missing_and_ambiguous_geometry_fail_explicitly_without_mask_extent_fallback():
    authored = rules()
    authored["regions"][0]["boundaries"]["left"]["selection"] = "unique"
    rows = candidates(20, 30, 160, 90)
    found, diagnostics, _ = build_layout_regions((120, 200), rows, authored)
    assert not found and diagnostics[0]["issues"][0]["code"] == "boundary_ambiguous"
    authored = rules()
    found, diagnostics, _ = build_layout_regions((120, 200), [], authored)
    assert not found and all(issue["code"] == "boundary_missing" for issue in diagnostics[0]["issues"])
    authored["regions"][0]["boundaries"] = {side: {"kind": "frame_edge"} for side in ("left", "right", "top", "bottom")}
    with pytest.raises(ValueError, match="observed"):
        build_layout_regions((120, 200), rows, authored)


def test_optional_anchor_filters_candidates_but_never_supplies_the_boundary():
    authored = rules()
    authored["regions"][0]["boundaries"]["left"].update(selection="nearest_anchor", anchor={"text": "Section A", "relation": "left_of"})
    rows = candidates(20, 30, 160, 90)
    anchor = {"id": "anchor-A", "text": "Section A", "bbox": [60, 50, 95, 60], "role": "text"}
    found, diagnostics, _ = build_layout_regions((120, 200), rows, authored, anchors=[anchor])
    assert found[0]["bbox"][0] == 20
    assert diagnostics[0]["boundaries"]["left"]["anchor_ids"] == ["anchor-A"]
    repeated = {**anchor, "id": "anchor-B", "bbox": [100, 65, 120, 75]}
    found, diagnostics, _ = build_layout_regions((120, 200), rows, authored, anchors=[anchor, repeated])
    assert not found and diagnostics[0]["issues"][0]["code"] == "anchor_ambiguous"
    authored["regions"][0]["boundaries"]["left"]["anchor"]["center_x_max"] = .5
    assert build_layout_regions((120, 200), rows, authored, anchors=[anchor, repeated])[0]
    found, diagnostics, _ = build_layout_regions((120, 200), rows, authored, anchors=[])
    assert not found and diagnostics[0]["issues"][0]["code"] == "anchor_missing"


@pytest.mark.parametrize("change", ["code", "bbox", "nan", "bad_range"])
def test_invalid_rules_are_rejected(change):
    authored = rules()
    selector = authored["regions"][0]["boundaries"]["left"]
    if change == "code":
        selector["eval"] = "False"
    elif change == "bbox":
        selector["bbox"] = [1, 2, 3, 4]
    elif change == "nan":
        selector["score_min"] = float("nan")
    else:
        selector.update(width_min=.8, width_max=.2)
    with pytest.raises(ValueError):
        build_layout_regions((120, 200), candidates(20, 30, 160, 90), authored)


def test_real_layout_graph_detects_boundaries_on_two_images_and_preserves_spatial_lineage():
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"),
                            build_graph_node("line_rect_layout", node_id="lines"),
                            build_graph_node("layout_regions", node_id="regions", params={"rules": rules()}),
                            build_graph_node("result_output", node_id="result")],
                      edges=[new_graph_edge("source", "image", "lines", "image"),
                             new_graph_edge("source", "image", "regions", "image"),
                             new_graph_edge("lines", "elements", "regions", "elements"),
                             new_graph_edge("regions", "detections", "result", "detections")],
                      output_binding=GraphOutputBinding(result_node_id="result"))
    for shape, box in (((150, 220), (40, 25, 180, 120)), ((210, 320), (75, 40, 275, 170))):
        image = np.full((*shape, 3), 255, np.uint8)
        cv2.rectangle(image, box[:2], box[2:], (0, 0, 0), 1)
        frame = CVFrame.from_roi_image(image, source_identity={"canonical_source_ref": "fixture", "source_revision": 3})
        result, _trace = run_method_flow_on_frame_traced(frame, graph)
        assert result.normalized_status() is CVResultStatus.OK, result.issue_data()
        assert len(result.detections) == 1
        assert result.detections[0]["bbox"] == pytest.approx(box, abs=2)
        assert result.data["spatial"]["current_shape"][:2] == list(shape)
        assert result.data["source_identity"] == frame.data["source_identity"]
        assert result.data["layout_regions"]["regions"][0]["status"] == "matched"


def test_method_empty_diagnostics_reach_agent_evidence():
    frame = CVFrame.from_roi_image(np.zeros((120, 200, 3), np.uint8))
    frame.elements = []
    method = LayoutRegionsCVMethod()
    result = method.run_node_result(frame, {"rules": rules()}, context=CVExecutionContext(mode=CVExecutionMode.PIPELINE))
    assert result.normalized_status() is CVResultStatus.OK_EMPTY
    published = frame.apply_result(result)
    request = SimpleNamespace(roi_rect=(0, 0, 200, 120), execution_recipe_hash="recipe", execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(source_revision=1)))
    evidence = _frame_evidence(published, request)
    assert evidence["layout_regions"]["regions"][0]["issues"][0]["code"] == "boundary_missing"


@pytest.mark.parametrize("space", ["base_roi", "source_px", "unknown", None])
def test_explicit_foreign_candidate_and_anchor_spaces_are_rejected(space):
    rows = candidates(20, 30, 160, 90)
    rows[0]["coordinate_space"] = space
    with pytest.raises(ValueError, match="current_px"):
        build_layout_regions((120, 200), rows, rules())
    with pytest.raises(ValueError, match="current_px"):
        build_layout_regions((120, 200), candidates(20, 30, 160, 90), rules(),
                             anchors=[{"bbox": [60, 50, 95, 60], "text": "anchor", "coordinate_space": space}])


@pytest.mark.parametrize("change", ["missing", "malformed", "shape", "matrix", "transformed", "identity_after_transform"])
def test_wrapper_rejects_unproven_and_transformed_inherited_geometry(change):
    frame = CVFrame.from_roi_image(np.zeros((120, 200, 3), np.uint8))
    frame.elements = candidates(20, 30, 160, 90)
    if change == "missing":
        frame.data.pop("spatial")
    elif change == "malformed":
        frame.data["spatial"] = {"current_shape": [120, 200, 3]}
    elif change == "shape":
        frame.data["spatial"]["current_shape"] = [100, 200, 3]
    elif change == "matrix":
        frame.data["spatial"]["base_to_current"] = "identity"
    elif change == "transformed":
        frame.data["spatial"]["base_to_current"][0][2] = 10
        frame.data["spatial"]["current_to_base"][0][2] = -10
        frame.data["spatial"]["spatial_generation"] = 1
    else:
        frame.data["spatial"]["spatial_generation"] = 2
    result = LayoutRegionsCVMethod().run_node_result(frame, {"rules": rules()})
    assert result.normalized_status() is CVResultStatus.USER_CONFIG_ERROR
    assert result.issue_data()[0]["code"] == "layout_spatial_unproven"
    assert result.detections is None


def test_finite_agent_rules_schema_owner_validation_and_stale_patch():
    runtime, panel = _runtime_with_cv_panel()
    panel.method_params_editor = _MethodParamsEditor("Layout-Regions", {"rules": rules()})
    _mode, _defs, _defaults, schema = method_parameter_contract(panel, "Layout-Regions")
    assert Draft202012Validator(schema).is_valid({"rules": rules()})
    for kind in ("cv.create_graph_draft", "cv.patch_graph_spec"):
        Draft202012Validator.check_schema(cv_workflow_input_schemas()[kind])
    changed = rules()
    changed["regions"][0]["name"] = "renamed"
    request = ActionRequest("cv.apply_param_patch", {"patch": {"rules": changed}})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    panel.method_params_editor._params["rules"]["regions"][0]["name"] = "user_edit"
    applied = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.error_code == "agent.cv.param_patch_stale"
    with pytest.raises(ValueError, match="only"):
        _validate_structured_graph_params("ai_request", {"rules": rules()})
    spec = ActionSpec(kind="cv.patch_graph_spec", competence="cv", title="patch")
    params, error = _normalize_graph_node_param_patch(SimpleNamespace(node_type="layout_regions", params={}), {"rules": rules()},
                                                    cv_mode="general", spec=spec, adapter_key="cv")
    assert error is None and params["rules"] == rules()


@pytest.mark.parametrize("operation", ["add_node", "insert_node"])
def test_graph_add_and_insert_apply_rules_through_typed_owner(operation):
    source = build_graph_node("text_anchor_region", node_id="ocr")
    sink = build_graph_node("result_output", node_id="result")
    edge = new_graph_edge("ocr", "detections", "result", "detections")
    original = GraphSpec(nodes=[source, sink], edges=[edge],
                         output_binding=GraphOutputBinding(result_node_id="result"))
    payload = {"op": operation, "node_type": "layout_regions", "params": {"rules": rules()}}
    if operation == "insert_node":
        payload.update(source_node_id="ocr", source_port_key="detections",
                       target_node_id="result", target_port_key="detections")
    spec = ActionSpec(kind="cv.patch_graph_spec", competence="cv", title="patch")
    patched, _operations, _warnings, error = _apply_graph_patch_operations(
        [payload], current_graph_spec=original, spec=spec, adapter_key="cv")
    assert error is None, error
    assert next(node for node in patched.nodes if node.node_type == "layout_regions").params["rules"] == rules()
    assert all(node.node_type != "layout_regions" for node in original.nodes)
    payload["node_type"] = "ai_request"
    rejected, _operations, _warnings, error = _apply_graph_patch_operations(
        [payload], current_graph_spec=original, spec=spec, adapter_key="cv")
    assert rejected is None and error.error_code == "agent.cv.graph_structured_params_invalid"
