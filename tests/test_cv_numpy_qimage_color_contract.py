from __future__ import annotations

import numpy as np

from screen_selector.cv.panel.apply_handler import _numpy_image_to_qimage as panel_qimage
from screen_selector.cv.pipeline.engine import _numpy_image_to_qimage as pipeline_qimage
from screen_selector.cv.utils import qimage_to_numpy_bgr


def test_bgra_cv_images_keep_channel_order_in_qt_previews():
    """All CV-to-Qt preview paths must honour OpenCV's BGRA convention."""

    bgra = np.array([[[17, 83, 201, 255]]], dtype=np.uint8)

    for converter in (panel_qimage, pipeline_qimage):
        preview = converter(bgra)

        assert preview is not None
        assert preview.pixelColor(0, 0).getRgb() == (201, 83, 17, 255)
        assert qimage_to_numpy_bgr(preview).tolist() == [[[17, 83, 201]]]
