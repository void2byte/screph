import cv2
import numpy as np
import pytest

from vision.cv_algorithms.frame_operations import canny


@pytest.mark.parametrize(
    "params, thresholds, blur",
    [({}, (50, 150), 3), ({"threshold1": 0, "threshold2": 0, "blur": 0}, (0, 0), 0)],
)
def test_canny_honors_zero_controls_and_omitted_defaults(params, thresholds, blur):
    image = np.random.default_rng(42).integers(0, 64, (64, 64), dtype=np.uint8)
    source = cv2.GaussianBlur(image, (blur, blur), 0) if blur else image
    expected = cv2.Canny(source, *thresholds, apertureSize=3, L2gradient=False)
    assert np.array_equal(canny(image, params)["mask"], expected)
