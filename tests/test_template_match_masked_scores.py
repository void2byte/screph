"""Masked template matching on image areas that hold no energy under the mask."""

from __future__ import annotations

import numpy as np
import pytest

from vision.cv_algorithms.gui_features import (
    UNDEFINED_TEMPLATE_SCORE, defined_template_scores, template_match,
)


def _scene():
    """A frame whose upper half is black, with one masked target in the textured lower half."""
    rng = np.random.default_rng(20261211)
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    frame[60:] = rng.integers(0, 256, (60, 160, 3), dtype=np.uint8)
    template = np.zeros((12, 16, 4), dtype=np.uint8)
    template[:, :, :3] = rng.integers(40, 256, (12, 16, 3), dtype=np.uint8)
    template[2:10, 3:13, 3] = 255  # the rest of the template is transparent
    frame[80:92, 30:46] = template[:, :, :3]
    return frame, template


def test_undefined_scores_become_non_matching_and_are_counted():
    scores = np.array([[0.5, np.nan], [np.inf, -np.inf]], dtype=np.float32)
    cleaned, undefined = defined_template_scores(scores)
    assert undefined == 3
    assert cleaned.dtype == np.float32
    assert cleaned[0, 0] == np.float32(0.5)
    assert (cleaned.ravel()[1:] == UNDEFINED_TEMPLATE_SCORE).all()
    untouched, none = defined_template_scores(scores[:1, :1])
    assert none == 0 and untouched is not None and untouched[0, 0] == np.float32(0.5)


@pytest.mark.parametrize("method", ["ccorr_normed", "sqdiff_normed"])
def test_a_black_area_under_the_mask_is_never_a_match(method):
    frame, template = _scene()
    detections, _mask, metrics = template_match(frame, template, method=method, threshold=0.95)
    # OpenCV returns NaN or +/-inf for the black half; +inf used to pass the threshold as 1.0.
    assert [item["bbox"] for item in detections] == [[30, 80, 46, 92]]
    assert np.isfinite(metrics["best_score"]) and 0.999 <= metrics["best_score"] <= 1.0001
    assert metrics["undefined_scores"] > 0


@pytest.mark.parametrize("method", ["ccorr_normed", "sqdiff_normed"])
def test_a_frame_without_the_target_reports_nothing(method):
    frame, template = _scene()
    frame[80:92, 30:46] = 0
    detections, _mask, metrics = template_match(frame, template, method=method, threshold=0.95)
    assert detections == []
    assert np.isfinite(metrics["best_score"])


def test_an_opaque_template_reports_no_undefined_scores():
    frame, template = _scene()
    detections, _mask, metrics = template_match(
        frame, np.ascontiguousarray(template[:, :, :3]), method="ccoeff_normed", threshold=0.95)
    assert "undefined_scores" not in metrics
    assert [item["bbox"] for item in detections] == [[30, 80, 46, 92]]

