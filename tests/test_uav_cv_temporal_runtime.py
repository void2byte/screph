from __future__ import annotations

import json
import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FeatureTrackSet2D, FrameTransform2D
from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.contracts import TemporalObservation, TemporalRunSpec
from screen_selector.cv.temporal.execution_recipe import (
    validate_temporal_execution_recipe,
)
from screen_selector.cv.temporal.export import TemporalArtifactExportService
from screen_selector.cv.temporal.runner import (
    SequentialTemporalRunner,
    _normalize_observation_coordinates,
)
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
)


def _frames():
    first = np.zeros((100, 140, 3), np.uint8)
    rng = np.random.default_rng(901)
    for index in range(80):
        point = tuple(int(value) for value in rng.integers((8, 8), (132, 92)))
        cv2.circle(first, point, 2 + index % 2, (180 + index % 2 * 70,) * 3, -1)
    matrix = np.asarray(((1, 0, 4), (0, 1, -2)), np.float64)
    second = cv2.warpAffine(first, matrix, (140, 100))
    return first, second


def _snapshot():
    return TemporalInputSnapshot(
        "uav-snapshot",
        tuple(
            TemporalInputEntry(
                index,
                SourceFrameRef("asset-uav", "revision-1", source_frame_ordinal=index),
            )
            for index in range(2)
        ),
        "timeline-uav",
        3,
    )


class _Reader:
    implementation_id = "test.uav.reader"

    def __init__(self, snapshot, frames):
        self.snapshot = snapshot
        self.frames = frames
        self.index = 0

    def open(self, read_spec):
        assert read_spec.input_snapshot is self.snapshot

    def read_next(self):
        if self.index >= len(self.frames):
            return None
        entry = self.snapshot.entries[self.index]
        packet = DecodedFramePacket(
            self.index, entry.source_frame_ref, None, self.frames[self.index], "BGR"
        )
        self.index += 1
        return packet

    def close(self, reason):
        self.close_reason = reason


def _params():
    return {
        "min_tracks": 6,
        "min_inliers": 5,
        "min_inlier_ratio": 0.5,
        "min_overlap_ratio": 0.6,
        "max_rotation_deg": 8,
        "max_debug_tracks": 8,
        "emit_track_points": True,
    }


def test_runner_normalizes_nested_transform_track_and_rect_to_source_resolution():
    snapshot = _snapshot()
    frames = _frames()
    processor = UavSparseStabilizationProcessor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "scaled-uav", processor.processor_id, snapshot, _params(),
            gap_policy="reset", processing_scale=0.5,
        ),
        reader=_Reader(snapshot, frames),
        read_spec=TemporalReadSpec(snapshot, "test.uav.reader"),
        processor=processor,
    )
    main = next(
        item for item in outcome.observations
        if item.sequence_number == 1 and item.output_kind == "uav_stabilization_transform"
    )
    transform = FrameTransform2D.from_data(main.payload["interframe_transform"])
    assert transform.source_size == (140, 100)
    assert np.linalg.norm(transform.normalized_matrix()[:2, 2] - (4, -2)) <= 1.0
    assert main.payload["processing_scale"] == 0.5
    rect = main.payload["valid_rect"]
    assert rect["width"] <= 140 and rect["height"] <= 100
    full_tracks = next(
        item for item in outcome.observations
        if item.sequence_number == 1 and item.output_kind == "feature_tracks_2d"
    )
    restored = FeatureTrackSet2D.from_data(full_tracks.payload)
    assert restored.source_size == (140, 100)

    raw_path = FrameTransform2D.from_data(main.payload["raw_path_transform"])
    trajectory = main.payload["image_trajectory_sample"]
    assert (trajectory["x"], trajectory["y"]) == pytest.approx(
        tuple(raw_path.normalized_matrix()[:2, 2])
    )
    assert trajectory["coordinate_space"] == "frame_px"


