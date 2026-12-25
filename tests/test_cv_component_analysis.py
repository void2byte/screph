from __future__ import annotations

import json
import math

import cv2
import numpy as np
import pytest

from vision.cv_algorithms.components import analyze_binary_components


def _angle_error_mod_180(actual: float, expected: float) -> float:
    delta = abs(float(actual) - float(expected)) % 180.0
    return min(delta, 180.0 - delta)


def test_rectangle_geometry_intensity_and_json_contract_are_exact():
    mask = np.zeros((40, 60), np.uint8)
    mask[10:20, 15:25] = 255
    image = np.full((40, 60, 3), 12, np.uint8)
    image[10:20, 15:25] = (80, 80, 80)

    result = analyze_binary_components(
        mask, source_image=image, area_min=50, area_max=200
    )

    assert result.label_count == result.accepted_count == 1
    record = dict(result.evidence[0])
    assert record["evidence_id"] == "cc_label_1"
    assert record["accepted"] is True
    assert record["bbox"] == {"x": 15, "y": 10, "width": 10, "height": 10}
    assert record["area_px2"] == 100
    assert record["centroid"] == {"x": 19.5, "y": 14.5}
    assert record["mean_intensity"] == pytest.approx(80.0)
    assert record["std_intensity"] == pytest.approx(0.0)
    assert record["extent"] == pytest.approx(1.0)
    assert record["solidity"] == pytest.approx(1.0)
    assert record["touches_border"] is False
    assert "labels" not in record
    json.dumps(result.evidence, allow_nan=False)
    np.testing.assert_array_equal(result.filtered_mask, mask)


def test_rotated_ellipse_orientation_and_eccentricity_are_finite():
    mask = np.zeros((140, 140), np.uint8)
    cv2.ellipse(mask, (70, 70), (34, 12), 32.0, 0, 360, 255, -1)

    record = analyze_binary_components(mask).evidence[0]

    assert _angle_error_mod_180(record["orientation_deg"], 32.0) <= 1.0
    assert record["major_axis_px"] > record["minor_axis_px"] > 0.0
    assert 0.0 < record["eccentricity"] < 1.0
    assert math.isfinite(record["solidity"])


def test_concavity_border_and_area_reject_reasons_do_not_filter_by_shape():
    mask = np.zeros((80, 110), np.uint8)
    mask[0:4, 0:4] = 255  # below minimum and touches border
    mask[10:35, 15:40] = 255
    mask[20:35, 25:40] = 0  # concave L, accepted
    mask[45:75, 55:100] = 255  # above maximum

    result = analyze_binary_components(mask, area_min=30, area_max=500)
    records = [dict(item) for item in result.evidence]

    assert result.label_count == 3
    assert result.accepted_count == 1
    assert [item["evidence_id"] for item in records] == [
        "cc_label_1", "cc_label_2", "cc_label_3"
    ]
    assert records[0]["reject_reasons"] == [
        {"code": "area_below_min", "actual": 16, "limit": 30}
    ]
    assert records[0]["touches_border"] is True
    assert records[1]["accepted"] is True
    assert records[1]["solidity"] < 1.0
    assert records[2]["reject_reasons"] == [
        {"code": "area_above_max", "actual": 1350, "limit": 500}
    ]
    assert np.count_nonzero(result.filtered_mask) == records[1]["area_px2"]
    assert not np.any(result.filtered_mask[0:4, 0:4])
    assert not np.any(result.filtered_mask[45:75, 55:100])


def test_one_pixel_and_line_have_typed_degenerate_descriptors():
    mask = np.zeros((30, 50), np.uint8)
    mask[4, 4] = 255
    mask[18, 10:24] = 255

    records = analyze_binary_components(mask).evidence

    assert len(records) == 2
    for record in records:
        assert record["orientation_deg"] is None
        assert record["major_axis_px"] is None
        assert record["minor_axis_px"] is None
        assert record["eccentricity"] is None
        codes = {item["code"] for item in record["descriptor_issues"]}
        assert "component_covariance_degenerate" in codes
        assert "component_convex_hull_degenerate" in codes
    json.dumps(records, allow_nan=False)


def test_empty_mask_is_valid_and_intensity_absence_is_explicit():
    empty = analyze_binary_components(np.zeros((20, 30), np.uint8))
    assert empty.label_count == empty.accepted_count == 0
    assert empty.evidence == ()
    assert not np.any(empty.filtered_mask)

    mask = np.zeros((20, 30), np.uint8)
    mask[5:10, 7:12] = 255
    record = analyze_binary_components(mask).evidence[0]
    assert record["mean_intensity"] is None
    assert record["std_intensity"] is None
    assert any(
        item["code"] == "component_intensity_unavailable"
        for item in record["descriptor_issues"]
    )


@pytest.mark.parametrize(
    "mask, kwargs, match",
    (
        (np.zeros((0, 4), np.uint8), {}, "non-empty"),
        (np.zeros((4, 4, 1), np.uint8), {}, "single-channel"),
        (np.full((4, 4), 128, np.uint8), {}, "binary"),
        (np.zeros((4, 4), np.float32), {}, "uint8"),
        (np.zeros((4, 4), np.uint8), {"connectivity": 6}, "4 or 8"),
        (np.zeros((4, 4), np.uint8), {"area_min": 0}, "area limits"),
        (
            np.zeros((4, 4), np.uint8),
            {"area_min": 4, "area_max": 3},
            "area limits",
        ),
    ),
)
def test_invalid_mask_and_parameters_fail_before_labeling(mask, kwargs, match):
    with pytest.raises((TypeError, ValueError), match=match):
        analyze_binary_components(mask, **kwargs)


def test_intensity_geometry_mismatch_is_rejected():
    with pytest.raises(ValueError, match="geometry"):
        analyze_binary_components(
            np.zeros((10, 12), np.uint8),
            source_image=np.zeros((9, 12, 3), np.uint8),
        )


def test_non_finite_intensity_aggregate_becomes_typed_null_descriptor():
    mask = np.full((4, 4), 255, np.uint8)
    source = np.full((4, 4), np.finfo(np.float64).max, np.float64)
    source[:, 1::2] *= -1.0

    record = analyze_binary_components(mask, source_image=source).evidence[0]

    assert record["mean_intensity"] is None
    assert record["std_intensity"] is None
    assert any(
        item["code"] == "component_intensity_non_finite"
        for item in record["descriptor_issues"]
    )
