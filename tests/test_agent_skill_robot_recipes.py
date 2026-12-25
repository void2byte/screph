"""Bounded offline checks of supplied math and existing owners, never robot control."""

from dataclasses import replace
import hashlib
import runpy
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.demo_images import get_demo_image, load_demo_image_bgr
from vision.cv_algorithms.sparse_motion import estimate_global_motion_2d, sparse_tracks_lk


ROOT = Path(__file__).resolve().parents[1]
BUILTIN = ROOT / "runtime/agent_skills/builtin"


def _example(package, file):
    """Explicitly execute this repository's reviewed offline example, not discovery."""
    path = BUILTIN / package / "references" / file
    return SimpleNamespace(**runpy.run_path(str(path)))


def _identity(image, source, ordinal):
    return {"source_id": source, "ordinal": ordinal,
            "pixel_sha256": hashlib.sha256(image.tobytes()).hexdigest()}


def test_robot_camera_recipe_recovers_known_translation_on_real_demo_photo():
    before = load_demo_image_bgr("camera")
    after = cv2.warpAffine(before, np.float32([[1, 0, 9], [0, 1, -6]]),
                           (before.shape[1], before.shape[0]), borderMode=cv2.BORDER_CONSTANT)
    first, second = _identity(before, "demo-camera", 0), _identity(after, "derived-shift", 1)
    tracks = sparse_tracks_lk(before, after, {"source_frame_ref": first, "target_frame_ref": second})
    motion = estimate_global_motion_2d(tracks)
    assert motion.valid and motion.direction == "source_to_target"
    assert dict(motion.source_frame_ref) == first and dict(motion.target_frame_ref) == second
    # Independent spatial oracle points are not fed to the LK/RANSAC fit.
    probes = np.array([[75, 80, 1], [200, 180, 1], [350, 300, 1]], float)
    predicted = (motion.normalized_matrix() @ probes.T).T[:, :2]
    errors = np.linalg.norm(predicted - (probes[:, :2] + [9, -6]), axis=1)
    assert errors.max() < 0.1
    assert motion.residual < 0.1 and motion.overlap_ratio > 0.9
    print(json.dumps({"case": "camera_known_shift", "encoded_sha256": get_demo_image("camera").sha256,
                      "before": first, "after": second, "accepted": len(tracks.valid_indices()),
                      "inliers": motion.inlier_count, "residual_px": motion.residual,
                      "max_probe_error_px": float(errors.max()), "overlap": motion.overlap_ratio}))


@pytest.mark.parametrize("negative", ["different_photo", "texture_lost"])
def test_robot_camera_recipe_rejects_hard_negatives(negative):
    before = load_demo_image_bgr("camera")
    after = (cv2.resize(load_demo_image_bgr("chelsea"), (before.shape[1], before.shape[0]))
             if negative == "different_photo" else np.zeros_like(before))
    tracks = sparse_tracks_lk(before, after, {
        "source_frame_ref": _identity(before, "demo-camera", 0),
        "target_frame_ref": _identity(after, negative, 1),
    })
    motion = estimate_global_motion_2d(tracks)
    assert not motion.valid
    assert "insufficient_tracks" in {issue["code"] for issue in motion.issues}
    print(json.dumps({"case": negative, "accepted": len(tracks.valid_indices()), "valid": motion.valid}))


def test_robot_calibration_recipe_rigid_matrix_and_inverse_oracle():
    example = _example("robot-sensor-calibration-review", "calibration_math.py.txt")
    transform = np.array([[0, -1, 0, 2], [1, 0, 0, 3], [0, 0, 1, 4], [0, 0, 0, 1]], float)
    source = np.array([[1, 0, 2], [0, 1, 0]], float)
    target = example.transform_points_m(source, transform, source_frame="camera_optical", target_frame="map")
    np.testing.assert_allclose(target, [[2, 4, 6], [1, 3, 4]], atol=1e-12)
    inverse = np.eye(4)
    inverse[:3, :3] = transform[:3, :3].T
    inverse[:3, 3] = -transform[:3, :3].T @ transform[:3, 3]
    np.testing.assert_allclose(example.transform_points_m(target, inverse, source_frame="map",
                                                        target_frame="camera_optical"), source, atol=1e-12)
    reflected = transform.copy()
    reflected[:3, 0] *= -1
    with pytest.raises(ValueError, match="rigid_transform_required"):
        example.transform_points_m(source, reflected, source_frame="camera_optical", target_frame="map")


def test_robot_calibration_recipe_metric_depth_and_unknown_mask():
    example = _example("robot-sensor-calibration-review", "calibration_math.py.txt")
    intrinsic = np.array([[100, 0, 1], [0, 200, 0], [0, 0, 1]], float)
    depth = np.array([[0, 1000, 2000], [np.nan, 1000, -10]])
    points, valid = example.backproject_rectified_depth(depth, intrinsic,
                                                       depth_scale_m_per_unit=0.001, rectified=True)
    np.testing.assert_array_equal(valid, [[False, True, True], [False, True, False]])
    np.testing.assert_allclose(points[valid], [[0, 0, 1], [0.02, 0, 2], [0, 0.005, 1]])
    assert np.isnan(points[~valid]).all()
    with pytest.raises(ValueError, match="rectified_depth_required"):
        example.backproject_rectified_depth(depth, intrinsic, depth_scale_m_per_unit=.001, rectified=False)
    with pytest.raises(ValueError, match="metric_depth_scale_required"):
        example.backproject_rectified_depth(depth, intrinsic, depth_scale_m_per_unit=0, rectified=True)


