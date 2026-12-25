"""Deterministic behavioral checks for pure lighting preparation."""

import json

import cv2
import numpy as np
import pytest

from vision.cv_algorithms.lighting import (
    LIGHTING_DEFAULTS,
    analyze_lighting,
    apply_lighting,
    recommend_lighting,
)


@pytest.mark.parametrize("color", [False, True])
def test_defaults_are_exact_independent_copy(color):
    ramp = np.arange(256, dtype=np.uint8).reshape(16, 16)
    image = np.stack((ramp, ramp[::-1], ramp.T), axis=2) if color else ramp
    image = image[:, ::-1]  # A non-contiguous input is supported without mutation.
    before = image.copy()
    image.setflags(write=False)
    result, metrics = apply_lighting(image, **LIGHTING_DEFAULTS)
    np.testing.assert_array_equal(result, before)
    assert result.shape == image.shape
    assert not np.shares_memory(result, image)
    assert metrics["changes_geometry"] is False
    assert metrics["params"] == LIGHTING_DEFAULTS
    json.dumps(metrics, allow_nan=False)


def test_signed_brightness_clamps_negative_values_instead_of_reflecting():
    image = np.array([[0, 10, 64, 128, 255]], dtype=np.uint8)
    dark, _ = apply_lighting(image, brightness=-25)
    light, _ = apply_lighting(image, brightness=25)
    np.testing.assert_array_equal(dark, [[0, 0, 0, 64, 191]])
    np.testing.assert_array_equal(light, [[64, 74, 128, 192, 255]])
    np.testing.assert_array_equal(apply_lighting(image, brightness=-100)[0], np.zeros_like(image))
    np.testing.assert_array_equal(apply_lighting(image, brightness=100)[0], np.full_like(image, 255))


def test_contrast_pivots_at_mid_gray_and_gamma_uses_power_exponent():
    image = np.array([[0, 64, 128, 192, 255]], dtype=np.uint8)
    contrast, _ = apply_lighting(image, contrast=2.0)
    np.testing.assert_array_equal(contrast, [[0, 0, 128, 255, 255]])
    brighter, _ = apply_lighting(image, gamma=0.5)
    darker, _ = apply_lighting(image, gamma=2.0)
    assert brighter[0, 1] == 128
    assert darker[0, 1] == 16
    assert brighter[0, 0] == darker[0, 0] == 0
    assert brighter[0, -1] == darker[0, -1] == 255


def test_tone_order_has_one_output_rounding():
    image = np.array([[10, 30, 73, 120, 170, 210]], dtype=np.uint8)
    result, _ = apply_lighting(image, black_point=10, white_point=210,
                               brightness=10, contrast=1.25, gamma=0.8)
    levels = np.clip((image.astype(np.float64) - 10) / 200, 0, 1)
    contrast = np.clip((levels + 0.1 - 0.5) * 1.25 + 0.5, 0, 1)
    expected = np.rint(contrast ** 0.8 * 255).astype(np.uint8)
    np.testing.assert_array_equal(result, expected)


def test_bgr_channel_convention_for_saturation_and_analysis():
    image = np.array([[[255, 0, 0], [0, 255, 0], [0, 0, 255]]], dtype=np.uint8)
    gray, _ = apply_lighting(image, saturation=0.0)
    np.testing.assert_array_equal(gray[0, :, 0], [29, 150, 76])
    assert np.all(gray[:, :, 0] == gray[:, :, 1])
    assert np.all(gray[:, :, 1] == gray[:, :, 2])
    stats = analyze_lighting(image)
    assert [stats["histogram"][index] for index in [29, 150, 76]] == [1, 1, 1]
    assert stats["channel_stats"]["blue"]["clipped_white_fraction"] == pytest.approx(1 / 3)
    assert stats["clipped_white_fraction"] == 0.0
    assert "white_clipping" in stats["issue_codes"]


def test_clahe_strength_is_luminance_blend_for_grayscale():
    image = np.tile(np.arange(50, 114, dtype=np.uint8), (64, 1))
    result, _ = apply_lighting(image, clahe_strength=0.25, tile_grid=4, clip_limit=2.0)
    equalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(image)
    expected = np.rint(image.astype(np.float32) * 0.75 + equalized.astype(np.float32) * 0.25).astype(np.uint8)
    np.testing.assert_array_equal(result, expected)


@pytest.mark.parametrize("color", [False, True])
def test_filters_preserve_geometry_dtype_input_and_boundaries(color):
    image = np.zeros((9, 9), dtype=np.uint8)
    image[:, 4:] = 255
    image[2, 2] = 255
    if color:
        image = np.stack((image, image, image), axis=2)
    before = image.copy()
    result, _ = apply_lighting(image, denoise=1, sharpen=2.0,
                               clahe_strength=0.4, saturation=2.0)
    np.testing.assert_array_equal(image, before)
    assert result.shape == image.shape
    assert result.dtype == np.uint8
    assert result[4, 0].max() < 64
    assert result[4, -1].min() > 192


def test_median_strength_removes_impulse_before_tone_pass():
    image = np.full((7, 7), 80, dtype=np.uint8)
    image[3, 3] = 255
    result, _ = apply_lighting(image, denoise=2, gamma=2.0)
    assert np.all(result == 25)


