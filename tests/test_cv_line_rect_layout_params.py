import cv2
import numpy as np

from screen_selector.cv.methods.gui_features.method import LineRectLayoutCVMethod


def run(**params):
    image = np.full((120, 240, 3), 255, np.uint8)
    cv2.line(image, (20, 40), (220, 61), (0, 0, 0), 2)
    method = LineRectLayoutCVMethod()
    return method.run_as_step(image, {**method.get_default_params(None), **params}, {})


def test_zero_axis_tolerance_is_not_replaced_by_the_default():
    # The drawn line is tilted by about 6 degrees: the default 12 accepts it.
    assert run().metrics["line_count"] > 0
    assert run(axis_tolerance_deg=0.0).metrics["line_count"] == 0


def test_zero_rect_area_is_not_replaced_by_the_default():
    assert run().metrics["min_rect_area"] == 36.0
    assert run(min_rect_area=0.0).metrics["min_rect_area"] == 0.0
