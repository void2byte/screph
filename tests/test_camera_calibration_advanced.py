"""Known geometry and independent controls for advanced calibration."""
from dataclasses import asdict
import copy
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from camera_calibration.application.advanced import INPUT_SCHEMA, advanced_from_dict, advanced_to_dict, solve_advanced
from camera_calibration.application.advanced_jobs import run_advanced
from vision.calibration.advanced_geometry import CameraGeometry, inverse, pose_matrix
from vision.calibration.contracts import CalibrationError
from vision.calibration.plane import estimate_camera_pose, map_plane_points, measure_plane_distance, solve_plane
from vision.calibration.stereo import StereoPair, rectify_stereo_images, solve_stereo
from vision.calibration.rig import RigView, solve_rig
from vision.calibration.hand_eye import PoseSample, solve_hand_eye, solve_robot_world
from vision.calibration.sensors import OFFSET_CONVENTION, import_kalibr_chain, kalibr_camera_dict, validate_camera_imu


def lens(uid="left", model="pinhole_brown5"):
    distortion = (-0.05, 0.005, 0.0001, -0.0002, 0.0) if model == "pinhole_brown5" else (-0.02, 0.005, 0.0, 0.0)
    return CameraGeometry(model, (640, 480), ((600., 0., 320.), (0., 610., 240.), (0., 0., 1.)),
                          distortion, {"id": uid, "revision": 1, "digest": ("a" if uid == "left" else "b") * 64})


def board():
    x, y = np.meshgrid(np.arange(6), np.arange(5))
    return np.column_stack((x.ravel() * 20, y.ravel() * 20, np.zeros(x.size))).astype(float)


def target_pose(index):
    return pose_matrix([0.10 * np.sin(index * .8), -.12 + index * .025, .035 * np.cos(index),
                        -50 + index * 5, -35 + np.sin(index) * 10, 650 + index * 8])


def stereo_fixture(model="pinhole_brown5"):
    left, right = lens(model=model), lens("right", model)
    relative = pose_matrix([.003, -.015, .002, -100, .5, 1])
    pairs = []
    for index in range(10):
        pose = target_pose(index)
        pairs.append(StereoPair(str(index), board().tolist(), left.project(board(), pose).tolist(),
                                right.project(board(), relative @ pose).tolist(),
                                1_000_000_000 + index * 1_000_000, 1_000_000_100 + index * 1_000_000, "sensor_exposure"))
    return left, right, relative, pairs


def plane_fixture():
    camera = lens()
    objects = np.array([[0, 0, 0], [100, 0, 0], [100, 80, 0], [0, 80, 0], [50, 0, 0], [100, 40, 0]], float)
    controls = np.array([[20, 20, 0], [80, 20, 0], [50, 60, 0]], float)
    pose = pose_matrix([.12, -.08, .02, -50, -40, 650])
    pixels, independent = camera.project(objects, pose), camera.project(controls, pose)
    result = solve_plane(pixels.tolist(), objects[:, :2].tolist(), independent.tolist(), controls[:, :2].tolist(),
                         image_size=camera.image_size, camera=camera, validation_tolerance_mm=.01)
    return result, camera, pose, controls, independent


def test_plane_metric_controls_and_crop_resize_are_exact():
    result, _, _, controls, independent = plane_fixture()
    assert result["qualified"] and result["validation_rms_mm"] < 1e-5
    assert np.allclose(map_plane_points(result, independent.tolist()), controls[:, :2], atol=1e-5)
    assert measure_plane_distance(result, independent[0].tolist(), independent[1].tolist()) == pytest.approx(60, abs=1e-5)
    # crop at (200,150), resize by .5; input_to_calibrated explicitly reverses it.
    cropped = (independent - [200, 150]) * .5
    mapping = [[2, 0, 200], [0, 2, 150], [0, 0, 1]]
    assert np.allclose(map_plane_points(result, cropped.tolist(), input_to_calibrated=mapping), controls[:, :2], atol=1e-5)
    with pytest.raises(CalibrationError, match="height"):
        map_plane_points(result, independent.tolist(), height_mm=1)
    with pytest.raises(CalibrationError, match="outside"):
        map_plane_points(result, [[0., 0.]])


