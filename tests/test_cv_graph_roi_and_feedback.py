"""Small graph regressions. No model downloads, subprocess workers or frame series."""
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.frame_trials.controller import FrameTrialsController
from screen_selector.cv.methods.core.spatial import CVSpatialUpdate
from screen_selector.cv.methods.core.types import CVFrame, CVResult
from screen_selector.cv.pipeline import registry
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import default_definition
from screen_selector.cv.pipeline.method_graph_ui.composition_runtime import execute_composition
from screen_selector.cv.pipeline.method_graph_ui.connection_impact import preview_graph_connection_impact
from screen_selector.cv.pipeline.method_graph_ui.data_operation_contracts import evaluate_data_operation
from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import CVMethodGraphViewWidget
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, new_graph_edge
from screen_selector.cv.pipeline.method_graph_ui.runtime_diff import _format_payload_changes


@pytest.mark.parametrize("timeline", ["a", "other"])
def test_trial_navigation_discards_previous_result_and_late_reply(timeline):
    changes = []
    owner = SimpleNamespace(
        pinned=False, viewing=True, run_id="run", frame_index=2, selected_result=object(),
        manifest={"metadata": {"indices": [2], "timeline_id": "a", "timeline_revision": 1, "source_generation": 1}},
        _source_identity=lambda: (4, timeline, 1, 1), _closed=SimpleNamespace(is_set=lambda: False),
        _pending_preview=object(), _preview_generation=7, _preview_jobs=SimpleNamespace(cancel=changes.append),
        tr=str, _present=lambda image, text: changes.append(image), _refresh_runtime=lambda: changes.append("refresh"),
        changed=SimpleNamespace(emit=lambda: changes.append("changed")),
    )
    for name in ("_preview_revision", "_change_selection", "show_frame"):
        setattr(owner, name, getattr(FrameTrialsController, name).__get__(owner))
    stale = SimpleNamespace(request=SimpleNamespace(context_revision=owner._preview_revision()))
    assert FrameTrialsController.intercept_navigation(owner, 3)
    FrameTrialsController._preview_ready(owner, stale)
    assert owner.frame_index == 3 and owner.selected_result is None and owner._pending_preview is None
    assert changes[-3:] == [None, "refresh", "changed"]


def test_equal_descriptions_are_not_pixel_equality():
    info = [{"port_key": "mask", "kind": "mask", "summary": "8 x 8", "available": True}]
    diff = _format_payload_changes(current_payloads=info, previous_payloads=info, label="outputs")
    assert "payload content not compared" in "\n".join(diff)


def test_graph_label_distinguishes_trace_from_only_timed_methods():
    from screen_selector.cv.processing.image_processor import format_metrics_label
    panel = SimpleNamespace(last_metrics={"runtime": "advanced_method_flow", "method_flow_nodes": 7,
                            "method_flow_methods": 2, "pipeline_steps": [{"ms": 11}, {"ms": 20}]})
    label = format_metrics_label(panel, "Pipeline")
    assert all(value in label for value in ("7", "2", "31"))


def test_normalization_does_not_build_unrelated_methods(monkeypatch):
    expected = registry.normalize_step_params("canny", {"threshold1": 10, "missing": True})
    monkeypatch.setattr(registry, "get_step_definitions_from_registry", lambda **kw: pytest.fail("whole registry"))
    assert registry.normalize_step_params("canny", {"threshold1": 10}) == expected


def test_wire_preview_reports_actual_source_duplicate_and_extra_wire(qapp):
    nodes = [build_graph_node("source_image", node_id=k, title=k) for k in ("First", "Second")]
    nodes.extend([build_graph_node("image_blend", node_id="mix"), build_graph_node("merge_image", node_id="many")])
    graph = GraphSpec(nodes=nodes, edges=[new_graph_edge("First", "image", "mix", "image_b"),
                                         new_graph_edge("First", "image", "many", "images")])
    view = SimpleNamespace(_node_items={n.id: SimpleNamespace(node=n) for n in nodes},
                           _graph_spec=graph, _drag_connection={})

    def preview(source, target, key):
        impact = preview_graph_connection_impact(graph, source_node_id=source, source_port_key="image",
                                                 target_node_id=target, target_port_key=key)
        return impact.ok, CVMethodGraphViewWidget._build_drag_preview_tooltip(
            view, request=(source, "image", target, key), impact=impact)

    ok, occupied = preview("Second", "mix", "image_b")
    assert not ok and "First:image" in occupied and "image_b" in occupied
    ok, duplicate = preview("First", "many", "images")
    assert not ok and "First:image" in duplicate and "images" in duplicate
    ok, added = preview("Second", "many", "images")
    assert ok and "2" in added and len(graph.edges) == 2