def test_analysis_reports_clipping_flat_information_and_is_json_safe():
    image = np.tile(np.array([0, 0, 255, 255], dtype=np.uint8), (4, 1))
    stats = analyze_lighting(image)
    assert stats["evaluated_pixels"] == 16
    assert stats["roi"] == [0, 0, 4, 4]
    assert stats["histogram"][0] == stats["histogram"][255] == 8
    assert stats["mean"] == stats["median"] == 127.5
    assert stats["std"] == 127.5
    assert stats["tonal_span"] == 255
    assert stats["clipped_black_fraction"] == stats["clipped_white_fraction"] == 0.5
    assert "not measured illumination" in stats["tile_median_spread_interpretation"]
    json.dumps(stats, allow_nan=False)
    flat = analyze_lighting(np.full((8, 8), 100, dtype=np.uint8))
    assert flat["std"] == flat["tonal_span"] == flat["tile_median_spread"] == 0
    assert "low_tonal_information" in flat["issue_codes"]


def test_roi_analyzes_only_requested_pixels_and_recommendations_use_same_roi():
    image = np.zeros((8, 8), dtype=np.uint8)
    image[2:6, 1:5] = np.arange(50, 130, 5, dtype=np.uint8).reshape(4, 4)
    stats = analyze_lighting(image, roi=(1, 2, 4, 4))
    assert stats["roi"] == [1, 2, 4, 4]
    assert stats["evaluated_pixels"] == sum(stats["histogram"]) == 16
    assert stats["channel_stats"]["gray"]["min"] == 50
    assert stats["clipped_black_fraction"] == 0
    patch = recommend_lighting(image, roi=(1, 2, 4, 4))["params"]
    assert patch == {"black_point": 32, "white_point": 223}


@pytest.mark.parametrize("roi", [(-1, 0, 1, 1), (0, 0, 0, 1), (0, 0, 4, 5), (3, 0, 2, 1), (0, 0, 1)])
def test_invalid_roi_bounds_are_rejected(roi):
    with pytest.raises(ValueError):
        analyze_lighting(np.zeros((4, 4), dtype=np.uint8), roi=roi)


@pytest.mark.parametrize("roi", [(0.0, 0, 1, 1), (False, 0, 1, 1)])
def test_roi_does_not_coerce_noninteger_values(roi):
    with pytest.raises(TypeError):
        recommend_lighting(np.zeros((4, 4), dtype=np.uint8), roi=roi)


@pytest.mark.parametrize("value", [0, 1, 127, 254, 255])
@pytest.mark.parametrize("strategy", ["levels", "midtones"])
def test_flat_inputs_receive_no_destructive_recommendation(value, strategy):
    recommendation = recommend_lighting(np.full((8, 8), value, dtype=np.uint8), strategy=strategy)
    assert recommendation["params"] == {}
    assert "low_tonal_information" in recommendation["issue_codes"]
    assert recommendation["reason"]


def test_recommendations_are_bounded_explicit_and_identity_aware():
    full = np.tile(np.arange(256, dtype=np.uint8), (4, 1))
    assert recommend_lighting(full)["params"] == {}
    assert recommend_lighting(full, strategy="midtones")["params"] == {}
    dark = np.tile(np.arange(10, 90, dtype=np.uint8), (4, 1))
    gamma = recommend_lighting(dark, strategy="midtones")["params"]["gamma"]
    assert 0.65 <= gamma < 1
    light = 255 - dark
    assert 1 < recommend_lighting(light, strategy="midtones")["params"]["gamma"] <= 1.5
    endpoint = np.zeros((10, 10), dtype=np.uint8)
    endpoint[:, 9] = 255
    recommendation = recommend_lighting(endpoint, strategy="midtones")
    assert recommendation["params"] == {}
    assert "median_at_endpoint" in recommendation["issue_codes"]
    json.dumps(recommend_lighting(dark), allow_nan=False)


@pytest.mark.parametrize("params", [
    {"brightness": -101}, {"brightness": 101}, {"contrast": 0}, {"contrast": 3.01},
    {"gamma": float("nan")}, {"gamma": float("inf")}, {"gamma": 0.19},
    {"black_point": 255}, {"white_point": 0}, {"black_point": 20, "white_point": 20},
    {"clahe_strength": 1.01}, {"clip_limit": 0.49}, {"tile_grid": 17},
    {"denoise": 3}, {"sharpen": -0.01}, {"saturation": 2.01}, {"brightness": 10 ** 1000},
])
def test_invalid_numeric_params_are_rejected(params):
    with pytest.raises(ValueError):
        apply_lighting(np.zeros((2, 2), dtype=np.uint8), **params)


@pytest.mark.parametrize("params", [{"brightness": 1.0}, {"tile_grid": "8"},
                                       {"denoise": True}, {"gamma": "1.0"}, {"contrast": None}])
def test_params_are_not_silently_coerced(params):
    with pytest.raises(TypeError):
        apply_lighting(np.zeros((2, 2), dtype=np.uint8), **params)


@pytest.mark.parametrize("function", [apply_lighting, analyze_lighting, recommend_lighting])
@pytest.mark.parametrize("image", [np.zeros((2, 2), dtype=np.float32), np.zeros((2, 2), dtype=np.uint16)])
def test_unsupported_dtypes_are_rejected(function, image):
    with pytest.raises(TypeError):
        function(image)


@pytest.mark.parametrize("image", [np.zeros((0, 2), dtype=np.uint8),
                                     np.zeros((2, 2, 4), dtype=np.uint8),
                                     np.zeros((2, 2, 1), dtype=np.uint8),
                                     np.zeros((2,), dtype=np.uint8)])
def test_unsupported_shapes_are_rejected(image):
    with pytest.raises(ValueError):
        apply_lighting(image)


def test_unknown_parameter_and_strategy_are_rejected():
    image = np.zeros((2, 2), dtype=np.uint8)
    with pytest.raises(TypeError):
        apply_lighting(image, unknown=1)
    with pytest.raises(ValueError):
        recommend_lighting(image, strategy="auto")
