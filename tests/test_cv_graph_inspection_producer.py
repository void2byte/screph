from copy import deepcopy

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.method_graph_ui.composition_runtime import ROI_BATCH_SCHEMA
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import _build_edge_payload_entry, _build_port_payloads
from screen_selector.cv.pipeline.method_graph_ui.inspection_geometry import resolve_inspection_geometry
from screen_selector.cv.pipeline.method_graph_ui.models import GraphEdgeSpec, GraphNodeSpec, GraphPortSpec
from screen_selector.cv.pipeline.trace_preview_budget import TracePreviewBudget
from screen_selector.cv.programmable.values import CVValuePayload


def _frame(*, source="frame-a", width=100, height=80):
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:, :, 2] = 160
    return CVFrame.from_roi_image(image, source_identity={"source_ref": source, "revision": "sha256:frozen"})


def _port(kind, key=None):
    return GraphPortSpec(key=key or kind, kind=kind, label=kind)


def test_canonical_detection_defaults_are_validated_and_metadata_matches_frozen_frame():
    frame = _frame(width=2000, height=1000)
    records = [{"id": "good", "bbox": [10, 20, 100, 200]},
               {"id": "invalid", "bbox": [20, 10, 5, 50]},
               {"id": "xywh", "bbox": [50, 50, 20, 30], "bbox_format": "xywh"}]
    original = deepcopy(records)
    payload = _build_port_payloads([_port("detections")], {"detections": records}, frame=frame)[0]
    geometry = payload["table"]["row_geometry"]
    preview = payload["inspection_preview"]
    assert len(geometry) == len(payload["table"]["rows"]) == 3
    assert geometry[0]["bbox_format"] == "xyxy"
    assert geometry[0]["coordinate_space"] == "input_image_px"
    assert geometry[1] == {}
    assert geometry[2]["bbox_format"] == "xywh"
    assert preview["image_size"] == [2000, 1000]
    assert preview["qimg"].width() <= 512 and preview["qimg"].height() <= 320
    assert preview["qimg"].pixelColor(0, 0).red() == 160
    assert preview["spatial"] == frame.data["spatial"]
    assert not resolve_inspection_geometry(preview, geometry[0]).reason
    assert records == original
    assert frame.image.shape == (1000, 2000, 3)


@pytest.mark.parametrize("missing", ["source_identity", "spatial", "invalid_spatial_shape", "null_spatial_matrix"])
def test_missing_frame_provenance_does_not_create_inspection_projection(missing):
    frame = _frame()
    if missing == "invalid_spatial_shape":
        frame.data["spatial"]["current_shape"] = [1, 2, 3]
    elif missing == "null_spatial_matrix":
        frame.data["spatial"]["base_to_current"] = None
    else:
        frame.data.pop(missing)
    payload = _build_port_payloads([_port("detections")], {"detections": [{"bbox": [1, 2, 20, 30]}]}, frame=frame)[0]
    assert payload["table"]["row_geometry"] == [{}]
    assert "inspection_preview" not in payload


def test_per_port_frame_is_authoritative_and_unknown_elements_remain_unprojected():
    frame = _frame(source="fallback")
    second = _frame(source="port-specific")
    records = [{"bbox": [1, 2, 20, 30], "bbox_format": "xyxy", "coordinate_space": "input_image_px"}]
    ports = [_port("detections", "specific"), _port("detections", "missing"), _port("elements", "explicit"), _port("elements", "unknown")]
    payloads = _build_port_payloads(ports, {"specific": records, "missing": records, "explicit": records,
                                         "unknown": [{"bbox": [1, 2, 20, 30]}]},
                                   frame=frame, frames={"specific": second, "missing": None})
    assert payloads[0]["inspection_preview"]["source_identity"]["source_ref"] == "port-specific"
    assert "inspection_preview" not in payloads[1]
    assert payloads[2]["inspection_preview"]["source_identity"]["source_ref"] == "fallback"
    assert payloads[2]["table"]["row_geometry"][0]["coordinate_space"] == "input_image_px"
    assert payloads[3]["table"]["row_geometry"] == [{}]
    assert "inspection_preview" not in payloads[3]


def test_source_spatial_or_space_disagreement_is_preserved_for_fail_closed_consumer():
    frame = _frame()
    records = [{"bbox": [1, 2, 20, 30], "coordinate_space": "source_image_px"},
               {"bbox": [1, 2, 20, 30], "source_identity": {"source_ref": "other"}},
               {"bbox": [1, 2, 20, 30], "spatial": {"spatial_generation": 99}}]
    payload = _build_port_payloads([_port("detections")], {"detections": records}, frame=frame)[0]
    reasons = [resolve_inspection_geometry(payload["inspection_preview"], row).reason for row in payload["table"]["row_geometry"]]
    assert reasons == ["coordinate_space_mismatch", "source_mismatch", "spatial_mismatch"]


