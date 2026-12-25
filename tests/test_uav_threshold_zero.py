"""A zero brightness threshold is a real value, not a request for the default."""
import numpy as np
import pytest

from screen_selector.cv.methods.core.types import CVResultStatus
from screen_selector.cv.uav.steps.detection_tracking import (
    UavDetectObjectsStep,
    UavSegmentRegionsStep,
)


def _dim_patch():
    image = np.zeros((40, 60, 3), dtype=np.uint8)
    image[10:20, 15:35] = 50
    return image


@pytest.mark.parametrize("step, key", [
    (UavSegmentRegionsStep, "segments"),
    (UavDetectObjectsStep, "detections"),
])
@pytest.mark.parametrize("params, count", [
    ({"threshold": 0}, 1),
    ({"threshold": 60}, 0),
    ({"threshold": None}, 0),
    ({}, 0),
])
def test_zero_threshold_is_not_replaced_by_default(step, key, params, count):
    result = step().run_as_step(_dim_patch(), params, {})
    assert len(result.data[key]) == count
    assert result.status == (CVResultStatus.OK if count else CVResultStatus.OK_EMPTY)
