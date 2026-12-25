"""Explicit measurement values replace hidden Industrial execution history."""

import copy
import json

import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.measurement_values import validate_measurement_envelope
from screen_selector.cv.methods import get_method_by_step_type
from screen_selector.cv.methods.core.types import CVExecutionContext, CVExecutionMode, CVFrame, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from screen_selector.cv.programmable.values import CVValuePayload
from screen_selector.cv.result_store.package_writer import build_returned_data_projection


def _frame():
    return CVFrame.from_roi_image(np.zeros((30, 40, 3), np.uint8),
                                 source_identity={"canonical_source_ref": "test://measurements", "source_revision": 3})


def _run_step(method, frame, params, step_id):
    return method.run_node_result(frame, params, context=CVExecutionContext(
        mode=CVExecutionMode.PIPELINE, step_id=step_id, step_type=method.step_type))


def _node(kind, identity, params=None):
    return build_graph_node(kind, node_id=identity, params=params or {}, cv_mode=AppMode.INDUSTRIAL)


def _graph(nominal):
    return GraphSpec(cv_mode=AppMode.INDUSTRIAL,
        nodes=[_node(kind, identity, params) for kind, identity, params in (
            ("source_image", "source", {}),
            ("measure_distance", "measure", {"x1": 0, "y1": 0, "x2": 3, "y2": 4}),
            ("check_tolerance", "tolerance", {"measurement": "distance", "units": "px", "nominal": nominal}),
            ("condition_value", "condition", {"path": "/passed", "operator": "eq", "expected": True}),
            ("preprocess_gamma", "pass_image", {"gamma": 1}),
            ("preprocess_grayscale", "fail_image", {}),
            ("if_image", "choice", {}), ("result_output", "result", {}))],
        edges=[new_graph_edge(*edge) for edge in (
            ("source", "image", "measure", "image"), ("measure", "values", "tolerance", "values"),
            ("tolerance", "values", "condition", "values"), ("condition", "condition", "choice", "condition"),
            ("source", "image", "pass_image", "image"), ("source", "image", "fail_image", "image"),
            ("pass_image", "image", "choice", "true_image"), ("fail_image", "image", "choice", "false_image"),
            ("choice", "image", "result", "image"), ("tolerance", "values", "result", "values"))],
        output_binding=GraphOutputBinding(result_node_id="result"))


@pytest.mark.parametrize("nominal,passed", [(5, True), (7, False)])
def test_measurement_tolerance_condition_and_lazy_branch_are_executable(nominal, passed):
    graph = _graph(nominal)
    assert compile_graph_spec(graph).compatible
    result, trace = run_method_flow_on_frame_traced(_frame(), graph)
    assert not result.issue_data()
    envelope = validate_measurement_envelope(result.values)
    assert envelope["passed"] is passed
    assert envelope["measurements"][0]["quantities"]["distance"] == {"value": 5.0, "unit": "px"}
    assert envelope["measurements"][0]["measurement_id"] == "measure:distance:0"
    assert envelope["source"]["identity"]["source_revision"] == "3"
    table = next(item for entry in trace if entry["id"] == "tolerance"
                 for item in entry["output_payloads"] if item["port_key"] == "values")["table"]
    assert table["rows"][0]["unit"] == "px"
    assert table["rows"][0]["passed"] == str(passed)
    ids = {entry["id"] for entry in trace}
    assert ("pass_image" if passed else "fail_image") in ids
    assert ("fail_image" if passed else "pass_image") not in ids


def test_values_only_result_has_no_fake_image_and_preserves_producer_coordinates():
    graph = GraphSpec(cv_mode=AppMode.INDUSTRIAL,
        nodes=[_node("source_image", "source"), _node("preprocess_resize", "resize", {"mode": "scale", "scale": .5}),
               _node("measure_distance", "measure", {"x2": 3, "y2": 4}), _node("result_output", "result")],
        edges=[new_graph_edge(*edge) for edge in (("source", "image", "resize", "image"),
               ("resize", "image", "measure", "image"), ("measure", "values", "result", "values"))],
        output_binding=GraphOutputBinding(result_node_id="result"))
    result, _ = run_method_flow_on_frame_traced(_frame(), graph)
    assert not result.issue_data()
    assert result.preview_qimg is None
    envelope = validate_measurement_envelope(result.values)
    assert envelope["source"]["spatial"]["current_shape"][:2] == [15, 20]
    assert envelope["source"]["spatial"]["current_to_base"][0][0] == 2.0
    row = envelope["measurements"][0]
    assert row["geometry"]["points_px"]["end"] == {"x": 3.0, "y": 4.0}
    assert row["quantities"]["distance"] == {"value": 5.0, "unit": "px"}
    stored = build_returned_data_projection(result_payloads={"values": result.values},
                                            metrics_payload={}, mask=None, contours=None)
    assert CVValuePayload.from_data(json.loads(json.dumps(stored))["values"]).value == envelope


