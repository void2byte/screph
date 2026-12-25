from __future__ import annotations

import json
import math

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
    normalize_uav_stabilization_params,
)


def _ref(index: int) -> SourceFrameRef:
    return SourceFrameRef("asset-uav", "revision-1", source_frame_ordinal=index)


def _packet(index: int, image: np.ndarray) -> DecodedFramePacket:
    return DecodedFramePacket(index, _ref(index), None, image, "BGR")


def _base() -> np.ndarray:
    image = np.zeros((150, 210, 3), np.uint8)
    rng = np.random.default_rng(117)
    for index in range(110):
        x = int(rng.integers(12, 198))
        y = int(rng.integers(12, 138))
        cv2.circle(image, (x, y), 2 + index % 3, (80 + index % 3 * 70,) * 3, -1)
    cv2.putText(image, "UAV", (25, 92), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 2)
    return image


def _matrix(tx: float, ty: float, angle: float = 0.0) -> np.ndarray:
    radians = math.radians(angle)
    c, s = math.cos(radians), math.sin(radians)
    return np.asarray(((c, -s, tx), (s, c, ty), (0, 0, 1)), np.float64)


def test_processor_warmup_valid_reset_invalid_and_json_contract():
    processor = UavSparseStabilizationProcessor()
    processor.open(
        TemporalExecutionContext(
            "run-uav",
            {
                "min_tracks": 8,
                "min_inliers": 6,
                "max_debug_tracks": 7,
                "max_rotation_deg": 8,
                "min_overlap_ratio": 0.65,
            },
        )
    )
    base = _base()
    warmup = processor.process(_packet(0, base))
    assert warmup.payload["state"] == "warmup"
    assert FrameTransform2D.from_data(warmup.payload["correction_transform"]).valid

    moved = cv2.warpAffine(base, _matrix(4, -3, 1.0)[:2], (base.shape[1], base.shape[0]))
    valid = processor.process(_packet(1, moved))
    assert valid.payload["state"] == "valid"
    assert valid.payload["quality"]["inliers"] >= 6
    assert len(valid.payload["tracks"]["sample"]) <= 7
    json.loads(json.dumps(dict(valid.payload)))

    processor.reset("gap")
    after_gap = processor.process(_packet(2, moved))
    assert after_gap.payload["state"] == "warmup"

    blank = np.zeros_like(base)
    invalid = processor.process(_packet(3, blank))
    assert invalid.payload["state"] == "invalid"
    assert invalid.payload["correction_transform"] is None
    assert invalid.payload["issue"]["code"] in {
        "insufficient_tracks", "motion_estimation_failed",
    }
    processor.close("completed")


def test_emit_track_points_is_separate_bounded_optional_observation():
    processor = UavSparseStabilizationProcessor()
    processor.open(
        TemporalExecutionContext(
            "run-uav-tracks",
            {
                "emit_track_points": True,
                "max_debug_tracks": 3,
                "min_tracks": 8,
                "min_inliers": 6,
                "min_overlap_ratio": 0.6,
            },
        )
    )
    base = _base()
    processor.process(_packet(0, base))
    moved = cv2.warpAffine(base, _matrix(2, 1)[:2], (base.shape[1], base.shape[0]))
    main, full = processor.process(_packet(1, moved))
    assert main.output_kind == "uav_stabilization_transform"
    assert len(main.payload["tracks"]["sample"]) == 3
    assert full.output_kind == "feature_tracks_2d"
    assert len(full.payload["track_ids"]) > 3
    assert len(full.payload["ransac_inlier_track_indices"]) >= 6


def test_causal_stabilization_reduces_synthetic_shake_and_preserves_valid_area():
    processor = UavSparseStabilizationProcessor()
    processor.open(
        TemporalExecutionContext(
            "run-shake",
            {
                "ema_alpha": 0.15,
                "valid_rect_window": 20,
                "min_tracks": 8,
                "min_inliers": 6,
                "max_rotation_deg": 8,
                "min_overlap_ratio": 0.65,
            },
        )
    )
    base = _base()
    raw_positions = []
    stabilized_positions = []
    valid_area_ratios = []
    point = np.asarray((90.0, 70.0, 1.0))
    for index in range(24):
        smooth_x = index * 0.7
        shake_x = 3.8 if index % 2 else -3.8
        shake_y = 2.2 if index % 3 else -2.2
        path = _matrix(smooth_x + shake_x, shake_y, (1 if index % 2 else -1) * 0.55)
        frame = cv2.warpAffine(base, path[:2], (base.shape[1], base.shape[0]))
        observation = processor.process(_packet(index, frame))
        if observation.payload["state"] != "valid":
            continue
        raw = FrameTransform2D.from_data(observation.payload["raw_path_transform"]).normalized_matrix()
        smooth = FrameTransform2D.from_data(observation.payload["smoothed_path_transform"]).normalized_matrix()
        raw_positions.append((raw @ point)[:2])
        stabilized_positions.append((smooth @ point)[:2])
        rect = observation.payload["valid_rect"]
        valid_area_ratios.append(rect["width"] * rect["height"] / float(base.shape[0] * base.shape[1]))
    raw_step = np.diff(np.asarray(raw_positions), axis=0)
    stable_step = np.diff(np.asarray(stabilized_positions), axis=0)
    raw_rms = float(np.sqrt(np.mean(np.sum(raw_step * raw_step, axis=1))))
    stable_rms = float(np.sqrt(np.mean(np.sum(stable_step * stable_step, axis=1))))
    assert stable_rms <= raw_rms * 0.7
    assert min(valid_area_ratios) >= 0.7


def test_parameter_validation_is_fail_closed():
    assert normalize_uav_stabilization_params({})["window_size"] == 21
    for params in (
        {"window_size": 10},
        {"ema_alpha": 0},
        {"min_inlier_ratio": 1.1},
        {"valid_rect_window": 0},
    ):
        try:
            normalize_uav_stabilization_params(params)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid parameters were accepted: {params}")
