"""Contour display geometry is a bounded projection, never a processing image."""
from copy import deepcopy
from math import pi
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.utils.contour_preview import (
    CONTOUR_MEASUREMENTS_FORMAT, build_contour_measurements, build_contours_preview_qimage,
)


def rectangle():
    return np.array([[[.25, .25]], [[2.75, .25]], [[2.75, 1.75]], [[.25, 1.75]]], np.float32)


def test_measurements_use_fractional_stage_pixels_without_mutation():
    contour = rectangle()
    original = contour.copy()
    table = build_contour_measurements([contour])
    assert table["format"] == CONTOUR_MEASUREMENTS_FORMAT
    assert table["coordinate_space"] == "stage_px"
    assert table["total_count"] == table["shown_count"] == 1
    assert table["invalid_count"] == 0 and not table["truncated"]
    assert table["rows"] == [{"id": 1, "area_px2": 3.75, "perimeter_px": 8.0,
                              "circularity": pytest.approx(4 * pi * 3.75 / 64)}]
    np.testing.assert_array_equal(contour, original)


def test_invalid_entries_keep_original_ids_and_explicit_count(monkeypatch):
    contours = [rectangle() * 15, np.array([[[float("nan"), 1]]]), rectangle() * 20]
    table = build_contour_measurements(contours)
    assert table["total_count"] == 3 and table["invalid_count"] == 1
    assert [row["id"] for row in table["rows"]] == [1, 3]
    labels = []
    original = cv2.putText
    def record(image, text, *args):
        labels.append(text)
        return original(image, text, *args)
    monkeypatch.setattr(cv2, "putText", record)
    source = np.full((100, 120, 3), 240, np.uint8)
    before = source.copy()
    rendered = build_contours_preview_qimage(contours, reference_image=source)
    assert rendered is not None
    assert labels == ["1", "1", "3", "3"]
    np.testing.assert_array_equal(source, before)


@pytest.mark.parametrize("invalid", [[], [1, 2, 3], [["x", "y"]], [[True, False]],
                                    [[float("inf"), 0]], [[1e100, 0]], 7, None])
def test_invalid_contours_are_explicit_not_fabricated(invalid):
    table = build_contour_measurements([invalid])
    assert table["total_count"] == table["invalid_count"] == 1
    assert table["rows"] == [] and table["shown_count"] == 0


def test_empty_and_degenerate_results_remain_distinct():
    empty = build_contour_measurements([])
    assert empty["total_count"] == empty["shown_count"] == empty["invalid_count"] == 0
    image = build_contours_preview_qimage([], reference_image=np.full((40, 60, 3), 240, np.uint8))
    assert image is not None and (image.width(), image.height()) == (60, 40)
    assert image.pixelColor(0, 0).red() < 150  # intentional empty-overlay canvas
    degenerate = build_contour_measurements([np.array([[[2., 2.]]])])
    assert degenerate["rows"] == [{"id": 1, "area_px2": 0., "perimeter_px": 0., "circularity": None}]


def test_measurement_rows_are_bounded_with_total_and_invalid_counts():
    table = build_contour_measurements([rectangle()] * 205 + [None])
    assert table["total_count"] == 206 and table["shown_count"] == 200
    assert table["invalid_count"] == 1 and table["truncated"]
    assert table["rows"][-1]["id"] == 200


def test_real_linear_contours_publish_same_geometry_and_measurements_to_gallery():
    from screen_selector.cv.methods.contours.method import ContoursCVMethod
    from screen_selector.cv.pipeline.facade import run_pipeline_frame
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    from screen_selector.cv.pipeline.stage_gallery import collect_stage_gallery_snapshot
    from vision.cv_algorithms.frame_operations import detect_contours
    source = np.zeros((480, 960, 3), np.uint8)
    cv2.rectangle(source, (120, 100), (420, 300), (255, 255, 255), -1)
    params = {"threshold1": 20, "threshold2": 60, "blur": 0, "contour_area_min": 10}
    expected = detect_contours(source, params)
    unchanged = source.copy()
    result = ContoursCVMethod().run_as_step(source, params, {})
    assert result.image is None and result.mask is None
    assert result.metrics == expected["metrics"]
    for actual, original in zip(result.contours, expected["contours"], strict=True):
        np.testing.assert_array_equal(actual, original)
    panel = SimpleNamespace()
    frame = run_pipeline_frame(panel, source, PipelineSpec(steps=[StepSpec("outline", "contours_detect", params=params)]))
    np.testing.assert_array_equal(source, unchanged)
    assert frame.metrics["contours_detect.contours_count"] == expected["metrics"]["contours_count"]
    assert frame.mask is None
    for actual, original in zip(frame.contours, expected["contours"], strict=True):
        np.testing.assert_array_equal(actual, original)
    entry = panel._pipeline_step_previews[0]
    material = entry["output_payloads"][0]
    assert material["available"] and material["kind"] == "contours"
    assert material["table"]["rows"][0]["area_px2"] == cv2.contourArea(expected["contours"][0])
    assert entry["qimg"] == material["preview_qimg"]
    assert entry["qimg"].width() == 512
    assert material["table"]["rows"][0]["area_px2"] > 50000  # original stage units, not thumbnail
    gallery = collect_stage_gallery_snapshot(panel, expected_source="linear")
    assert len(gallery.items) == 1 and gallery.items[0].image == material["preview_qimg"]
    assert gallery.items[0].result.materials[0].table == material["table"]


def test_graph_retains_points_and_same_measurement_schema():
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import _describe_payload
    contour = rectangle()
    material = _describe_payload("contours", [contour], reference_image=np.zeros((10, 10, 3), np.uint8))
    table = deepcopy(material["table"])
    assert table["columns"].pop() == "points"
    assert table["rows"][0].pop("points")
    assert table == build_contour_measurements([contour])
    assert material["preview_qimg"] is not None
    single = _describe_payload("contours", contour)
    assert single["debug"]["count"] == single["table"]["total_count"] == 1


def test_numbered_preview_never_becomes_the_next_steps_image():
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    source = np.zeros((100, 140, 3), np.uint8)
    cv2.rectangle(source, (20, 25), (110, 80), (220, 220, 220), -1)
    frame, trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(source), PipelineSpec(steps=[
        StepSpec("contours", "contours_detect", params={"threshold1": 20, "threshold2": 60, "blur": 0}),
        StepSpec("median", "preprocess_median_blur", params={"kernel": 3}),
    ]))
    assert trace[0]["output_payloads"][0]["table"]["total_count"] == 1
    np.testing.assert_array_equal(frame.image, cv2.medianBlur(source, 3))