def test_roi_batch_table_shows_each_outcome_and_projects_parent_input_not_crop():
    frame = _frame(width=300, height=200)
    spatial = frame.data["spatial"]
    source = frame.data["source_identity"]
    roi = {"bbox": [50, 60, 90, 100], "bbox_format": "xyxy", "coordinate_space": "input_image_px", "spatial": spatial}
    value = CVValuePayload({"schema": ROI_BATCH_SCHEMA, "source_identity": source, "items": [
        {"index": 0, "object_id": "object-a", "status": "ok", "roi": roi, "outputs": {"values": {"score": 0}}, "error": ""},
        {"index": 1, "object_id": "object-b", "status": "error", "roi": roi, "outputs": {}, "error": "detector unavailable"}]})
    payload = _build_port_payloads([_port("values")], {"values": value}, frame=frame)[0]
    table = payload["table"]
    assert table["columns"] == ["index", "object_id", "status", "error", "outputs"]
    assert len(table["rows"]) == len(table["row_geometry"]) == 2
    assert table["rows"][1]["error"] == "detector unavailable"
    assert table["error_rows"] == [1]
    assert "score: 0" in table["rows"][0]["outputs"]
    preview = payload["inspection_preview"]
    assert preview["image_size"] == [300, 200]
    assert (preview["qimg"].width(), preview["qimg"].height()) == (300, 200)
    assert resolve_inspection_geometry(preview, table["row_geometry"][0]).bbox == (50, 60, 90, 100)
    assert value.value["items"][0]["roi"]["bbox"] == [50, 60, 90, 100]


def test_edge_payload_uses_same_metadata_contract_as_ports():
    frame = _frame()
    source = GraphNodeSpec(id="source", node_type="detector", title="Detector", outputs=(_port("detections"),))
    target = GraphNodeSpec(id="target", node_type="consumer", title="Consumer", inputs=(_port("detections"),))
    edge = GraphEdgeSpec(id="edge", source_node_id="source", source_port_key="detections", target_node_id="target", target_port_key="detections")
    entry = _build_edge_payload_entry(edge, nodes_by_id={"source": source, "target": target},
                                      value=[{"bbox": [1, 2, 20, 30]}], frame=frame)
    assert entry["state"] == "carried"
    assert not resolve_inspection_geometry(entry["inspection_preview"], entry["table"]["row_geometry"][0]).reason


def test_shared_budget_counts_inspection_images_in_nested_trace_and_edges_once():
    first = QImage(80, 60, QImage.Format.Format_RGB32)
    first.fill(QColor("red"))
    second = QImage(80, 60, QImage.Format.Format_RGB32)
    second.fill(QColor("blue"))
    preview = {"qimg": first, "image_size": [800, 600], "coordinate_space": "input_image_px"}
    nested = {"trace": [{"output_payloads": [{"inspection_preview": preview}]}],
              "edge_payloads": [{"inspection_preview": {**preview, "qimg": second}}]}
    entry = {"qimg": first, "inspection_preview": preview, "nested_runs": [nested]}
    budget = TracePreviewBudget(first.sizeInBytes())
    captured = budget.capture_entry(entry)
    assert budget.used_bytes == first.sizeInBytes()
    assert captured["qimg"] is captured["inspection_preview"]["qimg"]
    shared = captured["nested_runs"][0]["trace"][0]["output_payloads"][0]["inspection_preview"]
    assert shared["qimg"] is captured["qimg"]
    assert shared["image_size"] == [800, 600]
    assert shared["debug"]["preview_projection"]["source_size"] == [800, 600]
    omitted = captured["nested_runs"][0]["edge_payloads"][0]["inspection_preview"]
    assert omitted["qimg"] is None
    assert omitted["debug"]["preview_projection"]["kind"] == "omitted_budget"
    assert preview["qimg"] is first and nested["edge_payloads"][0]["inspection_preview"]["qimg"] is second
    assert budget.capture_entry(captured)["qimg"] is captured["qimg"]
    assert budget.used_bytes == first.sizeInBytes()


def test_ports_with_same_frozen_image_reuse_one_inspection_thumbnail():
    frame = _frame()
    records = [{"bbox": [1, 2, 20, 30], "bbox_format": "xyxy", "coordinate_space": "input_image_px"}]
    payloads = _build_port_payloads([_port("detections"), _port("elements")], {"detections": records, "elements": records}, frame=frame)
    assert payloads[0]["inspection_preview"]["qimg"] is payloads[1]["inspection_preview"]["qimg"]


def test_unknown_element_format_remains_inspectable_without_runtime_exception():
    frame = _frame()
    payload = _build_port_payloads([_port("elements")], {"elements": [
        {"bbox": [1, 2, 20, 30], "bbox_format": ["xyxy"], "coordinate_space": "input_image_px"}]}, frame=frame)[0]
    assert payload["table"]["row_geometry"] == [{}]
    assert payload["table"]["rows"]
    assert "inspection_preview" not in payload