def test_plane_keeps_independent_error_and_rejects_duplicate_controls():
    result, camera, pose, controls, independent = plane_fixture()
    objects = board()[[0, 5, 29, 24]]
    pixels = camera.project(objects, pose)
    bad = solve_plane(pixels.tolist(), objects[:, :2].tolist(), independent.tolist(), (controls[:, :2] + [3, 0]).tolist(),
                      image_size=camera.image_size, camera=camera, validation_tolerance_mm=1)
    assert not bad["qualified"] and bad["validation_rms_mm"] > 2.9
    with pytest.raises(CalibrationError, match="duplicate"):
        solve_plane(pixels.tolist(), objects[:, :2].tolist(), pixels[:3].tolist(), objects[:3, :2].tolist(), image_size=camera.image_size)


def test_known_height_plane_intersects_camera_rays_at_the_declared_height():
    _, camera, pose, controls, independent = plane_fixture()
    objects = board()[[0, 5, 29, 24]]
    result = solve_plane(camera.project(objects, pose).tolist(), objects[:, :2].tolist(), independent.tolist(), controls[:, :2].tolist(),
                         image_size=camera.image_size, camera=camera, height_range_mm=(-30., 30.))
    elevated = controls.copy()
    elevated[:, 2] = 20
    pixels = camera.project(elevated, pose)
    assert np.allclose(map_plane_points(result, pixels.tolist(), height_mm=20), controls[:, :2], atol=1e-4)
    assert not np.allclose(map_plane_points(result, pixels.tolist()), controls[:, :2], atol=.1)
    near_boundary = camera.project([[99.9, 40., 0.]], pose)
    with pytest.raises(CalibrationError, match="metric plane region"):
        map_plane_points(result, near_boundary.tolist(), height_mm=20)


def test_planar_pose_has_declared_direction_and_ambiguity():
    camera = lens()
    objects = board()
    pose = pose_matrix([0., 0., 0., -50., -40., 650.])
    report = estimate_camera_pose(camera.project(objects, pose).tolist(), objects.tolist(), camera)
    assert report["ambiguous"] and not report["qualified"]
    assert np.allclose(report["candidates"][0]["T_camera_from_reference"], pose, atol=1e-5)


@pytest.mark.parametrize("model", ["pinhole_brown5", "opencv_fisheye4"])
def test_stereo_solves_known_baseline_independent_dimensions_and_rectification(model):
    left, right, relative, pairs = stereo_fixture(model)
    result = solve_stereo(left, right, pairs, ["8", "9"])
    assert result["qualified"] and result["validation_rms_px"] < .001
    assert np.allclose(result["T_right_from_left"], relative, atol=.01)
    assert max(row["epipolar_rms_px"] for row in result["pairs"]) < .001
    assert max(row["dimension_rms_mm"] for row in result["pairs"]) < .01
    image = np.full((480, 640, 3), 100, np.uint8)
    a, b, valid = rectify_stereo_images(image, image, left, right, result)
    assert a.shape == b.shape == image.shape and valid.dtype == bool and valid.mean() > .5


def test_stereo_timing_static_protocol_and_failed_holdout():
    left, right, relative, pairs = stereo_fixture()
    row = asdict(pairs[0])
    row["right_timestamp_ns"] += 10_000_000
    pairs[0] = StereoPair(**row)
    with pytest.raises(CalibrationError, match="skew"):
        solve_stereo(left, right, pairs, ["8", "9"])
    row.update(static_verified=True, static_protocol="Camera and target fixed; operator compared bracketing images")
    pairs[0] = StereoPair(**row)
    result = solve_stereo(left, right, pairs, ["8", "9"])
    assert result["timing"][0]["protocol"] == "operator_verified_static"
    corrupted = asdict(pairs[-1])
    corrupted["right_points"] = (np.asarray(corrupted["right_points"]) + [5., 0.]).tolist()
    pairs[-1] = StereoPair(**corrupted)
    result = solve_stereo(left, right, pairs, ["8", "9"])
    assert not result["qualified"]


def rig_fixture():
    cameras = {key: lens(key) for key in ("a", "b", "c")}
    # Distinct digests are not required when exact id differs.
    transforms = {"a": np.eye(4), "b": pose_matrix([0., .01, 0., -100., 0., 0.]),
                  "c": pose_matrix([.01, -.02, .003, 80., 5., 2.])}
    views = []
    for index in range(8):
        pose = target_pose(index)
        # A--B and B--C overlapping views establish a connected partial-FOV rig.
        subset = ("a", "b") if index < 3 else ("b", "c") if index < 6 else ("a", "b", "c")
        observations = {key: {"image_points": cameras[key].project(board(), transforms[key] @ pose).tolist(),
                              "timestamp_ns": 1_000_000_000 + index * 10_000_000} for key in subset}
        views.append(RigView(str(index), board().tolist(), observations, "exposure"))
    return cameras, transforms, views