def test_robot_calibration_recipe_timing_boundary_and_wrong_clock():
    example = _example("robot-sensor-calibration-review", "calibration_math.py.txt")
    args = {"first_clock": "sensor-clock", "second_clock": "sensor-clock", "max_delta_ns": 10}
    assert example.validate_pair_timing(100, 110, **args) == 10
    with pytest.raises(ValueError, match="pair_outside_time_budget"):
        example.validate_pair_timing(100, 111, **args)
    with pytest.raises(ValueError, match="clock_domain_mismatch"):
        example.validate_pair_timing(100, 100, **{**args, "second_clock": "host-clock"})


def test_robot_occupancy_recipe_unknown_resampling_and_world_center_oracles():
    example = _example("robot-occupancy-map-review", "occupancy_math.py.txt")
    grid = np.array([[-1, 0], [50, 100]], dtype=np.int8)
    before = grid.copy()
    enlarged = example.resample_nearest(grid, (4, 4))
    np.testing.assert_array_equal(enlarged, [[-1, -1, 0, 0], [-1, -1, 0, 0],
                                           [50, 50, 100, 100], [50, 50, 100, 100]])
    np.testing.assert_array_equal(example.conservative_blocks(grid, (2, 2)), [[-1]])
    np.testing.assert_array_equal(example.conservative_blocks([[0, 50], [10, 100]], (2, 2)), [[100]])
    centers = example.centers_in_world((2, 2), resolution_m=.5, origin_xy_yaw=(2, 3, np.pi / 2))
    np.testing.assert_allclose(centers, [[[1.75, 3.25], [1.75, 3.75]],
                                       [[1.25, 3.25], [1.25, 3.75]]], atol=1e-12)
    np.testing.assert_array_equal(grid, before)
    # Coarse nearest can MISS unknown; conservative policy must be used explicitly.
    np.testing.assert_array_equal(example.resample_nearest(grid, (1, 1)), [[100]])


@pytest.mark.parametrize("grid", [[[255, 0]], [[-2, 0]], [[.5, 0]], [[True, False]]])
def test_robot_occupancy_recipe_rejects_wrong_encoding(grid):
    example = _example("robot-occupancy-map-review", "occupancy_math.py.txt")
    with pytest.raises(ValueError, match="occupancy_percent_grid_required"):
        example.occupancy_grid(grid)


def test_robot_readonly_recipe_uses_owner_allowlist_and_evidence_guards():
    from screen_selector.cv.ground_robotics.adapters.ros2_readonly import (
        ROS2_PROHIBITED_CAPABILITIES, Ros2ReadonlyAdapterContract,
    )
    from screen_selector.cv.ground_robotics.adapters.nav2_readonly import validate_nav2_readonly_request

    contract = Ros2ReadonlyAdapterContract.from_dict({
        "adapter_id": "offline-contract-test", "capabilities": ["read_service_snapshot"],
        "forbidden_capabilities": sorted(ROS2_PROHIBITED_CAPABILITIES), "side_effects": "none",
        "service_allowlist": [{"name": "/global_costmap/get_costmap",
                               "message_type": "nav2_msgs/srv/GetCostmap"}],
    })
    request = {"service": "/global_costmap/get_costmap", "message_type": "nav2_msgs/srv/GetCostmap",
               "evidence_ref": "owner-issued/snapshot.json"}
    validate_nav2_readonly_request(contract, request).require_allowed()
    assert validate_nav2_readonly_request(contract, {**request, "evidence_ref": ""}).code == "evidence_ref_required"
    assert validate_nav2_readonly_request(contract, {**request, "message_type": "std_srvs/srv/Empty"}).code == "message_type_mismatch"
    with pytest.raises(ValueError, match="prohibited capabilities"):
        replace(contract, capabilities=("publish_control",)).validate_contract()


def test_robot_export_recipe_preserves_integrity_and_metric_provenance(tmp_path):
    from screen_selector.cv.ground_robotics.export_projection import _attach_export_artifact_integrity
    from screen_selector.cv.ground_robotics.map_pointcloud_codecs import _validate_occupancy_metadata_for_nav2

    raw = b'{"values":[-1,0,100]}\n'
    (tmp_path / "map.json").write_bytes(raw)
    artifact = {"artifact_key": "occupancy_grid", "artifact_ref": "map.json", "frame_id": "map",
                "timestamp_policy": "sensor-clock at acquisition", "transform_ref": "frozen/tf.json",
                "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
    rows = _attach_export_artifact_integrity((artifact,), root=tmp_path)
    assert rows[0]["sha256"] == hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="requires frame_id, timestamp_policy and transform_ref"):
        _attach_export_artifact_integrity(({**artifact, "transform_ref": ""},), root=tmp_path)
    (tmp_path / "map.json").write_bytes(raw.replace(b"100", b"000"))
    with pytest.raises(ValueError, match="sha256 does not match"):
        _attach_export_artifact_integrity((artifact,), root=tmp_path)
    with pytest.raises(ValueError, match="unknown occupancy preservation"):
        _validate_occupancy_metadata_for_nav2({"frame_id": "map", "resolution": .5,
                                            "origin": [0, 0, 0], "unknown_policy": "unknown_as_free"})


