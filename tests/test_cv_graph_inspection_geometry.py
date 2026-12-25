from copy import deepcopy

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.pipeline.method_graph_ui.inspection_geometry import (
    draw_inspection_geometry, resolve_inspection_geometry,
)


def _metadata():
    image = QImage(100, 50, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    source = {"source_ref": "frozen-frame", "revision": "sha256:original"}
    spatial = {"spatial_generation": 2, "image_shape": [100, 200, 3]}
    preview = {"qimg": image, "coordinate_space": "input_image_px", "image_size": [200, 100],
               "source_identity": source, "spatial": spatial}
    geometry = {"bbox": [20, 10, 80, 40], "bbox_format": "xyxy", "coordinate_space": "input_image_px",
                "source_identity": dict(source), "spatial": dict(spatial)}
    return preview, geometry


def test_downsampled_preview_scales_declared_bbox_without_mutating_frozen_pixels():
    preview, geometry = _metadata()
    resolved = resolve_inspection_geometry(preview, geometry)
    assert not resolved.reason
    assert resolved.bbox == (10, 5, 40, 20)
    projected = draw_inspection_geometry(resolved, QColor("yellow"))
    assert projected.pixelColor(10, 5) == QColor("yellow")
    assert preview["qimg"].pixelColor(10, 5) == QColor("black")
    assert geometry["bbox"] == [20, 10, 80, 40]


@pytest.mark.parametrize("change, reason", [
    ({"coordinate_space": "source_image_px"}, "coordinate_space_mismatch"),
    ({"coordinate_space": ""}, "undeclared_coordinate_space"),
    ({"source_identity": {"source_ref": "other"}}, "source_mismatch"),
    ({"source_identity": {}}, "missing_source"),
    ({"spatial": {}}, "missing_spatial"),
    ({"spatial": {"spatial_generation": 3}}, "spatial_mismatch"),
    ({"bbox_format": ""}, "unsupported_bbox_format"),
    ({"bbox": [20, 10, float("nan"), 40]}, "invalid_bbox"),
    ({"bbox": [20, 10, 201, 40]}, "outside_preview"),
    ({"bbox": [20, 10, 20, 40]}, "invalid_bbox"),
    ({"bbox": "[20,10,80,40]"}, "invalid_bbox"),
])
def test_geometry_fail_closed_on_unknown_or_mismatched_metadata(change, reason):
    preview, geometry = _metadata()
    geometry.update(deepcopy(change))
    resolved = resolve_inspection_geometry(preview, geometry)
    assert resolved.reason == reason
    assert resolved.image is None
    assert draw_inspection_geometry(resolved, QColor("yellow")) is None


def test_xywh_is_interpreted_only_when_declared():
    preview, geometry = _metadata()
    geometry.update(bbox=[20, 10, 60, 30], bbox_format="xywh")
    assert resolve_inspection_geometry(preview, geometry).bbox == (10, 5, 40, 20)


def test_matching_world_units_do_not_become_pixel_coordinates():
    preview, geometry = _metadata()
    preview["coordinate_space"] = geometry["coordinate_space"] = "world_mm"
    assert resolve_inspection_geometry(preview, geometry).reason == "unsupported_coordinate_space"
