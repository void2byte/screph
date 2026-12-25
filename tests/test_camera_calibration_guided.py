"""Guided CSV imports reach numerical solves without an expert JSON draft."""
from dataclasses import asdict
import csv
import hashlib
from pathlib import Path

import cv2
import numpy as np
import pytest

from camera_calibration.application.advanced import advanced_to_dict, solve_advanced
from camera_calibration.application.guided_jobs import run_guided_import, _stamp, rig_readiness
from camera_calibration.application.job_protocol import read_json
from vision.calibration.advanced_geometry import inverse, pose_vector
from vision.calibration.contracts import CalibrationError
from tests.test_camera_calibration_advanced import robot_fixture, imu_fixture


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)
    return str(path)


def robot_csvs(root, *, configuration="eye_in_hand", inverted=False, units="mm"):
    x, _, samples = robot_fixture(configuration)
    files = []
    for side, field in (("robot", "T_base_from_gripper"), ("camera", "T_camera_from_target")):
        rows = []
        for sample in samples:
            matrix = np.asarray(getattr(sample, field))
            vector = pose_vector(inverse(matrix) if inverted else matrix)
            if units == "m":
                vector[3:] /= 1000
            rows.append([sample.uid, sample.robot_timestamp_ns, *vector, *( ["validation" if int(sample.uid) >= 10 else "training"] if side == "robot" else [])])
        files.append(write_csv(root / (side + ".csv"), ["sample_id", "timestamp", "rx", "ry", "rz", "tx", "ty", "tz", *(["role"] if side == "robot" else [])], rows))
    return x, {"workflow": "robot", "task": "hand_eye", "configuration": configuration, "robot_path": files[0], "camera_path": files[1],
               "robot_direction": "inverse" if inverted else "forward", "camera_direction": "inverse" if inverted else "forward",
               "translation_units": units, "timestamp_units": "ns", "clock_domain": "mapped-exposure",
               "max_skew_ms": 2., "rotation_tolerance_deg": .1, "translation_tolerance_mm": .1}


@pytest.mark.parametrize("configuration,inverted,units,task", [("eye_in_hand", False, "mm", "hand_eye"), ("eye_to_hand", True, "m", "hand_eye"), ("eye_in_hand", True, "m", "robot_world")])
def test_guided_robot_pairing_direction_units_and_independent_numerical_result(tmp_path, configuration, inverted, units, task):
    x, payload = robot_csvs(tmp_path, configuration=configuration, inverted=inverted, units=units)
    payload["task"] = task
    job = tmp_path / "job"
    job.mkdir()
    imported = run_guided_import(payload, job)
    document = read_json(Path(imported["input_path"]))
    assert imported["summary"] == {"paired": 12, "training": 10, "validation": 2, "unpaired": 0}
    assert document["validation_ids"] == ["10", "11"]
    result = solve_advanced(document)["result"]
    key = "T_gripper_from_camera" if configuration == "eye_in_hand" else "T_base_from_camera"
    assert result["qualified"] and np.allclose(result[key], x, atol=1e-6)
    assert all(Path(source["file"]).exists() and len(source["sha256"]) == 64 for source in document["source_files"])


def test_guided_robot_missing_pair_and_inexact_timestamp_are_visible_blockers(tmp_path):
    _, payload = robot_csvs(tmp_path)
    camera = Path(payload["camera_path"])
    camera.write_text(camera.read_text().replace("11,1110000000", "other,1110000000"), encoding="utf-8")
    job = tmp_path / "job"
    job.mkdir()
    with pytest.raises(CalibrationError, match="Unpaired pose IDs"):
        run_guided_import(payload, job)
    assert _stamp("1.000000001", "s") == 1_000_000_001
    assert _stamp("1770000000123456789", "ns") == 1770000000123456789
    with pytest.raises(CalibrationError, match="nanoseconds"):
        _stamp("1.0000000001", "s")


def test_guided_rig_real_image_manifest_detects_and_solves_baseline(tmp_path):
    from application_test_lab.journeys.camera_calibration_advanced import stereo_pixels
    from vision.calibration.advanced_geometry import CameraGeometry
    left, right, fixture = stereo_pixels(tmp_path / "images")
    cameras = {key: asdict(CameraGeometry("pinhole_brown5", fixture["image_size"], fixture["K"], fixture["D"],
                {"id": key, "revision": 1, "digest": key * 64})) for key in ("a", "b")}
    rows = [[str(index), key, str(folder / f"pair-{index:03d}.png"), "validation" if index >= 8 else "training", ""]
            for index in range(10) for key, folder in (("a", left), ("b", right))]
    manifest = write_csv(tmp_path / "rig.csv", ["view_id", "camera_id", "path", "role", "timestamp"], rows)
    job = tmp_path / "job"
    job.mkdir()
    imported = run_guided_import({"workflow": "rig", "cameras": cameras, "anchor": "a", "manifest_path": manifest,
             "target": fixture["target"], "raw_confirmed": True, "static_verified": True, "static_protocol": "fixed board and cameras per view",
             "clock_domain": "", "timestamp_units": "ns", "max_skew_ms": 2., "validation_tolerance_px": 1.}, job)
    assert imported["summary"]["connected"] and imported["summary"]["edges"][0]["shared_training_views"] == 8
    assert len(imported["document"]["views"]) == 10
    result = solve_advanced(imported["document"])["result"]
    assert result["qualified"]
    assert np.allclose(result["T_camera_from_anchor"]["b"], fixture["T_right_from_left"], atol=1.)
    controls = [row for row in result["view_errors"] if row["held_out"]]
    assert len(controls) == 4 and max(row["rms_px"] for row in controls) < 1