def test_scale_normalization_converts_fb_distance_but_not_lk_intensity_error():
    ref = SourceFrameRef("asset-uav", "revision-1", source_frame_ordinal=1)
    full = _normalize_observation_coordinates(
        TemporalObservation(1, ref, "feature_tracks_2d", {
            "schema_version": "screph.feature_track_set_2d.v1",
            "lk_error": [4.0, None], "fb_error": [0.25, None],
        }),
        0.5,
    )
    assert full.payload["lk_error"] == [4.0, None]
    assert full.payload["fb_error"] == [0.5, None]
    compact = _normalize_observation_coordinates(
        TemporalObservation(1, ref, "uav_stabilization_transform", {
            "tracks": {"sample": [{"lk_error": 4.0, "fb_error": 0.25}]},
        }),
        0.5,
    )
    assert compact.payload["tracks"]["sample"] == [{"lk_error": 4.0, "fb_error": 0.5}]


def test_scale_normalization_keeps_pose_residual_but_converts_pixel_residual():
    ref = SourceFrameRef("asset-uav", "revision-1", source_frame_ordinal=1)
    pose = _normalize_observation_coordinates(
        TemporalObservation(1, ref, "camera_pose_se3", {
            "camera_pose": {"residual": 0.002}, "quality": {"residual": 0.002},
        }),
        0.5,
    )
    assert pose.payload["quality"]["residual"] == 0.002
    assert pose.payload["camera_pose"]["residual"] == 0.002
    image = _normalize_observation_coordinates(
        TemporalObservation(1, ref, "uav_stabilization_transform", {
            "quality": {"residual": 0.25, "median_fb_error": 0.5},
        }),
        0.5,
    )
    assert image.payload["quality"] == {"residual": 0.5, "median_fb_error": 1.0}


def test_stabilization_window_sizes_declare_the_odd_rule_of_the_validator():
    registry = build_temporal_provider_registry(AppMode.UAV)
    descriptor = registry.descriptor(UavSparseStabilizationProcessor.processor_id)
    rules = {item.name: item.value_rule for item in descriptor.params}
    assert rules["block_size"] == rules["window_size"] == "odd_int"


def test_temporal_service_persists_exact_immutable_recipe_and_codegen_lifecycle(tmp_path):
    snapshot = _snapshot()
    draft = _params()
    run_spec = TemporalRunSpec(
        "persisted-uav", UavSparseStabilizationProcessor.processor_id,
        snapshot, draft, gap_policy="reset", parameter_revision=7,
        processing_scale=0.5,
        source_verification={"asset-uav": "revision-1"},
    )
    registry = build_temporal_provider_registry(AppMode.UAV)
    processor = registry.create(UavSparseStabilizationProcessor.processor_id)
    store = TemporalRunStoreService(tmp_path)
    service = TemporalRunService(store)

    outcome = service.execute(
        run_spec=run_spec,
        reader=_Reader(snapshot, _frames()),
        read_spec=TemporalReadSpec(snapshot, "test.uav.reader"),
        processor=processor,
    )
    assert outcome.status.value == "completed"
    draft["ema_alpha"] = 0.99

    config = dict(store.query_service().get_run_config("persisted-uav"))
    recipe = validate_temporal_execution_recipe(config["execution_recipe"])
    assert config["execution_recipe_hash"] == recipe["recipe_hash"]
    assert recipe["provider_params"]["ema_alpha"] == 0.2
    assert recipe["provider_params"]["min_tracks"] == 6
    assert recipe["source"]["input_snapshot_id"] == "uav-snapshot"
    assert recipe["execution"]["processing_scale"] == 0.5
    assert recipe["execution"]["gap_policy"] == "reset"
    assert recipe["implementation_provenance"]["algorithm_id"] == (
        "opencv.gftt_pyr_lk_affine_partial_ransac"
    )
    ir = TemporalArtifactExportService(store.query_service()).resolve_codegen_ir(
        "persisted-uav"
    )
    assert ir["recipe_hash"] == recipe["recipe_hash"]
    assert [item["operation"] for item in ir["ordered_lifecycle"]] == [
        "open", "process", "reset", "flush", "close"
    ]
    exported = TemporalArtifactExportService(store.query_service()).export_neutral_json(
        "persisted-uav", tmp_path / "uav-export.json"
    )
    export_payload = json.loads(exported.read_text(encoding="utf-8"))
    assert export_payload["run"]["codegen_ir"]["recipe_hash"] == recipe["recipe_hash"]
    assert export_payload["run"]["codegen_ir"]["provider_params"]["min_tracks"] == 6
