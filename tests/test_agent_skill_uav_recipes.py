"""Offline recipe evidence: licensed photographs with controlled, known changes.

These tests do not establish accuracy on an actual flight recording.
"""
from __future__ import annotations

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.demo_images import load_demo_image_bgr
from screen_selector.cv.methods.core.types import CVResultStatus
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.processors.uav_stabilization import UavSparseStabilizationProcessor
from screen_selector.cv.uav.domain.sources import UavInputBundle
from screen_selector.cv.uav.domain.task_card import UavTaskCard
from screen_selector.cv.uav.dry_run import run_uav_plan_dry_run
from screen_selector.cv.uav.planning.presets import build_uav_preset
from screen_selector.cv.uav.steps.detection_tracking import UavSegmentRegionsStep
from screen_selector.cv.uav.steps.quality_motion import UavQualityCheckStep, UavSelectKeyframesStep
from vision.cv_algorithms.sparse_motion import sparse_tracks_lk


def _photo():
    return cv2.resize(load_demo_image_bgr("camera"), (256, 256), interpolation=cv2.INTER_AREA)


def test_photo_quality_ranking_and_keyframe_reject_degradation():
    photo = _photo()
    frames = (photo, cv2.GaussianBlur(photo, (21, 21), 5), np.zeros_like(photo))
    rows = []
    for index, frame in enumerate(frames):
        result = UavQualityCheckStep().run_as_step(frame, {"blur_min": 20}, {})
        row = dict(result.data["uav"]["quality"][0], frame_id=str(index))
        rows.append(row)
    assert rows[0]["blur_score"] > 10 * rows[1]["blur_score"]
    assert rows[0]["passed"] and not rows[1]["passed"] and not rows[2]["passed"]
    selected = UavSelectKeyframesStep().run_as_step(
        photo, {"max_keyframes": 2, "require_usable": True}, {"data": {"uav": {"quality": rows}}}
    )
    assert [row["frame_id"] for row in selected.data["uav"]["keyframes"]] == ["0"]
    print("photo quality blur scores", [round(row["blur_score"], 4) for row in rows])


def test_aoi_controlled_patch_on_photographic_background_and_absence():
    background = (_photo().astype(np.float32) * 0.25).astype(np.uint8)
    image = background.copy()
    image[70:100, 90:130] = 220
    params = {"method": "threshold", "threshold": 160, "min_area": 25, "approx_epsilon_px": 0}
    result = UavSegmentRegionsStep().run_as_step(image, params, {})
    expected = np.zeros(image.shape[:2], dtype=np.uint8)
    expected[70:100, 90:130] = 255
    np.testing.assert_array_equal(result.mask, expected)
    segment, = result.data["segments"]
    assert segment["bbox"] == {"x": 90., "y": 70., "width": 40., "height": 30.}
    # OpenCV contour area is not the number of foreground pixels.
    assert segment["area_px2"] == 39 * 29
    negative = UavSegmentRegionsStep().run_as_step(background, params, {})
    assert negative.data["segments"] == []
    invalid = UavSegmentRegionsStep().run_as_step(image, {"method": "adaptive_threshold", "adaptive_block_size": 4}, {})
    assert invalid.status == CVResultStatus.USER_CONFIG_ERROR


def _change_plan():
    card = UavTaskCard.from_dict({
        "task_id": "photo-change", "source_ref": "current", "goal": "Locate controlled image change.",
        "target_type": "CHANGE_REGION", "source_bundle": {"source_id": "photo-pair", "source_kind": "frame_sequence", "media_refs": ["reference", "current"]},
        "temporal_frame_pair": {"reference_frame_ref": "reference", "current_frame_ref": "current", "reference_timestamp_ms": 1000., "current_timestamp_ms": 1250.},
        "roi": {"space": "frame_px", "x": 60, "y": 40, "width": 100, "height": 100},
    })
    return build_uav_preset(card, preset_id="detect_change_region_pair", options={"params": {"detect_changes": {"histogram_correlation_max": 1., "mean_absdiff_min": 0., "pixel_absdiff_min": 20}}})