def test_guided_rig_graph_and_per_camera_independent_views_block_disconnection():
    views = [{"uid": str(i), "observations": {"a": {}, "b": {}}} for i in range(6)]
    summary = rig_readiness(views, {"a": None, "b": None, "c": None}, "a", ["4", "5"])
    assert not summary["connected"]
    assert any("Disconnected" in issue for issue in summary["blockers"])
    assert any("Camera c" in issue for issue in summary["blockers"])


def test_changed_frozen_source_is_rejected_before_numerical_solve(tmp_path):
    from camera_calibration.application.advanced_jobs import run_advanced
    from tests.test_camera_calibration_advanced_ui import plane_document
    source = tmp_path / "plane.png"
    assert cv2.imwrite(str(source), np.full((480, 640, 3), 100, np.uint8))
    document = plane_document()
    document["source_image"] = {"timestamp_ns": 0, "path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    assert cv2.imwrite(str(source), np.full((480, 640, 3), 110, np.uint8))
    job = tmp_path / "job"
    job.mkdir()
    with pytest.raises(ValueError, match="integrity mismatch"):
        run_advanced("advanced_solve", {"document": document}, job)


def test_timed_stereo_match_rejects_missing_exposure_and_excessive_skew(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    for index in range(8):
        for folder in (left, right):
            (folder / f"image-{index:02d}.png").write_bytes(b"matching only; no decoding")
    path = write_csv(tmp_path / "exposure.csv", ["pair_id", "left_timestamp", "right_timestamp"],
                     [[f"pair-{i:03d}", 1000000000, 1000000100] for i in range(7)])
    payload = {"workflow": "stereo_match", "left_folder": str(left), "right_folder": str(right), "timing_mode": "timed", "timing_path": path,
               "timestamp_units": "ns", "clock_domain": "sensor", "max_skew_ms": 2}
    job = tmp_path / "job"
    job.mkdir()
    with pytest.raises(CalibrationError, match="missing pairs"):
        run_guided_import(payload, job)
    write_csv(Path(path), ["pair_id", "left_timestamp", "right_timestamp"], [[f"pair-{i:03d}", 1000000000, 1004000000] for i in range(8)])
    with pytest.raises(CalibrationError, match="skew"):
        run_guided_import(payload, job)


def sensor_csvs(root):
    result, camera, chain, imu, poses = imu_fixture()
    imu_path = write_csv(root / "imu.csv", ["timestamp", "omega_x", "omega_y", "omega_z", "accel_x", "accel_y", "accel_z"],
                         [[row["timestamp_ns"], *row["angular_velocity"], *row["acceleration"]] for row in imu])
    pose_path = write_csv(root / "camera-control.csv", ["timestamp", "rx", "ry", "rz", "tx", "ty", "tz"],
                          [[row["timestamp_ns"], *pose_vector(np.asarray(row["T_camera_from_world"]))] for row in poses])
    raw = root / "raw.png"
    assert cv2.imwrite(str(raw), np.full((480, 640, 3), 100, np.uint8))
    frames_path = write_csv(root / "frames.csv", ["timestamp", "path"], [[row["timestamp_ns"], raw.name] for row in poses[:10]])
    return result, camera, chain, imu_path, pose_path, frames_path


def test_guided_sensor_package_and_independent_validation_are_real_typed_inputs(tmp_path):
    from camera_calibration.application.advanced_sensors import prepare_sensor_package
    result, camera, _, imu_path, poses_path, frames_path = sensor_csvs(tmp_path)
    job = tmp_path / "job"
    job.mkdir()
    payload = {"workflow": "imu", "camera": asdict(camera), "frames_path": frames_path, "imu_path": imu_path, "timestamp_units": "ns",
               "camera_clock_domain": "camera", "imu_clock_domain": "imu", "initial_timeshift_cam_imu_seconds": 0.,
               "units_confirmed": True, "raw_confirmed": True, "target": {"kind": "checkerboard", "columns": 6, "rows": 5, "square_size": 20., "metric": True},
               "noise_model": {"accelerometer_noise_density": .002, "accelerometer_random_walk": .0001, "gyroscope_noise_density": .0001, "gyroscope_random_walk": .00001, "update_rate": 100.}}
    imported = run_guided_import(payload, job)
    assert "document" not in imported and not imported["solve_ready"]
    prepare = tmp_path / "prepare"
    prepare.mkdir()
    package = prepare_sensor_package(read_json(Path(imported["input_path"])), prepare)
    assert Path(package["package_path"]).is_file() and package["manifest"]["imu_samples"] == 201
    validation = tmp_path / "validation"
    validation.mkdir()
    imported = run_guided_import({"workflow": "imu_validation", "artifact": advanced_to_dict(result), "camera_path": poses_path,
                "imu_path": imu_path, "timestamp_units": "ns", "translation_units": "mm", "independent_session_id": "new-session",
                "gravity_world_m_s2": [0, 0, -9.80665], "gyro_bias_rad_s": [0, 0, 0], "accel_bias_m_s2": [0, 0, 0],
                "rotation_tolerance_deg": 1., "acceleration_tolerance_m_s2": .5}, validation)
    checked = solve_advanced(read_json(Path(imported["input_path"])))
    assert checked["result"]["qualified"] and checked["result"]["validation"]["independent_session_id"] == "new-session"
