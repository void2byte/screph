"""Bounded Kalibr preparation/import and explicitly configured execution."""
from dataclasses import asdict
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

import cv2
import numpy as np
import yaml

from camera_calibration.domain.profile import canonical_bytes
from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.contracts import CalibrationError, TargetSpec
from vision.calibration.sensors import OFFSET_CONVENTION, import_kalibr_chain, imu_samples_checked, kalibr_camera_dict
from .advanced import advanced_to_dict
from .job_protocol import MAX_IMAGE_BYTES, MAX_JOB_BYTES, read_json, workspace_bytes, workspace_path, write_json


def _yaml_snapshot(path):
    if not path.is_file() or path.stat().st_size > 512_000:
        raise CalibrationError("Kalibr YAML is missing or exceeds 512 KiB")
    with path.open("rb") as stream:
        source = stream.read(512_001)
    if len(source) > 512_000:
        raise CalibrationError("Kalibr YAML exceeds 512 KiB")
    text = source.decode("utf-8")
    if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
        raise CalibrationError("Kalibr YAML aliases are unsupported in the bounded import dialect")
    value = yaml.safe_load(text)
    if not isinstance(value, dict):
        raise CalibrationError("Kalibr YAML must contain a mapping")
    canonical_bytes(value)
    return value, source


