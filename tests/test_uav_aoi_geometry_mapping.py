"""Mapper -> REGION geometry decoder and preview summary, without runner or Qt.

Evidence rows are explicit fixtures in the shape emitted by segment_regions.
OpenCV's occupied-pixel bbox and a contour's tight geometric bbox may differ.
"""
from copy import deepcopy
import json

import numpy as np
import pytest

from screen_selector.cv.uav.domain.markup import (
    UavMarkupRefPackage,
    map_uav_run_to_markup_refs,
)
from screen_selector.cv.uav.domain.runs import UavCvRun
from screen_selector.cv.uav.geometry import normalized_bounds
from screen_selector.cv.uav.plan_preview import _geometry_bounds, build_uav_plan_dry_run_source_preview
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryV1


ARTIFACT_REFS = {"segments": "artifacts/segments.jsonl"}
CONTOUR = [[12, 8], [12, 18], [32, 18], [32, 8]]


def _run(polygon=None, offset=(0, 0)):
    segment = {
        "segment_id": "seg_000001", "frame_id": "frame-one", "space": "frame_px",
        "bbox": {"x": 12, "y": 8, "width": 21, "height": 11},
        "centroid": {"x": 22, "y": 13}, "area_px2": 200, "backend": "threshold",
    }
    if polygon is not None:
        segment["polygon"] = deepcopy(polygon)
    return UavCvRun(
        run_id="aoi-run", plan_id="aoi-plan", status="completed",
        outputs={"segment": {"data": {"uav": {
            "segments": [segment],
            "preprocessing": {"roi": {"x": offset[0], "y": offset[1], "space": "frame_px"}},
        }}}},
    )


def test_shared_region_decoder_positive_control():
    expected = GeometryV1.rect(GeometryBounds.from_xywh(12, 8, 21, 11),
                               coordinate_space="frame_px")
    assert GeometryV1.from_payload(expected.to_payload()) == expected


@pytest.mark.parametrize("polygon", [None, CONTOUR], ids=["bbox", "contour"])
@pytest.mark.parametrize("offset", [(0, 0), (100, 50)], ids=["frame", "roi"])
def test_mapped_aoi_is_geometry_v1_and_preserves_evidence(polygon, offset):
    run = _run(polygon, offset)
    before = deepcopy(run.to_dict())
    package = map_uav_run_to_markup_refs(run, artifact_refs=ARTIFACT_REFS)
    assert len(package.refs) == 1
    ref = package.refs[0]
    geometry = GeometryV1.from_payload(ref.geometry)
    assert geometry.coordinate_space == "frame_px"
    assert geometry.kind.value == ("polygon" if polygon else "rect")
    width, height = (20, 10) if polygon else (21, 11)
    bounds = {"x": 12 + offset[0], "y": 8 + offset[1], "w": width, "h": height}
    assert geometry.bounds.to_bbox_payload() == bounds
    if polygon:
        assert set(geometry.points) == {(x + offset[0], y + offset[1]) for x, y in polygon}
        assert ref.geometry["winding"] == "clockwise_screen"
    images = {"frame-one": np.zeros((128, 192, 3), dtype=np.uint8)}
    preview = build_uav_plan_dry_run_source_preview(
        images.get,
        {"plan": {"actions": [{"action_id": "segment", "source_ref": "frame-one"}]},
         "candidates": [ref.to_dict()]},
        selected_candidate_id=ref.markup_candidate_id,
    )
    assert preview["available"] and preview["overlay_available"]
    assert not preview["blockers"]
    assert preview["source_ref"] == "frame-one"
    assert preview["candidate_bounds"] == {
        "x": bounds["x"], "y": bounds["y"], "width": width, "height": height,
    }
    assert ref.markup_candidate_id == "uav:aoi-run:segment:segment:seg_000001"
    assert (ref.run_id, ref.action_id, ref.frame_id) == ("aoi-run", "segment", "frame-one")
    assert (ref.type_id, ref.evidence_kind, ref.evidence_id) == ("AOI", "segment", "seg_000001")
    assert ref.source_artifact_ref == ARTIFACT_REFS["segments"]
    assert ref.properties == {
        "area_px2": 200, "space": "frame_px", "backend": "threshold",
        "centroid": {"x": 22 + offset[0], "y": 13 + offset[1]},
    }
    restored = UavMarkupRefPackage.from_dict(json.loads(json.dumps(package.to_dict())))
    assert restored.to_dict() == package.to_dict()
    assert GeometryV1.from_payload(restored.refs[0].geometry) == geometry
    assert run.to_dict() == before