def test_rig_joint_solve_connected_partial_overlap_and_independent_controls():
    cameras, transforms, views = rig_fixture()
    result = solve_rig(cameras, views, "a", ["6", "7"])
    assert result["qualified"] and result["validation_rms_px"] < .001
    for key, expected in transforms.items():
        assert np.allclose(result["T_camera_from_anchor"][key], expected, atol=.001)
    assert result["jacobian_min_max_ratio"] > 1e-7


def test_rig_disconnected_or_rotation_degenerate_is_a_blocker():
    cameras, _, views = rig_fixture()
    cameras["missing"] = lens("missing")
    with pytest.raises(CalibrationError, match="independent control"):
        solve_rig(cameras, views, "a", ["6", "7"])
    cameras, _, views = rig_fixture()
    # Remove two useful B--C training views while preserving two controls.
    views[4] = RigView("4", board().tolist(), {key: views[4].observations[key] for key in ("b", "c")}, "exposure")
    rows = [view for view in views if view.uid not in ("4", "5")]
    with pytest.raises(CalibrationError, match="Disconnected"):
        solve_rig(cameras, rows, "a", ["6", "7"])


def robot_fixture(configuration="eye_in_hand"):
    x = pose_matrix([.2, -.15, .05, 20., -30., 45.])
    y = pose_matrix([-.1, .08, .04, 100., -50., 700.])
    samples = []
    rng = np.random.default_rng(12)
    for index in range(12):
        g = pose_matrix(np.r_[rng.normal(0, .35, 3), rng.normal(0, 100, 3)])
        c = inverse(x) @ (inverse(g) if configuration == "eye_in_hand" else g) @ y
        stamp = 1_000_000_000 + index * 10_000_000
        samples.append(PoseSample(str(index), g.tolist(), c.tolist(), stamp, stamp, "robot_exposure"))
    return x, y, samples


@pytest.mark.parametrize("configuration,key", [("eye_in_hand", "T_gripper_from_camera"), ("eye_to_hand", "T_base_from_camera")])
def test_hand_eye_both_configurations_match_known_transforms(configuration, key):
    x, _, samples = robot_fixture(configuration)
    result = solve_hand_eye(samples, ["10", "11"], configuration=configuration)
    assert result["qualified"] and np.allclose(result[key], x, atol=1e-6)
    assert max(row["translation_mm"] for row in result["closure_errors"]) < 1e-6


def test_robot_world_both_unknown_transforms_and_corrupted_holdout():
    x, y, samples = robot_fixture()
    result = solve_robot_world(samples, ["10", "11"])
    assert result["qualified"] and np.allclose(result["T_gripper_from_camera"], x, atol=1e-6)
    assert np.allclose(result["T_base_from_world"], y, atol=1e-6)
    changed = asdict(samples[-1])
    changed["T_camera_from_target"] = np.asarray(changed["T_camera_from_target"]).copy()
    changed["T_camera_from_target"][0, 3] += 20
    changed["T_camera_from_target"] = changed["T_camera_from_target"].tolist()
    samples[-1] = PoseSample(**changed)
    assert not solve_robot_world(samples, ["10", "11"])["qualified"]


def test_robot_single_rotation_axis_is_rejected():
    _, _, samples = robot_fixture()
    rows = []
    for index, sample in enumerate(samples):
        changed = asdict(sample)
        changed["T_base_from_gripper"] = pose_matrix([0., 0., index * .05, index * 10., 0., 0.]).tolist()
        rows.append(PoseSample(**changed))
    with pytest.raises(CalibrationError, match="degenerate"):
        solve_hand_eye(rows, ["10", "11"])