@pytest.mark.parametrize("units,area_unit,area", [("px", "px2", 100.0), ("mm", "mm2", 25.0)])
def test_contour_quantities_have_exact_units_and_input_object_references(units, area_unit, area):
    frame = _frame()
    square = np.array([[[1, 1]], [[11, 1]], [[11, 11]], [[1, 11]]], np.int32)
    frame.contours = [square, square + [15, 0]]
    params = {"selection_policy": "all", "units": units, "mm_per_pixel": .5}
    first = _run_step(get_method_by_step_type("measure_contour", cv_mode=AppMode.INDUSTRIAL), frame, params, "first")
    assert not first.issue_data()
    next_frame = frame.apply_result(first)
    second = _run_step(get_method_by_step_type("measure_contour", cv_mode=AppMode.INDUSTRIAL), next_frame, params, "second")
    assert not second.issue_data()
    measurements = validate_measurement_envelope(second.values)["measurements"]
    assert [row["object_ref"]["index"] for row in measurements] == [0, 1]
    assert measurements[0]["quantities"]["area"] == {"value": area, "unit": area_unit}
    assert measurements[0]["basis"]["kind"] == ("pixel_geometry" if units == "px" else "mm_per_pixel")
    evidence = second.data["industrial"]["measurements"]
    assert len(evidence) == 4 and len({row["measurement_id"] for row in evidence}) == 4
    assert all(row["measurement_id"].startswith("second:") for row in measurements)
    next_frame = next_frame.apply_result(second)
    tolerance = _run_step(get_method_by_step_type("check_tolerance", cv_mode=AppMode.INDUSTRIAL), next_frame,
                         {"measurement": "area", "units": area_unit, "nominal": area}, "tolerance")
    assert validate_measurement_envelope(tolerance.values)["passed"] is True
    wrong = _run_step(get_method_by_step_type("check_tolerance", cv_mode=AppMode.INDUSTRIAL), next_frame,
                     {"measurement": "area", "units": units, "nominal": area}, "wrong_unit")
    assert wrong.normalized_status() == CVResultStatus.USER_CONFIG_ERROR and wrong.values is None


def test_tolerance_consumes_connected_values_not_accumulated_history_and_rejects_stale_source():
    frame = _frame()
    measured = _run_step(get_method_by_step_type("measure_distance", cv_mode=AppMode.INDUSTRIAL), frame, {"x2": 3, "y2": 4}, "measure")
    frame.values = measured.values
    frame.data["industrial"] = {"measurements": [{"kind": "distance", "value": 9999, "unit": "px"}]}
    params = {"measurement": "distance", "units": "px", "nominal": 5}
    checked = _run_step(get_method_by_step_type("check_tolerance", cv_mode=AppMode.INDUSTRIAL), frame, params, "check")
    assert checked.values.value["passed"] is True
    stale = copy.deepcopy(measured.values.value)
    stale["source"]["identity"]["source_revision"] = "2"
    frame.values = CVValuePayload(stale)
    rejected = _run_step(get_method_by_step_type("check_tolerance", cv_mode=AppMode.INDUSTRIAL), frame, params, "check")
    assert rejected.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert rejected.values is None
    frame.values = None
    assert _run_step(get_method_by_step_type("check_tolerance", cv_mode=AppMode.INDUSTRIAL), frame, params, "check").normalized_status() == CVResultStatus.USER_CONFIG_ERROR


@pytest.mark.parametrize("units", ["px", "mm"])
def test_requested_measurement_space_keeps_only_geometry_with_its_explicit_basis(units):
    frame = _frame()
    frame.contours = [np.array([[[5, 5]], [[15, 5]], [[15, 15]], [[5, 15]]], np.int32)]
    transform = [[.5, 0, 10], [0, .5, 20], [0, 0, 1]]
    frame.data["industrial"] = {"spatial": {"world_transform": transform}}
    measured = _run_step(get_method_by_step_type("measure_circle", cv_mode=AppMode.INDUSTRIAL),
                         frame, {"units": units}, "circle")
    assert not measured.issue_data()
    row = validate_measurement_envelope(measured.values)["measurements"][0]
    assert row["quantities"]["radius"]["unit"] == units
    if units == "mm":
        assert row["coordinate_space"] == "world_mm"
        assert row["basis"] == {"kind": "world_transform", "matrix": transform}
        assert row["geometry"]["center_mm"] == {"x": 15.0, "y": 25.0}
    else:
        assert row["coordinate_space"] == "current_px"
        assert row["basis"] == {"kind": "pixel_geometry"}
        assert row["geometry"]["center_px"] == {"x": 10.0, "y": 10.0}
        assert "center_mm" not in row["geometry"]


def test_measurement_run_persistence_keeps_exact_values_and_validates_tampered_decision(tmp_path):
    from test_industrial_cv_store import _plan, _run
    from screen_selector.cv.industrial.store import IndustrialCvRunStore
    from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
    result = _run(_plan(), run_id="typed_values")
    original = result.run.outputs["action_1"]["values"]
    store = IndustrialCvRunStore.at(tmp_path / "industrial", session_id="typed_session")
    stored = store.persist(result)
    disk = json.loads((store.layout.root / stored.run_ref).read_text(encoding="utf-8"))
    reloaded = IndustrialCvRun.from_dict(disk)
    assert reloaded.outputs["action_1"]["values"] == original
    envelope = CVValuePayload.from_data(original).value
    assert envelope["source"]["binding_status"] == "bound"
    assert envelope["source"]["identity"]["content_hash"]
    envelope["passed"] = True  # No decisions: the aggregate must be null, not forged success.
    disk["outputs"]["action_1"]["values"] = CVValuePayload(envelope).to_data()
    with pytest.raises(ValueError, match="Aggregate"):
        IndustrialCvRun.from_dict(disk)