def test_concave_aoi_is_not_replaced_by_its_bbox():
    polygon = [[0, 0], [6, 0], [6, 2], [2, 2], [2, 6], [0, 6]]
    run = _run(polygon, (100, 50))
    segment = run.outputs["segment"]["data"]["uav"]["segments"][0]
    segment.update(bbox={"x": 0, "y": 0, "width": 7, "height": 7},
                   area_px2=20, centroid={"x": 2.2, "y": 2.2})
    ref = map_uav_run_to_markup_refs(run).refs[0]
    geometry = GeometryV1.from_payload(ref.geometry)
    assert set(geometry.points) == {(x + 100, y + 50) for x, y in polygon}
    assert geometry.bounds.to_bbox_payload() == {"x": 100, "y": 50, "w": 6, "h": 6}
    assert geometry.contains_point((101, 55))
    assert not geometry.contains_point((104, 54))


@pytest.mark.parametrize("polygon", [
    [[12, 8], [32, 18]],
    [[12, 8], [22, 13], [32, 18]],
    [[12, 8], [12, 18], [float("nan"), 18]],
], ids=["two-points", "zero-area", "non-finite"])
def test_invalid_nonempty_contour_is_not_silently_replaced_by_bbox(polygon):
    with pytest.raises(ValueError):
        map_uav_run_to_markup_refs(_run(polygon))


def test_preview_bounds_accepts_shared_geometry_v1_bbox():
    payload = GeometryV1.rect(GeometryBounds.from_xywh(2, 3, 5, 7),
                              coordinate_space="frame_px").to_payload()
    assert _geometry_bounds(payload) == {"x": 2, "y": 3, "width": 5, "height": 7}


@pytest.mark.parametrize("bounds, expected", [
    ({"x": 2, "y": 3, "width": 5, "height": 7}, {"x": 2, "y": 3, "width": 5, "height": 7}),
    ({"width": 5, "height": 7, "w": 50, "h": 70}, {"x": 0, "y": 0, "width": 5, "height": 7}),
    ({"width": 0, "height": 7, "w": 50, "h": 70}, {}),
], ids=["legacy", "explicit-precedence", "invalid-explicit"])
def test_existing_bounds_contract_is_preserved(bounds, expected):
    assert normalized_bounds(bounds) == expected


def test_detection_mapper_keeps_existing_bbox_contract():
    run = UavCvRun(run_id="object-run", plan_id="plan", status="completed", outputs={
        "detect": {"data": {"uav": {"detections": [{
            "detection_id": "det-one", "frame_id": "frame-one", "class_label": "object",
            "bbox": {"x": 12, "y": 8, "width": 21, "height": 11},
        }]}}},
    })
    ref = map_uav_run_to_markup_refs(run).refs[0]
    assert ref.type_id == "OBJECT_CANDIDATE"
    assert ref.geometry == {"type": "bbox", "space": "frame_px", "bbox": {
        "x": 12, "y": 8, "width": 21, "height": 11,
    }}


def test_empty_segments_do_not_create_an_aoi():
    run = UavCvRun(run_id="empty", plan_id="plan", status="completed",
                   outputs={"segment": {"data": {"uav": {"segments": []}}}})
    assert not map_uav_run_to_markup_refs(run).refs