def test_robot_knowledge_admission_does_not_open_deferred_mode():
    from screen_selector.program_mode import program_mode_profile
    profile = program_mode_profile("ground_robotics")
    assert not profile.selectable and not profile.workflow_ready
    assert profile.maturity == "deferred"


def test_robot_code_recipe_replays_actual_frozen_general_cv_source(tmp_path):
    from automation_runtime import replay_project_cv_sequence
    from project_core.storage import ArtifactStore
    from screen_selector.capture.application.frozen_source_catalog import (
        FrozenSourceError, create_frozen_reader, freeze_source_catalog,
    )
    from screen_selector.capture.application.temporal_reader import TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec
    from screen_selector.capture.domain.external_sources import MediaSourceSpec
    from screen_selector.capture.domain.source_fingerprint import fingerprint_folder_members
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef
    from screen_selector.cv.providers.registry import build_default_temporal_provider_registry
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.temporal.contracts import TemporalRunSpec
    from screen_selector.cv.temporal.processor_resolver import resolve_temporal_processor
    from screen_selector.cv.temporal.replay import prepare_temporal_replay
    from screen_selector.cv.temporal.service import TemporalRunService

    folder = tmp_path / "photos"
    folder.mkdir()
    image = load_demo_image_bgr("camera")
    paths = []
    for index in range(3):
        shifted = cv2.warpAffine(image, np.float32([[1, 0, index * 3], [0, 1, 0]]), (512, 512))
        path = folder / f"{index}.png"
        assert cv2.imwrite(str(path), shifted)
        paths.append(str(path))
    fingerprint = fingerprint_folder_members(paths, root=folder)
    source = MediaSourceSpec("image_folder", str(folder), asset_id="robot-study-photo",
                            asset_revision_id="derived-sequence-v1", clip_id="study",
                            resolved_frame_paths=tuple(paths), frame_count=3,
                            fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
                            fingerprint_size_bytes=fingerprint.size_bytes,
                            fingerprint_modified_ns=fingerprint.modified_ns,
                            fingerprint_verification_level="content_sha256")
    snapshot = TemporalInputSnapshot("robot-study", tuple(TemporalInputEntry(i, SourceFrameRef(
        source.asset_id, source.asset_revision_id, i, pts_ns=i * 1_000_000)) for i in range(3)))
    original = TemporalRunStoreService(tmp_path / "original")
    source_store = ArtifactStore(original.root)
    catalog = freeze_source_catalog(snapshot, (source,), source_store)
    provider = "screph.opencv.activity_event.v1"
    resolved = resolve_temporal_processor(provider_id=provider, execution_definition={}, compiled_plan_digest="",
                                         provider_registry=build_default_temporal_provider_registry(),
                                         scope="offline_range", params={"minimum_frames": 1}, gap_policy="reset", direction="forward")
    spec = TemporalRunSpec("robot-study-original", provider, snapshot, params={"minimum_frames": 1},
                           source_catalog=catalog, capability_plan=resolved.capability_plan)
    reader = create_frozen_reader(catalog, source_store)
    outcome = TemporalRunService(original).execute(run_spec=spec, reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id), processor=resolved.processor)
    assert outcome.status.value == "completed"
    closure = prepare_temporal_replay(original.query_service(), spec.run_id,
        source_store_root=original.root, artifact_store=ArtifactStore(tmp_path / "published"))
    Path(paths[0]).write_bytes(b"original mutable source changed after publication")
    receipt = replay_project_cv_sequence(closure.manifest_path, result_store=tmp_path / "replayed")
    assert receipt.status == "completed"
    assert receipt.coverage["visited_count"] == receipt.coverage["requested_count"] == 3
    assert receipt.source_catalog_digest == catalog["catalog_sha256"]
    query = TemporalRunStoreService(tmp_path / "replayed").query_service()
    rows = query.query_run_observations(receipt.run_id)
    assert tuple(dict.fromkeys(row.source_frame_ref.source_frame_ordinal for row in rows)) == (0, 1, 2)
    first_member = catalog["assets"][0]["members"][0]
    (Path(closure.manifest_path).parent / first_member["artifact_ref"]).write_bytes(b"corrupted")
    with pytest.raises(FrozenSourceError):
        replay_project_cv_sequence(closure.manifest_path, result_store=tmp_path / "must-not-complete")
    print(receipt.to_json())
