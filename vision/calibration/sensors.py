"""Camera/IMU input and independent dynamics validation for external Kalibr."""
import math
import re

import cv2
import numpy as np

from .advanced_geometry import CameraGeometry, inverse, matrix4
from .contracts import CalibrationError, checked_text, finite_tuple

OFFSET_CONVENTION = "t_imu_seconds = t_camera_seconds + timeshift_cam_imu"


def imu_samples_checked(rows, *, angular_velocity_units, acceleration_units, clock_domain):
    if angular_velocity_units != "rad/s" or acceleration_units != "m/s^2":
        raise CalibrationError("IMU streams require explicit rad/s and m/s^2 units")
    checked_text(clock_domain, "IMU clock domain")
    if not isinstance(rows, (list, tuple)) or not 20 <= len(rows) <= 200_000:
        raise CalibrationError("IMU stream requires 20 to 200000 samples")
    timestamps, gyro, acceleration = [], [], []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"timestamp_ns", "angular_velocity", "acceleration"}:
            raise CalibrationError("IMU sample fields must be timestamp_ns, angular_velocity, acceleration")
        stamp = row["timestamp_ns"]
        if type(stamp) is not int or not 0 <= stamp < 2**63:
            raise CalibrationError("IMU timestamp requires integer nanoseconds")
        timestamps.append(stamp)
        gyro.append(finite_tuple(row["angular_velocity"], (3,), "angular velocity"))
        acceleration.append(finite_tuple(row["acceleration"], (3,), "acceleration"))
    times = np.asarray(timestamps, dtype=np.int64)
    if (np.diff(times) <= 0).any():
        raise CalibrationError("IMU exposure times must increase strictly")
    duration = float((times[-1] - times[0]) / 1e9)
    if duration < 1 or duration > 3600:
        raise CalibrationError("IMU recording must span 1 to 3600 seconds")
    gyro, acceleration = np.asarray(gyro), np.asarray(acceleration)
    if (np.abs(gyro) > 1000).any() or (np.abs(acceleration) > 100_000).any():
        raise CalibrationError("IMU stream exceeds physical input bounds")
    excitation = np.linalg.svd(gyro - gyro.mean(axis=0), compute_uv=False)
    if excitation[-1] < 0.01 * max(excitation[0], 1) or np.max(np.ptp(gyro, axis=0)) < 0.1:
        raise CalibrationError("IMU rotation excitation must vary on all three axes")
    return times, gyro, acceleration, excitation.tolist()


def kalibr_camera_dict(camera, *, rostopic="/cam0/image_raw"):
    """Export only losslessly representable models; radtan4 has no Brown k3."""
    if not isinstance(camera, CameraGeometry):
        raise CalibrationError("Kalibr export requires exact lens geometry")
    if camera.model == "pinhole_brown5":
        if abs(camera.D[4]) > 1e-12:
            raise CalibrationError("Kalibr radtan4 cannot losslessly represent nonzero Brown k3")
        distortion_model, coefficients = "radtan", list(camera.D[:4])
    else:
        distortion_model, coefficients = "equidistant", list(camera.D)
    return {"camera_model": "pinhole", "intrinsics": [camera.K[0][0], camera.K[1][1], camera.K[0][2], camera.K[1][2]],
            "distortion_model": distortion_model, "distortion_coeffs": coefficients,
            "resolution": list(camera.image_size), "rostopic": rostopic}


def import_kalibr_chain(chain, camera, *, camera_key="cam0", transform_units="m",
                        offset_convention=OFFSET_CONVENTION, camera_clock_domain, imu_clock_domain,
                        solver_release, source_digest):
    if transform_units != "m" or offset_convention != OFFSET_CONVENTION:
        raise CalibrationError("Kalibr import requires metres and the declared camera-to-IMU offset convention")
    checked_text(camera_clock_domain, "camera clock domain")
    checked_text(imu_clock_domain, "IMU clock domain")
    checked_text(solver_release, "external solver release")
    checked_text(source_digest, "external result digest")
    if not re.fullmatch("[0-9a-f]{64}", source_digest):
        raise CalibrationError("External sensor result requires a SHA-256 digest")
    if not isinstance(chain, dict) or camera_key not in chain or len(chain) > 12:
        raise CalibrationError("Kalibr chain has no requested camera")
    row = chain[camera_key]
    expected = kalibr_camera_dict(camera)
    for key in ("camera_model", "distortion_model", "resolution"):
        if row.get(key) != expected[key]:
            raise CalibrationError("Kalibr lens model/resolution differs from the exact optical profile")
    for key in ("intrinsics", "distortion_coeffs"):
        values = np.asarray(finite_tuple(row.get(key), (4,), "Kalibr " + key))
        if not np.allclose(values, expected[key], atol=1e-7, rtol=1e-7):
            raise CalibrationError("Kalibr changed frozen camera intrinsics; import as a new optical version first")
    transform = matrix4(row.get("T_cam_imu"), "Kalibr T_camera_from_imu")
    transform[:3, 3] *= 1000
    shift = row.get("timeshift_cam_imu")
    if type(shift) not in (float, int) or not math.isfinite(shift) or abs(shift) > 10:
        raise CalibrationError("Invalid or excessive Kalibr time offset seconds")
    return {"task": "camera_imu", "units": "mm", "T_camera_from_imu": transform.tolist(),
            "timeshift_cam_imu_seconds": float(shift), "offset_convention": OFFSET_CONVENTION,
            "camera_clock_domain": camera_clock_domain, "imu_clock_domain": imu_clock_domain,
            "angular_velocity_units": "rad/s", "acceleration_units": "m/s^2", "lens_ref": camera.lens_ref,
            "solver_provenance": "External Kalibr " + solver_release, "external_source_digest": source_digest,
            "qualified": False, "warnings": ["External solve imported; independent dynamics validation is required"]}


