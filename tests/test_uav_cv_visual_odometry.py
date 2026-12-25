from __future__ import annotations

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FeatureTrackSet2D
from screen_selector.cv.temporal import TemporalExecutionContext
from screen_selector.cv.temporal.pose import CameraPoseSE3
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
    normalize_monocular_visual_odometry_params,
)


def _params() -> dict[str, object]:
    return {
        "calibration_width": 64,
        "calibration_height": 48,
        "fx": 50.0,
        "fy": 50.0,
        "cx": 31.5,
        "cy": 23.5,
        "min_tracks": 8,
        "min_inliers": 5,
        "min_inlier_ratio": 0.5,
    }


def _packet(sequence: int) -> DecodedFramePacket:
    return DecodedFramePacket(
        sequence,
        SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=sequence,
        ),
        None,
        np.zeros((48, 64, 3), dtype=np.uint8),
        "BGR",
    )


def _tracks(
    count: int = 8,
    *,
    shift_x: float = 1.0,
) -> FeatureTrackSet2D:
    source = tuple(
        (
            8.0 + float(index % 4) * 10.0,
            8.0 + float(index // 4) * 15.0,
        )
        for index in range(count)
    )
    target = tuple((x + shift_x, y) for x, y in source)
    return FeatureTrackSet2D(
        source_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=0,
        ).to_dict(),
        target_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=1,
        ).to_dict(),
        source_space="frame_px",
        target_space="frame_px",
        source_size=(64, 48),
        target_size=(64, 48),
        track_ids=tuple(range(count)),
        source_points=source,
        target_points=target,
        status=tuple("valid" for _ in range(count)),
        lk_error=tuple(0.1 for _ in range(count)),
        fb_error=tuple(0.1 for _ in range(count)),
        coverage=0.5,
    )


def test_visual_odometry_requires_explicit_calibration():
    with pytest.raises(ValueError, match="explicit calibration"):
        normalize_monocular_visual_odometry_params({})

    normalized = normalize_monocular_visual_odometry_params(_params())

    assert normalized["calibration_width"] == 64
    assert normalized["fx"] == 50.0
    with pytest.raises(ValueError, match="principal point"):
        normalize_monocular_visual_odometry_params(
            {**_params(), "cx": 64.0}
        )


def test_visual_odometry_warmup_publishes_calibrated_origin_pose():
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext("vo-run", _params()))

    observation = processor.process(_packet(0))
    pose = CameraPoseSE3.from_data(observation.payload["camera_pose"])

    assert observation.empty is False
    assert observation.payload["state"] == "warmup"
    assert pose.valid is True
    assert pose.source_frame_ref == pose.target_frame_ref
    assert np.allclose(pose.normalized_matrix(), np.eye(4))
    assert pose.scale_status == "unit_step_unscaled"
    assert pose.translation_unit == "unit_step"
    assert pose.calibration_ref.startswith(
        "inline_calibration_sha256:"
    )
    assert observation.payload["camera_pose_sample"] == {
        "schema_version": "screph.camera_pose_plan_sample.v1",
        "trajectory_kind": "camera_pose_plan_view",
        "coordinate_space": "vo_origin_frame",
        "units": "unit_step",
        "x": 0.0,
        "y": 0.0,
        "valid": True,
        "calibration_ref": pose.calibration_ref,
        "scale_status": "unit_step_unscaled",
    }
    processor.close("completed")