def test_photo_pair_change_localizes_patch_and_rejects_wrong_clock():
    before = _photo()
    after = before.copy()
    after[70:100, 90:130] = (after[70:100, 90:130].astype(np.uint16) + 128).astype(np.uint8)
    plan = _change_plan()
    def evaluate(current, timestamp=1250.):
        return run_uav_plan_dry_run(plan, UavInputBundle.from_frames({"reference": before, "current": current}, timestamps_ms={"reference": 1000., "current": timestamp})).to_dict()
    result = evaluate(after)
    assert result["state"] == "ready", result
    candidate, = result["candidates"]
    assert candidate["geometry"]["bbox"] == {"x": 90, "y": 70, "w": 40, "h": 30}
    assert evaluate(before)["candidate_count"] == 0
    wrong_clock = evaluate(after, 1300.)
    assert wrong_clock["state"] == "blocked"
    assert wrong_clock["diagnostics"][0]["code"] == "frame_time_mismatch"


def test_photo_sparse_tracking_displacement_and_textureless_rejection():
    before = _photo()
    after = cv2.warpAffine(before, np.float32([[1, 0, 4], [0, 1, -3]]), (256, 256))
    tracks = sparse_tracks_lk(before, after, {"source_frame_ref": "photo-0", "target_frame_ref": "photo-1", "max_fb_error": .75})
    accepted = np.asarray(tracks.valid_indices(), dtype=int)
    assert len(accepted) >= 20
    displacement = np.asarray(tracks.target_points)[accepted] - np.asarray(tracks.source_points)[accepted]
    error = float(np.median(np.linalg.norm(displacement - (4, -3), axis=1)))
    assert error < .25
    blank = np.zeros_like(before)
    assert sparse_tracks_lk(blank, blank).valid_indices() == ()
    print("photo LK accepted points / median endpoint error px", len(accepted), error)


def test_photo_causal_stabilization_reduces_known_jitter_and_resets():
    before = _photo()
    processor = UavSparseStabilizationProcessor()
    processor.open(TemporalExecutionContext("photo-jitter", {"ema_alpha": .15, "min_tracks": 10, "min_inliers": 8, "min_overlap_ratio": .7}))
    raw_positions, smooth_positions, valid_ratios = [], [], []
    try:
        for index in range(16):
            dx, dy = index * .4 + (3 if index % 2 else -3), (2 if index % 3 else -2)
            frame = cv2.warpAffine(before, np.float32([[1, 0, dx], [0, 1, dy]]), (256, 256))
            packet = DecodedFramePacket(index, SourceFrameRef("photo", "known-warps-v1", source_frame_ordinal=index), None, frame, "BGR")
            observation = processor.process(packet)
            if index == 0:
                assert observation.payload["state"] == "warmup"
                continue
            assert observation.payload["state"] == "valid", observation.payload
            for key, output in (("raw_path_transform", raw_positions), ("smoothed_path_transform", smooth_positions)):
                output.append((FrameTransform2D.from_data(observation.payload[key]).normalized_matrix() @ (128, 128, 1))[:2])
            rect = observation.payload["valid_rect"]
            valid_ratios.append(rect["width"] * rect["height"] / 256 ** 2)
        raw_rms = float(np.sqrt(np.mean(np.diff(raw_positions, axis=0) ** 2)))
        smooth_rms = float(np.sqrt(np.mean(np.diff(smooth_positions, axis=0) ** 2)))
        assert smooth_rms < raw_rms * .5
        assert min(valid_ratios) > .8
        processor.reset("source_changed")
        assert processor.process(packet).payload["state"] == "warmup"
        print("photo stabilization raw/smooth RMS px and minimum valid area", raw_rms, smooth_rms, min(valid_ratios))
    finally:
        processor.close("completed")
