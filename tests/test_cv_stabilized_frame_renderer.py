from __future__ import annotations

import numpy as np
import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.temporal.contracts import TemporalObservation
from screen_selector.cv.temporal.stabilized_frame import StabilizedFrameRenderer


def _ref(index=0):
    return SourceFrameRef("asset", "revision", source_frame_ordinal=index)


def _transform(ref, matrix=None):
    return FrameTransform2D(
        matrix=np.eye(3) if matrix is None else matrix,
        model="similarity", direction="source_to_target",
        source_space="frame_px", target_space="stabilized_frame_px",
        source_frame_ref=ref.to_dict(),
        target_frame_ref={"kind": "stabilized_frame", "source_frame_ref": ref.to_dict()},
        source_size=(40, 30), target_size=(40, 30), valid=True,
        overlap_ratio=0.9,
    )


def _observation(ref, state="valid", transform=None, issue=None):
    return TemporalObservation(
        ref.source_frame_ordinal or 0,
        ref,
        "uav_stabilization_transform",
        {
            "state": state,
            "correction_transform": None if transform is None else transform.to_data(),
            "valid_rect": {"x": 2, "y": 3, "width": 34, "height": 24},
            "issue": issue,
        },
        empty=state == "invalid",
    )


def test_renderer_warps_forward_on_demand_and_keeps_temporal_view_read_only():
    ref = _ref()
    matrix = np.eye(3)
    matrix[0, 2] = 5
    image = np.zeros((30, 40), np.uint8)
    image[10:13, 8:11] = 255
    result = StabilizedFrameRenderer().render(
        image, _observation(ref, transform=_transform(ref, matrix)),
        expected_source_frame_ref=ref,
    )
    ys, xs = np.nonzero(result.image)
    assert round(float(xs.mean())) == 14
    assert round(float(ys.mean())) == 11
    assert result.stabilized is True
    assert result.sampleability == "not_sampleable"
    assert result.read_only is True


def test_invalid_observation_returns_original_with_explicit_badge_not_identity_success():
    ref = _ref()
    image = np.arange(1200, dtype=np.uint8).reshape(30, 40)
    result = StabilizedFrameRenderer().render(
        image,
        _observation(
            ref, state="invalid", issue={"code": "insufficient_tracks", "message": "blank"}
        ),
    )
    assert np.array_equal(result.image, image)
    assert result.stabilized is False
    assert result.issue_code == "insufficient_tracks"
    assert result.badge == "Not stabilized: insufficient_tracks"


def test_renderer_rejects_late_selection_and_transform_identity_mismatch():
    ref = _ref()
    other = _ref(1)
    observation = _observation(ref, transform=_transform(ref))
    with pytest.raises(ValueError, match="selection_stale"):
        StabilizedFrameRenderer().render(
            np.zeros((30, 40), np.uint8), observation,
            expected_source_frame_ref=other,
        )
    bad = _observation(ref, transform=_transform(other))
    with pytest.raises(ValueError, match="identity_mismatch"):
        StabilizedFrameRenderer().render(np.zeros((30, 40), np.uint8), bad)