def test_visual_odometry_composes_unit_step_pose_without_metric_claim(
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "sparse_tracks_lk",
        lambda *_args, **_kwargs: _tracks(),
    )
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "cv2.findEssentialMat",
        lambda *_args, **_kwargs: (
            np.eye(3, dtype=np.float64),
            np.ones((8, 1), dtype=np.uint8),
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "cv2.recoverPose",
        lambda *_args, **_kwargs: (
            8,
            np.eye(3, dtype=np.float64),
            np.asarray(((1.0,), (0.0,), (0.0,))),
            np.ones((8, 1), dtype=np.uint8),
        ),
    )
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext("vo-run", _params()))
    processor.process(_packet(0))

    observation = processor.process(_packet(1))
    pose = CameraPoseSE3.from_data(observation.payload["camera_pose"])

    assert observation.empty is False
    assert observation.payload["state"] == "valid"
    assert pose.source_frame_ref["source_frame_ordinal"] == 1
    assert pose.target_frame_ref["source_frame_ordinal"] == 0
    assert pose.normalized_matrix()[:3, 3].tolist() == [
        -1.0,
        0.0,
        0.0,
    ]
    assert observation.payload["camera_pose_sample"]["x"] == -1.0
    assert observation.payload["camera_pose_sample"]["y"] == 0.0
    assert observation.payload["camera_pose_sample"]["units"] == (
        "unit_step"
    )
    assert observation.payload["camera_pose_sample"]["scale_status"] == (
        "unit_step_unscaled"
    )
    processor.close("completed")


def test_visual_odometry_gap_resets_segment_and_emits_invalid_pose(
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "sparse_tracks_lk",
        lambda *_args, **_kwargs: _tracks(0),
    )
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext("vo-run", _params()))
    processor.process(_packet(0))

    observation = processor.process(_packet(1))
    pose = CameraPoseSE3.from_data(observation.payload["camera_pose"])

    assert observation.empty is True
    assert observation.payload["state"] == "invalid"
    assert observation.payload["issue"]["code"] == "insufficient_tracks"
    assert observation.payload["camera_pose_sample"]["valid"] is False
    assert pose.valid is False
    assert pose.source_frame_ref["source_frame_ordinal"] == 1
    assert pose.target_frame_ref["source_frame_ordinal"] == 1
    processor.close("completed")


def test_visual_odometry_rejects_insufficient_translation_parallax(
    monkeypatch,
):
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "sparse_tracks_lk",
        lambda *_args, **_kwargs: _tracks(shift_x=0.0),
    )
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "cv2.findEssentialMat",
        lambda *_args, **_kwargs: (
            np.eye(3, dtype=np.float64),
            np.ones((8, 1), dtype=np.uint8),
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.temporal.processors.visual_odometry."
        "cv2.recoverPose",
        lambda *_args, **_kwargs: (
            8,
            np.eye(3, dtype=np.float64),
            np.asarray(((1.0,), (0.0,), (0.0,))),
            np.ones((8, 1), dtype=np.uint8),
        ),
    )
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext("vo-run", _params()))
    processor.process(_packet(0))

    observation = processor.process(_packet(1))

    assert observation.empty is True
    assert observation.payload["issue"]["code"] == (
        "insufficient_translation_parallax"
    )
    assert observation.payload["camera_pose_sample"]["valid"] is False
    processor.close("completed")


def test_visual_odometry_rejects_frame_calibration_mismatch():
    processor = CalibratedMonocularVisualOdometryProcessor()
    processor.open(TemporalExecutionContext("vo-run", _params()))
    packet = DecodedFramePacket(
        0,
        SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=0,
        ),
        None,
        np.zeros((24, 32, 3), dtype=np.uint8),
        "BGR",
    )

    with pytest.raises(RuntimeError, match="calibration dimensions"):
        processor.process(packet)

    processor.close("failed")


def test_camera_pose_contract_rejects_non_rigid_or_metric_fallback():
    base = CameraPoseSE3(
        matrix=tuple(
            tuple(float(value) for value in row)
            for row in np.eye(4)
        ),
        source_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=1,
        ).to_dict(),
        target_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=0,
        ).to_dict(),
        calibration_ref="inline_calibration_sha256:test",
        valid=True,
    ).to_data()

    with pytest.raises(ValueError, match="scale_status"):
        CameraPoseSE3.from_data({**base, "scale_status": "metric"})
    invalid_matrix = [list(row) for row in base["matrix"]]
    invalid_matrix[0][0] = 2.0
    with pytest.raises(ValueError, match="orthonormal"):
        CameraPoseSE3.from_data({**base, "matrix": invalid_matrix})
    with pytest.raises(TypeError, match="must be integers"):
        CameraPoseSE3.from_data({**base, "sample_count": 1.5})