def _parent():
    image = np.full((16, 20, 3), 200, np.uint8)
    original = CVFrame.from_roi_image(image, source_identity={"frame": "crop", "revision": 7})
    crop = image[4:, 6:]
    transform = CVSpatialUpdate.from_matrix([[1, 0, -6], [0, 1, -4], [0, 0, 1]], output_shape=crop.shape)
    return original.apply_result(CVResult(image=crop, spatial_update=transform))


def test_mcp_number_spelling_preserves_the_pinned_definition():
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import validate_definition

    body = default_definition("roi_map")
    coverage = next(n for n in body["graph"]["nodes"] if n["id"] == "coverage")
    original = coverage["params"]["threshold"]
    assert original == 1.0
    coverage["params"]["threshold"] = 1
    validate_definition(body)
    coverage["params"]["threshold"] = 1.25
    with pytest.raises(ValueError, match="digest"):
        validate_definition(body)


def _batch(frame, records):
    return execute_composition("roi_map", {"definition": default_definition("roi_map"), "on_error": "collect"},
        {"image": frame.image, "detections": records}, {"image": frame, "detections": frame}).outputs["values"]


def _place(frame, batch, key="mask"):
    return evaluate_data_operation("place_roi_masks", {"mask_key": key}, {"image": frame.image, "values": batch},
                                   input_frames={"image": frame, "values": frame})


def test_roi_collect_and_reproject_overlaps_inside_cropped_parent(qapp):
    frame = _parent()
    groups = [[{"id": "same", "bbox": [1, 2, 6, 8], "provider": "one"}],
              [{"id": "same", "bbox": [3, 5, 9, 10], "score": .7}]]
    records = evaluate_data_operation("collect_detections", {}, {"detections": groups},
        input_frames={"z": frame, "a": frame}, source_ports=[("n", "left"), ("n", "right")])["detections"]
    assert records[0]["id"] != records[1]["id"] and records[1]["score"] == .7
    assert records[0]["provider"] == "one" and groups[0][0]["id"] == "same"
    assert [r["origin"]["port"] for r in records] == ["left", "right"]
    batch = _batch(frame, records)
    for item, level in zip(batch.value["items"], [80, 175]):
        item["outputs"]["mask"].fill(level)
    result = _place(frame, batch)
    expected = np.zeros((12, 14), np.uint8)
    expected[2:8, 1:6] = 80
    expected[5:10, 3:9] = 175
    np.testing.assert_array_equal(result["mask"], expected)
    assert result["values"].value == {"processed": 2, "skipped": 0, "errors": 0}
    with pytest.raises(ValueError, match="missing"):
        _place(frame, batch, "missing")
    batch.value["source_identity"]["revision"] = "8"
    with pytest.raises(ValueError, match="source"):
        _place(frame, batch)


def test_roi_distinguishes_empty_from_partial_and_complete_failure(qapp):
    frame = _parent()
    assert not _place(frame, _batch(frame, []))["mask"].any()
    bad = {"bbox": [30, 30, 40, 40]}
    good = {"bbox": [1, 2, 6, 8]}
    assert _place(frame, _batch(frame, [bad, good]))["values"].value["errors"] == 1
    with pytest.raises(ValueError, match="failed"):
        _place(frame, _batch(frame, [bad]))


def test_named_mask_uses_its_own_rotation_and_rejects_broken_geometry(qapp):
    from screen_selector.cv.methods.core.spatial import CVSpatialState

    frame = _parent()
    batch = _batch(frame, [{"bbox": [1, 2, 4, 4]}])
    item = batch.value["items"][0]
    original = np.array([[10, 20, 30], [40, 50, 60]], dtype=np.uint8)
    item["outputs"]["rotated"] = np.rot90(original).copy()
    rotation = CVSpatialUpdate.from_matrix([[0, 1, 0], [-1, 0, 2], [0, 0, 1]], output_shape=(3, 2))
    state = CVSpatialState.from_data(item["roi"]["crop_spatial"])
    item["output_spatial"]["rotated"] = state.apply_update(rotation).to_data()
    expected = np.zeros((12, 14), dtype=np.uint8)
    expected[2:4, 1:4] = original
    np.testing.assert_array_equal(_place(frame, batch, "rotated")["mask"], expected)
    item["output_spatial"]["rotated"]["current_to_base"][1] = [0, 0, 0]
    with pytest.raises(ValueError, match="invertible"):
        _place(frame, batch, "rotated")
