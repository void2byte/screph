from __future__ import annotations

import math

import cv2
import numpy as np

from screen_selector.cv.artifacts_2d import FeatureTrackSet2D
from vision.cv_algorithms.sparse_motion import (
    estimate_global_motion_2d,
    sparse_tracks_lk,
    warp_with_forward_transform,
)


def _textured_frame(size=(180, 140)):
    width, height = size
    image = np.zeros((height, width), np.uint8)
    rng = np.random.default_rng(947)
    for index in range(70):
        x = int(rng.integers(8, width - 8))
        y = int(rng.integers(8, height - 8))
        value = int(80 + index % 4 * 50)
        cv2.rectangle(image, (x - 2, y - 2), (x + 3, y + 3), value, -1)
    cv2.putText(image, "U7", (19, 83), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 255, 2)
    return image


def _similarity(tx=4.25, ty=-3.5, angle_deg=2.0, scale=1.01):
    angle = math.radians(angle_deg)
    c, s = math.cos(angle) * scale, math.sin(angle) * scale
    return np.asarray(((c, -s, tx), (s, c, ty), (0.0, 0.0, 1.0)), np.float64)


def test_sparse_lk_and_ransac_recover_forward_similarity_with_subpixel_error():
    before = _textured_frame()
    expected = _similarity()
    after = cv2.warpAffine(before, expected[:2], (before.shape[1], before.shape[0]))
    tracks = sparse_tracks_lk(
        before,
        after,
        {
            "source_frame_ref": "frame-0",
            "target_frame_ref": "frame-1",
            "max_fb_error": 0.75,
            "max_lk_error": 35.0,
        },
    )
    transform = estimate_global_motion_2d(
        tracks,
        {
            "min_tracks": 10,
            "min_inliers": 8,
            "min_inlier_ratio": 0.6,
            "ransac_reproj_threshold": 1.5,
            "max_rotation_deg": 8,
            "min_scale": 0.9,
            "max_scale": 1.1,
            "min_overlap_ratio": 0.7,
        },
    )
    assert transform.valid
    assert transform.direction == "source_to_target"
    accepted = np.asarray(tracks.valid_indices())
    errors = np.linalg.norm(
        np.asarray(transform.map_points(np.asarray(tracks.source_points)[accepted]))
        - np.asarray(tracks.target_points)[accepted],
        axis=1,
    )
    assert float(np.median(errors)) <= 0.75
    actual = transform.normalized_matrix()
    assert np.linalg.norm(actual[:2, 2] - expected[:2, 2]) <= 0.75
    actual_angle = math.degrees(math.atan2(actual[1, 0], actual[0, 0]))
    assert abs(actual_angle - 2.0) <= 0.25


def test_ransac_accepts_seventy_percent_inliers_and_marks_partition():
    rng = np.random.default_rng(33)
    source = rng.uniform((10, 10), (190, 130), size=(100, 2))
    matrix = _similarity(tx=3.0, ty=2.0, angle_deg=-1.5, scale=1.0)
    homogeneous = np.column_stack((source, np.ones(len(source))))
    target = (matrix @ homogeneous.T).T[:, :2]
    target[:30] = rng.uniform((0, 0), (200, 140), size=(30, 2))
    tracks = FeatureTrackSet2D(
        source_frame_ref="a", target_frame_ref="b",
        source_space="frame_px", target_space="frame_px",
        source_size=(200, 140), target_size=(200, 140),
        track_ids=tuple(range(100)), source_points=tuple(map(tuple, source)),
        target_points=tuple(map(tuple, target)), status=("valid",) * 100,
    )
    result = estimate_global_motion_2d(
        tracks,
        {
            "min_tracks": 20,
            "min_inliers": 50,
            "min_inlier_ratio": 0.6,
            "ransac_reproj_threshold": 0.5,
            "max_rotation_deg": 5,
            "min_scale": 0.95,
            "max_scale": 1.05,
            "min_overlap_ratio": 0.8,
        },
    )
    assert result.valid
    assert result.inlier_count == 70
    assert len(result.quality["inlier_mask"]) == 100
    assert sum(result.quality["inlier_mask"]) == 70