def imu_fixture():
    camera = lens()
    transform = pose_matrix([.1, -.03, .02, 20., 5., -10.])
    chain_transform = transform.copy()
    chain_transform[:3, 3] /= 1000
    chain = {"cam0": {**kalibr_camera_dict(camera), "T_cam_imu": chain_transform.tolist(), "timeshift_cam_imu": 0.}}
    result = import_kalibr_chain(chain, camera, camera_clock_domain="camera", imu_clock_domain="imu",
                                solver_release="fixture", source_digest="a" * 64)
    stamps = np.arange(201, dtype=np.int64) * 10_000_000 + 1_000_000_000
    t = np.arange(201) * .01
    gyro = np.column_stack((.5 * np.sin(t * 3), .4 * np.cos(t * 5), .3 * np.sin(t * 7 + .5)))
    rotations = [np.eye(3)]
    for index in range(200):
        rotations.append(rotations[-1] @ cv2.Rodrigues((gyro[index] + gyro[index + 1]) * .005)[0])
    gravity = np.asarray([0., 0., -9.80665])
    imu = [{"timestamp_ns": int(stamp), "angular_velocity": angular.tolist(),
            "acceleration": (-rotation.T @ gravity).tolist()} for stamp, angular, rotation in zip(stamps, gyro, rotations)]
    poses = []
    for index in range(0, 201, 10):
        world_from_imu = np.eye(4)
        world_from_imu[:3, :3] = rotations[index]
        poses.append({"timestamp_ns": int(stamps[index]), "T_camera_from_world": (transform @ inverse(world_from_imu)).tolist()})
    return result, camera, chain, imu, poses


def test_kalibr_units_offset_and_independent_dynamics_are_executable():
    result, _, _, imu, poses = imu_fixture()
    assert not result["qualified"] and result["T_camera_from_imu"][0][3] == pytest.approx(20)
    validated = validate_camera_imu(result, poses, imu, independent_session_id="independent-B")
    assert validated["qualified"]
    assert max(validated["validation"]["rotation_errors_deg"]) < .001
    assert max(validated["validation"]["acceleration_errors_m_s2"]) < .001
    wrong = dict(result, timeshift_cam_imu_seconds=.01)
    with pytest.raises(CalibrationError, match="outside"):
        validate_camera_imu(wrong, poses, imu, independent_session_id="independent-B")
    gravity_wrong = validate_camera_imu(result, poses, imu, gravity_world_m_s2=(0., 0., 9.80665), independent_session_id="independent-B")
    assert not gravity_wrong["qualified"]


def test_kalibr_rejects_model_loss_and_guessed_offset_convention():
    result, camera, chain, _, _ = imu_fixture()
    changed = asdict(camera)
    changed["D"] = [0., 0., 0., 0., .01]
    with pytest.raises(CalibrationError, match="k3"):
        kalibr_camera_dict(CameraGeometry(**changed))
    with pytest.raises(CalibrationError, match="convention"):
        import_kalibr_chain(chain, camera, offset_convention="t_camera=t_imu+shift", camera_clock_domain="a", imu_clock_domain="b",
                            solver_release="fixture", source_digest="a" * 64)


@pytest.mark.parametrize("task", ["plane", "stereo", "hand_eye", "robot_world", "camera_imu"])
def test_advanced_artifacts_roundtrip_exact_digest_and_corruption(task):
    if task == "plane":
        result = plane_fixture()[0]
    elif task == "stereo":
        left, right, _, pairs = stereo_fixture()
        result = solve_stereo(left, right, pairs, ["8", "9"])
    elif task == "camera_imu":
        result = imu_fixture()[0]
    else:
        samples = robot_fixture()[2]
        result = (solve_hand_eye if task == "hand_eye" else solve_robot_world)(samples, ["10", "11"])
    artifact = advanced_to_dict(result)
    assert advanced_from_dict(json.loads(json.dumps(artifact))) == artifact
    changed = copy.deepcopy(artifact)
    changed["result"]["solver_provenance"] += " changed"
    with pytest.raises(CalibrationError, match="integrity"):
        advanced_from_dict(changed)


def test_worker_load_freezes_input_and_native_result_reopens(tmp_path):
    result, camera, pose, controls, independent = plane_fixture()
    objects = board()[[0, 5, 29, 24]]
    document = {"schema": INPUT_SCHEMA, "version": 1, "task": "plane", "units": "mm", "image_size": [640, 480],
                "camera": asdict(camera), "image_points": camera.project(objects, pose).tolist(), "plane_points_mm": objects[:, :2].tolist(),
                "validation_image_points": independent.tolist(), "validation_plane_points_mm": controls[:, :2].tolist()}
    source = tmp_path / "input.json"
    source.write_text(json.dumps(document))
    load = tmp_path / "load"
    load.mkdir()
    loaded = run_advanced("advanced_load", {"path": str(source)}, load)
    source.write_text("{}")
    solve = tmp_path / "solve"
    solve.mkdir()
    solved = run_advanced("advanced_solve", loaded, solve)
    assert solved["artifact"]["result"]["qualified"]
    exported = tmp_path / "result.json"
    run_advanced("advanced_export", {"artifact": solved["artifact"], "path": str(exported)}, solve)
    reopen = tmp_path / "reopen"
    reopen.mkdir()
    assert run_advanced("advanced_load", {"path": str(exported)}, reopen)["artifact"] == solved["artifact"]


