"""A selected zero offset C must reach the adaptive Industrial threshold."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.methods import get_method_by_step_type


@pytest.mark.parametrize(
    ("method_name", "adaptive"),
    [("adaptive_mean", cv2.ADAPTIVE_THRESH_MEAN_C),
     ("adaptive_gaussian", cv2.ADAPTIVE_THRESH_GAUSSIAN_C)],
)
@pytest.mark.parametrize(
    ("override", "effective"),
    [({}, 2), ({"c_value": None}, 2), ({"c_value": 0}, 0), ({"c_value": -4}, -4)],
    ids=["omitted", "none", "zero", "negative"],
)
def test_adaptive_threshold_honors_zero_offset(method_name, adaptive, override, effective):
    image = np.random.default_rng(7).integers(100, 110, (40, 40), dtype=np.uint8)
    method = get_method_by_step_type("threshold_mask", cv_mode="industrial")

    result = method.run_as_step(image, {"method": method_name, "block_size": 11, **override}, {})

    def mask(offset):
        return cv2.adaptiveThreshold(image, 255, adaptive, cv2.THRESH_BINARY, 11, offset)

    np.testing.assert_array_equal(result.mask, mask(effective))
    # The image must distinguish the offsets, otherwise the check proves nothing.
    assert not np.array_equal(mask(0), mask(2))