def test_blank_frame_is_typed_invalid_not_identity_success():
    blank = np.zeros((80, 120), np.uint8)
    tracks = sparse_tracks_lk(blank, blank)
    result = estimate_global_motion_2d(tracks, {"min_tracks": 4, "min_inliers": 3})
    assert not result.valid
    assert result.issues[0]["code"] == "insufficient_tracks"


def test_rejected_lk_points_do_not_publish_undefined_negative_errors(
    monkeypatch,
):
    points = np.asarray(
        (((10.0, 10.0),), ((30.0, 30.0),)),
        dtype=np.float32,
    )
    calls = 0

    monkeypatch.setattr(
        cv2,
        "goodFeaturesToTrack",
        lambda *_args, **_kwargs: points.copy(),
    )

    def _flow(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return (
                points.copy(),
                np.asarray(((1,), (0,)), dtype=np.uint8),
                np.asarray(((0.25,), (-1.0,)), dtype=np.float32),
            )
        return (
            points.copy(),
            np.asarray(((1,), (0,)), dtype=np.uint8),
            np.zeros((2, 1), dtype=np.float32),
        )

    monkeypatch.setattr(cv2, "calcOpticalFlowPyrLK", _flow)

    tracks = sparse_tracks_lk(
        np.zeros((48, 64), dtype=np.uint8),
        np.zeros((48, 64), dtype=np.uint8),
    )

    assert tracks.status == ("valid", "rejected")
    assert tracks.lk_error == (0.25, None)
    assert tracks.fb_error == (0.0, None)


def test_forward_warp_direction_places_asymmetric_marker_at_transformed_location():
    image = np.zeros((60, 90), np.uint8)
    image[14:19, 21:27] = 255
    tracks = FeatureTrackSet2D(
        source_frame_ref="a", target_frame_ref="b",
        source_space="frame_px", target_space="frame_px",
        source_size=(90, 60), target_size=(90, 60),
        track_ids=tuple(range(5)),
        source_points=((10, 10), (20, 10), (10, 20), (30, 22), (40, 37)),
        target_points=((17, 6), (27, 6), (17, 16), (37, 18), (47, 33)),
        status=("valid",) * 5,
    )
    transform = estimate_global_motion_2d(
        tracks,
        {
            "min_tracks": 5, "min_inliers": 5, "min_inlier_ratio": 1,
            "ransac_reproj_threshold": 0.1, "max_rotation_deg": 2,
            "min_scale": 0.99, "max_scale": 1.01, "min_overlap_ratio": 0.7,
        },
    )
    assert transform.valid
    warped = warp_with_forward_transform(image, transform)
    ys, xs = np.nonzero(warped > 200)
    assert 27 <= float(xs.mean()) <= 33
    assert 10 <= float(ys.mean()) <= 16


def test_degenerate_and_low_overlap_transforms_are_rejected():
    points = tuple((float(i), 20.0) for i in range(20))
    tracks = FeatureTrackSet2D(
        source_frame_ref="a", target_frame_ref="b",
        source_space="frame_px", target_space="frame_px",
        source_size=(100, 70), target_size=(100, 70),
        track_ids=tuple(range(20)), source_points=points,
        target_points=tuple((x + 90, y) for x, y in points), status=("valid",) * 20,
    )
    result = estimate_global_motion_2d(
        tracks,
        {
            "min_tracks": 10, "min_inliers": 8, "min_inlier_ratio": 0.5,
            "ransac_reproj_threshold": 1, "max_rotation_deg": 5,
            "min_scale": 0.9, "max_scale": 1.1, "min_overlap_ratio": 0.5,
        },
    )
    assert not result.valid
    assert result.issues[0]["code"] in {"motion_estimation_failed", "motion_low_overlap"}