def validate_camera_imu(result, camera_poses, imu_rows, *, gravity_world_m_s2=(0.0, 0.0, -9.80665),
                        gyro_bias_rad_s=(0.0, 0.0, 0.0), accel_bias_m_s2=(0.0, 0.0, 0.0),
                        rotation_tolerance_deg=1.0, acceleration_tolerance_m_s2=0.5,
                        independent_session_id):
    """Compare integrated gyro and metric pose acceleration on a new session.

    Pose stream directions are camera-from-world, translations millimetres;
    gyro is body angular velocity and acceleration is measured specific force.
    Biases/gravity are supplied constants, never fitted to validation data.
    """
    if result.get("task") != "camera_imu" or result.get("offset_convention") != OFFSET_CONVENTION:
        raise CalibrationError("Expected declared camera/IMU transform and time convention")
    checked_text(independent_session_id, "independent sensor validation session")
    for tolerance in (rotation_tolerance_deg, acceleration_tolerance_m_s2):
        if type(tolerance) not in (float, int) or not math.isfinite(tolerance) or tolerance <= 0:
            raise CalibrationError("Sensor validation tolerances must be positive")
    times, gyro, acceleration, excitation = imu_samples_checked(imu_rows, angular_velocity_units="rad/s",
                                                               acceleration_units="m/s^2", clock_domain=result["imu_clock_domain"])
    if not isinstance(camera_poses, (list, tuple)) or not 5 <= len(camera_poses) <= 2000:
        raise CalibrationError("Sensor validation requires 5 to 2000 independent camera poses")
    pose_times, poses = [], []
    for row in camera_poses:
        if (not isinstance(row, dict) or set(row) != {"timestamp_ns", "T_camera_from_world"}
                or type(row["timestamp_ns"]) is not int or not 0 <= row["timestamp_ns"] < 2**63):
            raise CalibrationError("Camera controls require timestamp_ns and T_camera_from_world in millimetres")
        pose_times.append(row["timestamp_ns"])
        poses.append(matrix4(row["T_camera_from_world"], "camera-from-world control pose"))
    if any(b <= a for a, b in zip(pose_times, pose_times[1:])):
        raise CalibrationError("Independent camera pose times must increase")
    origin = int(times[0])
    imu_t = (times - origin) / 1e9
    cam_t = np.asarray([(stamp - origin) / 1e9 + result["timeshift_cam_imu_seconds"] for stamp in pose_times])
    if cam_t[0] < imu_t[0] or cam_t[-1] > imu_t[-1]:
        raise CalibrationError("Time-shifted camera controls lie outside the IMU recording")
    transform = matrix4(result["T_camera_from_imu"], "camera-from-IMU")
    rotation = transform[:3, :3]
    gyro = gyro - finite_tuple(gyro_bias_rad_s, (3,), "gyro bias")
    acceleration = acceleration - finite_tuple(accel_bias_m_s2, (3,), "accelerometer bias")
    gravity = np.asarray(finite_tuple(gravity_world_m_s2, (3,), "world gravity"))
    if not 8 <= np.linalg.norm(gravity) <= 12:
        raise CalibrationError("Gravity must declare physical m/s^2 in the world frame")
    errors = []
    for index in range(len(poses) - 1):
        begin, end = cam_t[index:index + 2]
        knots = np.r_[begin, imu_t[(imu_t > begin) & (imu_t < end)], end]
        rates = np.column_stack([np.interp(knots, imu_t, gyro[:, axis]) for axis in range(3)])
        integrated = np.eye(3)
        for tick in range(len(knots) - 1):
            angular_step = (rates[tick] + rates[tick + 1]) * 0.5 * (knots[tick + 1] - knots[tick])
            integrated = integrated @ cv2.Rodrigues(angular_step)[0]
        observed = (poses[index] @ inverse(poses[index + 1]))[:3, :3]
        predicted = rotation @ integrated @ rotation.T
        errors.append(float(np.linalg.norm(cv2.Rodrigues(predicted.T @ observed)[0]) * 180 / np.pi))
    world_from_imu = [inverse(pose) @ transform for pose in poses]
    positions = np.asarray([pose[:3, 3] / 1000 for pose in world_from_imu])
    acceleration_errors = []
    for index in range(1, len(poses) - 1):
        dt0, dt1 = cam_t[index] - cam_t[index - 1], cam_t[index + 1] - cam_t[index]
        world_acceleration = 2 * ((positions[index + 1] - positions[index]) / dt1
                                  - (positions[index] - positions[index - 1]) / dt0) / (dt0 + dt1)
        predicted = world_from_imu[index][:3, :3].T @ (world_acceleration - gravity)
        measured = np.asarray([np.interp(cam_t[index], imu_t, acceleration[:, axis]) for axis in range(3)])
        acceleration_errors.append(float(np.linalg.norm(predicted - measured)))
    report = {"independent_session_id": independent_session_id, "rotation_errors_deg": errors,
              "acceleration_errors_m_s2": acceleration_errors, "rotation_tolerance_deg": float(rotation_tolerance_deg),
              "acceleration_tolerance_m_s2": float(acceleration_tolerance_m_s2), "excitation_singular_values": excitation,
              "gravity_world_m_s2": gravity.tolist(), "gyro_bias_rad_s": list(gyro_bias_rad_s),
              "accel_bias_m_s2": list(accel_bias_m_s2)}
    return {**result, "validation": report,
            "qualified": max(errors) <= rotation_tolerance_deg and max(acceleration_errors) <= acceleration_tolerance_m_s2,
            "warnings": ["Validation uses metric external poses; noise/covariance and rolling shutter remain external solver assumptions"]}