def prepare_sensor_package(document, directory):
    from .worker import load_image
    if document.get("task") != "camera_imu" or document.get("units") != "mm":
        raise CalibrationError("Sensor preparation requires explicit metric camera/IMU input")
    camera = CameraGeometry(**document["camera"])
    times, gyro, acceleration, excitation = imu_samples_checked(document["imu_samples"],
        angular_velocity_units=document["angular_velocity_units"], acceleration_units=document["acceleration_units"],
        clock_domain=document["imu_clock_domain"])
    if (not isinstance(document.get("camera_clock_domain"), str) or not document["camera_clock_domain"]
            or document.get("offset_convention") != OFFSET_CONVENTION):
        raise CalibrationError("Sensor preparation requires camera clock and explicit offset direction")
    # Mapping between clocks is an operator declaration; zero is never inferred.
    clock_shift = document.get("initial_timeshift_cam_imu_seconds")
    if type(clock_shift) not in (int, float) or not np.isfinite(clock_shift) or abs(clock_shift) > 10:
        raise CalibrationError("An explicit initial camera-to-IMU clock shift is required")
    frames = document["frames"]
    if not isinstance(frames, list) or not 10 <= len(frames) <= 1000:
        raise CalibrationError("Sensor preparation requires 10 to 1000 camera frames")
    noise = document["noise_model"]
    noise_keys = {"accelerometer_noise_density", "accelerometer_random_walk", "gyroscope_noise_density", "gyroscope_random_walk", "update_rate"}
    if (not isinstance(noise, dict) or set(noise) != noise_keys
            or any(type(value) not in (int, float) or not np.isfinite(value) or value <= 0 for value in noise.values())):
        raise CalibrationError("Kalibr requires declared continuous-time noise densities/random walks and positive Hz update rate")
    observed_rate = 1e9 / float(np.median(np.diff(times)))
    if abs(observed_rate - noise["update_rate"]) > .1 * observed_rate:
        raise CalibrationError("Declared IMU update rate differs from exposure timestamps by more than ten percent")
    target = TargetSpec(**document["target"])
    if target.kind != "checkerboard" or not target.metric:
        raise CalibrationError("Sensor package currently supports a confirmed metric checkerboard")
    package = directory / "kalibr-package"
    package.mkdir(exist_ok=False)
    image_directory = package / "cam0"
    image_directory.mkdir()
    stamps, manifest_frames, total = [], [], workspace_bytes(directory.parent)
    for frame in frames:
        if set(frame) != {"timestamp_ns", "path"} or type(frame["timestamp_ns"]) is not int or not 0 <= frame["timestamp_ns"] < 2**63:
            raise CalibrationError("Sensor frame requires exposure timestamp_ns and raw path")
        stamp = frame["timestamp_ns"]
        if stamps and stamp <= stamps[-1]:
            raise CalibrationError("Camera exposure timestamps must increase strictly")
        shifted = stamp + round(clock_shift * 1e9)
        if not int(times[0]) <= shifted <= int(times[-1]):
            raise CalibrationError("Time-mapped camera frames lie outside the IMU recording")
        image = load_image(frame["path"])
        if (image.shape[1], image.shape[0]) != camera.image_size:
            raise CalibrationError("Sensor camera frame differs from frozen intrinsics")
        ok, encoded = cv2.imencode(".png", image)
        if not ok or encoded.nbytes > MAX_IMAGE_BYTES:
            raise CalibrationError("Cannot encode bounded sensor camera frame")
        total += encoded.nbytes
        if total > MAX_JOB_BYTES // 2:
            raise CalibrationError("Sensor package exceeds bounded session storage")
        relative = f"cam0/{stamp}.png"
        (package / relative).write_bytes(encoded.tobytes())
        manifest_frames.append({"timestamp_ns": stamp, "path": relative, "sha256": hashlib.sha256(encoded).hexdigest()})
        stamps.append(stamp)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["timestamp", "omega_x", "omega_y", "omega_z", "alpha_x", "alpha_y", "alpha_z"])
    for stamp, angular, force in zip(times, gyro, acceleration):
        writer.writerow([int(stamp), *map(float, angular), *map(float, force)])
    (package / "imu0.csv").write_text(stream.getvalue(), encoding="utf-8", newline="")
    camera_yaml = {"cam0": kalibr_camera_dict(camera)}
    imu_yaml = {**noise, "rostopic": "/imu0"}
    target_yaml = {"target_type": "checkerboard", "targetCols": target.columns, "targetRows": target.rows,
                   "rowSpacingMeters": target.square_size / 1000, "colSpacingMeters": target.square_size / 1000}
    for filename, value in (("camchain.yaml", camera_yaml), ("imu.yaml", imu_yaml), ("target.yaml", target_yaml)):
        # JSON is a safe YAML subset and requires no implementation-specific tags.
        write_json(package / filename, value)
    manifest = {"schema": "screph.kalibr-package", "version": 1, "lens_ref": camera.lens_ref,
                "camera_clock_domain": document["camera_clock_domain"], "imu_clock_domain": document["imu_clock_domain"],
                "offset_convention": OFFSET_CONVENTION, "initial_timeshift_cam_imu_seconds": float(clock_shift),
                "timestamp_units": "ns", "angular_velocity_units": "rad/s", "acceleration_units": "m/s^2",
                "transform_units": "m", "noise_model": noise, "target": asdict(target),
                "frames": manifest_frames, "imu_samples": len(times), "excitation_singular_values": excitation,
                "qualified": False, "solver": "external Kalibr; not executed by preparation"}
    manifest["files"] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in package.iterdir() if path.is_file()}
    write_json(package / "manifest.json", manifest)
    archive = workspace_path(directory, "kalibr-package.zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                output.write(path, str(path.relative_to(package)).replace("\\", "/"))
    workspace_bytes(directory.parent)
    return {"package_path": str(archive), "package_directory": str(package), "manifest": manifest,
            "status": "prepared_external_solver_required"}


def import_sensor_result(payload, directory):
    source = Path(payload["path"]).resolve(strict=True)
    chain, source_bytes = _yaml_snapshot(source)
    camera = CameraGeometry(**payload["camera"])
    result = import_kalibr_chain(chain, camera, camera_key=payload.get("camera_key", "cam0"),
                                transform_units=payload["transform_units"], offset_convention=payload["offset_convention"],
                                camera_clock_domain=payload["camera_clock_domain"], imu_clock_domain=payload["imu_clock_domain"],
                                solver_release=payload["solver_release"], source_digest=hashlib.sha256(source_bytes).hexdigest())
    preserved = workspace_path(directory, "external-camchain.yaml")
    preserved.write_bytes(source_bytes)
    artifact = advanced_to_dict(result)
    path = workspace_path(directory, "advanced-result.json")
    write_json(path, artifact)
    return {"result_path": str(path), "artifact": artifact, "external_source_path": str(preserved)}


def execute_sensor_solver(payload, directory):
    """Run only the configured Kalibr entrypoint with fixed file arguments.

    ROS/bag conversion is a separately installed prerequisite. No installer,
    container acquisition, arbitrary command text, or robot command is accepted.
    """
    from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessSubjectRef, ProcessTerminalState
    executable = Path(payload["executable"]).absolute()
    if not executable.is_file() or executable.name not in ("kalibr_calibrate_imu_camera", "kalibr_calibrate_imu_camera.exe"):
        raise CalibrationError("Select an installed kalibr_calibrate_imu_camera executable")
    source_bag = Path(payload["bag_path"]).resolve(strict=True)
    bag_size = source_bag.stat().st_size
    if not source_bag.is_file() or not 0 < bag_size <= MAX_JOB_BYTES // 2:
        raise CalibrationError("Kalibr requires an existing bounded ROS bag")
    if workspace_bytes(directory.parent) + source_bag.stat().st_size > MAX_JOB_BYTES:
        raise CalibrationError("External Kalibr bag exceeds the remaining session budget")
    package = Path(payload["package_directory"]).resolve(strict=True)
    manifest = read_json(package / "manifest.json")
    if manifest.get("schema") != "screph.kalibr-package":
        raise CalibrationError("Select a prepared Screph Kalibr package")
    configs = {}
    for name in ("camchain.yaml", "imu.yaml", "target.yaml"):
        if not (package / name).is_file() or (package / name).stat().st_size > 512_000:
            raise CalibrationError("Kalibr package config exceeds 512 KiB")
        data = (package / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest["files"][name]:
            raise CalibrationError("Kalibr package config integrity mismatch")
        destination = workspace_path(directory, name)
        destination.write_bytes(data)
        configs[name] = str(destination)
    bag = workspace_path(directory, "input.bag")
    digest = hashlib.sha256()
    copied = 0
    with source_bag.open("rb") as source, bag.open("wb") as target:
        while chunk := source.read(1024 * 1024):
            copied += len(chunk)
            if copied > bag_size:
                raise CalibrationError("Kalibr source bag changed while freezing")
            digest.update(chunk)
            target.write(chunk)
    if copied != bag_size:
        raise CalibrationError("Kalibr source bag changed while freezing")
    timeout = payload.get("timeout_seconds", 120.0)
    if type(timeout) not in (int, float) or not 1 <= timeout <= 120:
        raise CalibrationError("External Kalibr timeout must be 1 to 120 seconds")
    subject = "sha256:" + digest.hexdigest()
    spec = ProcessLaunchSpec(launch_id="kalibr-" + digest.hexdigest()[:24], executable=str(executable),
        argv=("--bag", str(bag), "--cam", configs["camchain.yaml"], "--imu", configs["imu.yaml"],
              "--target", configs["target.yaml"], "--dont-show-report"), cwd=str(directory.resolve()),
        subject=ProcessSubjectRef("camera-imu-bag", subject, str(bag), subject, "application/octet-stream"),
        inherited_environment=tuple(key for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH", "PYTHONPATH", "ROS_PACKAGE_PATH", "LD_LIBRARY_PATH") if key in os.environ),
        environment={"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}, timeout_seconds=float(timeout),
        stop_grace_seconds=0.3, stdout_limit_bytes=65536, stderr_limit_bytes=65536)
    process = ControlledProcessHost().start(spec)
    try:
        receipt = process.wait()
    finally:
        final = process.stop("Kalibr execution finished")
        if final.process_tree_cleanup_error:
            raise RuntimeError(final.process_tree_cleanup_error)
    result = {"status": receipt.state.value, "executable": str(executable), "bag_digest": digest.hexdigest(),
              "stdout_tail": receipt.stdout_tail, "stderr_tail": receipt.stderr_tail,
              "solver_release": payload["solver_release"], "qualified": False}
    write_json(workspace_path(directory, "kalibr-execution.json"), result)
    if receipt.state is not ProcessTerminalState.COMPLETED:
        raise CalibrationError("External Kalibr failed/timed out: " + receipt.stderr_tail[-2048:])
    candidates = list(directory.glob("*camchain-imucam.yaml"))
    result["external_result_path"] = str(candidates[0]) if len(candidates) == 1 else ""
    workspace_bytes(directory.parent)
    return result


def export_sensor_package(payload):
    """Read/verify every bounded member before exporting an external package."""
    source = Path(payload["package_path"]).resolve(strict=True)
    destination = Path(payload["path"]).absolute()
    if source == destination.resolve():
        raise CalibrationError("Select a separate export destination")
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_JOB_BYTES:
        raise CalibrationError("Sensor package is missing or exceeds its bound")
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) > 1100 or len({entry.filename for entry in members}) != len(members):
            raise CalibrationError("Sensor package has duplicate or excessive entries")
        if sum(entry.file_size for entry in members) > MAX_JOB_BYTES:
            raise CalibrationError("Sensor package decompressed size exceeds 1 GiB")
        manifest_entry = archive.getinfo("manifest.json")
        if manifest_entry.file_size > 512_000:
            raise CalibrationError("Sensor package manifest exceeds 512 KiB")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("schema") != "screph.kalibr-package" or manifest.get("version") != 1:
            raise CalibrationError("Unsupported sensor package manifest")
        expected = {**manifest["files"], **{row["path"]: row["sha256"] for row in manifest["frames"]}}
        if set(expected) | {"manifest.json"} != {entry.filename for entry in members}:
            raise CalibrationError("Sensor package members differ from its manifest")
        for filename, expected_digest in expected.items():
            if Path(filename).is_absolute() or ".." in Path(filename).parts or "\\" in filename:
                raise CalibrationError("Sensor package contains an unsafe member name")
            digest = hashlib.sha256()
            with archive.open(filename) as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
            if digest.hexdigest() != expected_digest:
                raise CalibrationError("Sensor package member integrity mismatch")
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".", suffix=".tmp", delete=False) as output:
        temporary = Path(output.name)
    digest = hashlib.sha256()
    try:
        with source.open("rb") as reader, temporary.open("wb") as writer:
            while chunk := reader.read(1024 * 1024):
                digest.update(chunk)
                writer.write(chunk)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {"path": str(destination), "digest": digest.hexdigest(), "status": "verified_sensor_package_exported"}