def test_sensor_preparation_yaml_import_verified_package_export_and_clock_units(tmp_path):
    from camera_calibration.application.advanced_sensors import prepare_sensor_package, import_sensor_result, export_sensor_package
    import zipfile
    _, camera, chain, imu, poses = imu_fixture()
    image = tmp_path / "raw.png"
    assert cv2.imwrite(str(image), np.full((480, 640, 3), 100, np.uint8))
    document = {"task": "camera_imu", "units": "mm", "camera": asdict(camera), "imu_samples": imu,
                "frames": [{"timestamp_ns": row["timestamp_ns"], "path": str(image)} for row in poses[:10]],
                "camera_clock_domain": "camera", "imu_clock_domain": "imu", "offset_convention": OFFSET_CONVENTION,
                "initial_timeshift_cam_imu_seconds": 0., "angular_velocity_units": "rad/s", "acceleration_units": "m/s^2",
                "target": {"kind": "checkerboard", "columns": 6, "rows": 5, "square_size": 20., "metric": True},
                "noise_model": {"accelerometer_noise_density": .001, "accelerometer_random_walk": .0001,
                                "gyroscope_noise_density": .001, "gyroscope_random_walk": .0001, "update_rate": 100.}}
    prepare = tmp_path / "prepare"
    prepare.mkdir()
    result = prepare_sensor_package(document, prepare)
    assert result["status"] == "prepared_external_solver_required" and not result["manifest"]["qualified"]
    exported = tmp_path / "exported.zip"
    export_sensor_package({"package_path": result["package_path"], "path": str(exported)})
    with zipfile.ZipFile(exported) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["timestamp_units"] == "ns" and manifest["offset_convention"] == OFFSET_CONVENTION
        assert len(manifest["frames"]) == 10 and "1000000000,0.0,0.4" in archive.read("imu0.csv").decode()
        target = json.loads(archive.read("target.yaml"))
        assert target["rowSpacingMeters"] == .02
    path = tmp_path / "kalibr.yaml"
    path.write_text(json.dumps(chain))
    imported = tmp_path / "imported"
    imported.mkdir()
    result = import_sensor_result({"path": str(path), "camera": asdict(camera), "transform_units": "m",
                                   "offset_convention": OFFSET_CONVENTION, "camera_clock_domain": "camera",
                                   "imu_clock_domain": "imu", "solver_release": "fixture"}, imported)
    assert not result["artifact"]["result"]["qualified"] and Path(result["external_source_path"]).is_file()
    assert Path(result["external_source_path"]).read_bytes() == path.read_bytes()
    path.write_text("cam0: &camera {}\ncam1: *camera\n", encoding="utf-8")
    with pytest.raises(CalibrationError, match="aliases"):
        import_sensor_result({"path": str(path)}, imported)
    document["angular_velocity_units"] = "deg/s"
    rejected = tmp_path / "rejected"
    rejected.mkdir()
    with pytest.raises(CalibrationError, match="units"):
        prepare_sensor_package(document, rejected)


def test_noisy_rig_runs_joint_optimization_and_retains_frozen_holdout():
    cameras, _, views = rig_fixture()
    rng = np.random.default_rng(31)
    noisy = []
    for view in views:
        row = asdict(view)
        for observation in row["observations"].values():
            points = np.asarray(observation["image_points"])
            observation["image_points"] = (points + rng.normal(0, .08, points.shape)).tolist()
        noisy.append(RigView(**row))
    result = solve_rig(cameras, noisy, "a", ["6", "7"])
    assert result["qualified"] and 0.01 < result["training_rms_px"] < .2
    assert result["validation_rms_px"] < .3


def test_vertical_stereo_declares_its_disparity_and_epipolar_axis():
    left, right, _, pairs = stereo_fixture()
    relative = pose_matrix([0., 0., 0., 0., -100., 0.])
    vertical = []
    for index, pair in enumerate(pairs):
        row = asdict(pair)
        row["right_points"] = right.project(board(), relative @ target_pose(index)).tolist()
        vertical.append(StereoPair(**row))
    result = solve_stereo(left, right, vertical, ["8", "9"])
    assert result["qualified"] and result["rectification"]["disparity_axis"] == "y"
    assert max(row["epipolar_rms_px"] for row in result["pairs"]) < .001
