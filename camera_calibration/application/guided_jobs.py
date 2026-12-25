"""Bounded file imports for guided rig, robot and camera/IMU workflows.

This module is called exclusively by the fixed calibration process worker.
CSV is UTF-8 with named columns; poses use Rodrigues rotation vectors, never
guessed Euler conventions. Imported files are preserved with their hashes.
"""
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
import csv
import hashlib
import io
import math
from pathlib import Path
import tempfile

import numpy as np

from vision.calibration.advanced_geometry import CameraGeometry, inverse, pose_matrix
from vision.calibration.contracts import CalibrationError, TargetSpec, checked_text
from vision.calibration.hand_eye import PoseSample
from vision.calibration.rig import RigView
from vision.calibration.sensors import OFFSET_CONVENTION, imu_samples_checked, kalibr_camera_dict
from .advanced import INPUT_SCHEMA, advanced_from_dict
from .job_protocol import MAX_JSON_BYTES, read_json, workspace_bytes, workspace_path, write_json

TEMPLATES = {
    "rig": "view_id,camera_id,path,role,timestamp\nview-01,camera-1,cam1/frame01.png,training,1000000000\nview-01,camera-2,cam2/frame01.png,training,1000000000\n",
    "robot": "sample_id,timestamp,rx,ry,rz,tx,ty,tz,role\npose-01,1000000000,0.1,0.2,0,100,200,300,training\n",
    "camera_pose": "sample_id,timestamp,rx,ry,rz,tx,ty,tz\npose-01,1000000000,0.1,0.2,0,10,20,650\n",
    "frames": "timestamp,path\n1000000000,cam0/frame01.png\n",
    "imu": "timestamp,omega_x,omega_y,omega_z,accel_x,accel_y,accel_z\n1000000000,0.1,0.2,0.3,0,0,9.80665\n",
    "stereo_timing": "pair_id,left_timestamp,right_timestamp\npair-000,1000000000,1000000100\n",
}


def _image_sources(frames):
    hashes = {}
    sources = []
    for frame in frames:
        path = frame["path"]
        if path not in hashes:
            digest = hashlib.sha256()
            with Path(path).open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
            hashes[path] = digest.hexdigest()
        sources.append({**frame, "sha256": hashes[path]})
    return sources


def _csv(path, directory, name, required, *, maximum):
    source = Path(path).resolve(strict=True)
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_JSON_BYTES:
        raise CalibrationError("CSV input must be a nonempty file at most 16 MiB")
    with source.open("rb") as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise CalibrationError("CSV input exceeds 16 MiB")
    preserved = workspace_path(directory, name + ".csv")
    preserved.write_bytes(data)
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    if reader.fieldnames is None or len(set(reader.fieldnames)) != len(reader.fieldnames) or not set(required) <= set(reader.fieldnames):
        raise CalibrationError("CSV requires columns: " + ", ".join(required))
    if len(reader.fieldnames) > 24:
        raise CalibrationError("CSV has more than 24 columns")
    rows = []
    for row in reader:
        if len(rows) >= maximum or None in row or any(value is None for value in row.values()):
            raise CalibrationError("CSV has excessive rows or malformed columns")
        rows.append({key: value.strip() for key, value in row.items()})
    if not rows:
        raise CalibrationError("CSV contains no observations")
    return rows, source.parent, {"file": str(preserved), "sha256": hashlib.sha256(data).hexdigest(), "rows": len(rows)}


def _number(text, label):
    try:
        value = float(text)
    except (TypeError, ValueError) as exc:
        raise CalibrationError(label + " requires a number") from exc
    if not math.isfinite(value):
        raise CalibrationError(label + " requires a finite number")
    return value


def _stamp(text, units):
    if units not in ("ns", "s"):
        raise CalibrationError("Declare timestamp units as integer ns or decimal s")
    try:
        value = Decimal(text) * (1 if units == "ns" else 1_000_000_000)
        if not value.is_finite() or value != value.to_integral_value() or not 0 <= value < 2**63:
            raise ValueError()
        return int(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CalibrationError("Exposure timestamps require exact nonnegative nanoseconds") from exc


def _role(text):
    if text not in ("training", "validation", "excluded"):
        raise CalibrationError("Role must be training, validation or excluded")
    return text


def _pose(row, units, direction):
    if units not in ("mm", "m") or direction not in ("forward", "inverse"):
        raise CalibrationError("Declare pose translation units and transform direction")
    vector = [_number(row[key], key) for key in ("rx", "ry", "rz", "tx", "ty", "tz")]
    if np.linalg.norm(vector[:3]) > 2 * math.pi:
        raise CalibrationError("Rodrigues rotation vector must be in radians, norm at most 2π")
    vector[3:] = [value * (1000 if units == "m" else 1) for value in vector[3:]]
    matrix = pose_matrix(vector)
    return (matrix if direction == "forward" else inverse(matrix)).tolist()


def _base(task, **fields):
    return {"schema": INPUT_SCHEMA, "version": 1, "units": "mm", "task": task, **fields}


def build_robot_input(payload, directory):
    required = ("sample_id", "timestamp", "rx", "ry", "rz", "tx", "ty", "tz")
    robot, _, robot_source = _csv(payload["robot_path"], directory, "robot-poses", (*required, "role"), maximum=200)
    camera, _, camera_source = _csv(payload["camera_path"], directory, "camera-poses", required, maximum=200)
    clock = checked_text(payload["clock_domain"], "mapped robot/image clock")
    units, time_units = payload["translation_units"], payload["timestamp_units"]
    indexed = {}
    for row in camera:
        uid = checked_text(row["sample_id"], "camera pose identity")
        if uid in indexed:
            raise CalibrationError("Duplicate camera pose ID: " + uid)
        indexed[uid] = row
    samples, held, visible, missing, used = [], [], [], [], set()
    for row in robot:
        uid = checked_text(row["sample_id"], "robot pose identity")
        if uid in used:
            raise CalibrationError("Duplicate robot pose ID: " + uid)
        used.add(uid)
        role = _role(row["role"])
        if role == "excluded":
            continue
        other = indexed.get(uid)
        if other is None:
            missing.append(uid)
            continue
        sample = asdict(PoseSample(uid, _pose(row, units, payload["robot_direction"]),
                                 _pose(other, units, payload["camera_direction"]),
                                 _stamp(row["timestamp"], time_units), _stamp(other["timestamp"], time_units), clock))
        skew = abs(sample["robot_timestamp_ns"] - sample["image_timestamp_ns"]) / 1e6
        if skew > payload["max_skew_ms"]:
            raise CalibrationError("Pose " + uid + " exceeds the declared exposure skew limit")
        samples.append(sample)
        if role == "validation":
            held.append(uid)
        visible.append({"uid": uid, "role": role, "detail": f"Δt {skew:.6g} ms"})
    if missing or set(indexed) - used:
        raise CalibrationError("Unpaired pose IDs; robot: " + ", ".join(missing[:12]) + "; camera: " + ", ".join(sorted(set(indexed) - used)[:12]))
    if len(samples) - len(held) < 8 or len(held) < 2:
        raise CalibrationError("Robot calibration needs eight training and two independent matched poses")
    task = payload["task"]
    if task not in ("hand_eye", "robot_world"):
        raise CalibrationError("Unsupported robot workflow")
    options = {"max_skew_ms": payload["max_skew_ms"], "rotation_tolerance_deg": payload["rotation_tolerance_deg"],
               "translation_tolerance_mm": payload["translation_tolerance_mm"]}
    if task == "hand_eye":
        options["configuration"] = payload["configuration"]
    return _base(task, samples=samples, validation_ids=held, options=options,
                 source_files=[robot_source, camera_source]), visible, {"paired": len(samples), "training": len(samples) - len(held), "validation": len(held), "unpaired": 0}


def build_rig_input(payload, directory):
    from vision.calibration import detect_target
    from .worker import load_image
    from .advanced_jobs import _freeze_images
    cameras = {key: CameraGeometry(**value) for key, value in payload["cameras"].items()}
    if not 2 <= len(cameras) <= 12 or payload["anchor"] not in cameras:
        raise CalibrationError("Choose two to twelve cameras and an existing anchor")
    if len({camera.lens_ref["digest"] for camera in cameras.values()}) != len(cameras):
        raise CalibrationError("Rig cameras require distinct exact optical profiles")
    target = TargetSpec(**payload["target"])
    if not target.metric or not payload["raw_confirmed"]:
        raise CalibrationError("Confirm physical target dimensions and raw camera rasters")
    static = payload["static_verified"]
    protocol = checked_text(payload["static_protocol"], "rig static protocol", empty=not static)
    clock = checked_text(payload["clock_domain"], "rig clock", empty=static)
    rows, root, source = _csv(payload["manifest_path"], directory, "rig-manifest", ("view_id", "camera_id", "path", "role"), maximum=480)
    grouped, roles, paths = {}, {}, []
    for row in rows:
        uid, camera_id = checked_text(row["view_id"], "rig view ID"), row["camera_id"]
        if camera_id not in cameras:
            raise CalibrationError("Unknown rig camera ID: " + camera_id)
        role = _role(row["role"])
        if uid in roles and roles[uid] != role:
            raise CalibrationError("Every image of a rig view must have the same role")
        roles[uid] = role
        if role == "excluded":
            continue
        if len(grouped) >= 40 and uid not in grouped:
            raise CalibrationError("Rig import exceeds forty views")
        view = grouped.setdefault(uid, {})
        if camera_id in view:
            raise CalibrationError("Duplicate camera image in rig view " + uid)
        stamp = _stamp(row.get("timestamp", ""), payload["timestamp_units"]) if row.get("timestamp") else None
        if not static and stamp is None:
            raise CalibrationError("Moving rig views require exposure timestamps for every image")
        path = Path(row["path"])
        record = {"path": str((path if path.is_absolute() else root / path).resolve(strict=True)), "timestamp_ns": stamp}
        paths.append(record)
        view[camera_id] = record
    _freeze_images({"frames": paths}, directory)
    views, visible, held = [], [], []
    for uid, images in grouped.items():
        if len(images) < 2:
            raise CalibrationError("Rig view " + uid + " has fewer than two camera images")
        detected = {}
        for key, record in images.items():
            image = load_image(record["path"])
            if (image.shape[1], image.shape[0]) != cameras[key].image_size:
                raise CalibrationError("Raw raster differs from lens profile in " + uid + "/" + key)
            observation = detect_target(image, target, uid + "/" + key).observation
            if observation is None:
                raise CalibrationError("Target detection failed in " + uid + "/" + key)
            detected[key] = dict(zip(observation.object_points, observation.image_points))
        common = sorted(set.intersection(*(set(points) for points in detected.values())))
        if len(common) < 6:
            raise CalibrationError("Rig view " + uid + " has fewer than six common target points")
        view = RigView(uid, common, {key: {"image_points": [detected[key][point] for point in common],
                                        "timestamp_ns": record["timestamp_ns"]} for key, record in images.items()}, clock, static, protocol)
        timing = view.timing(payload["max_skew_ms"])
        views.append(asdict(view))
        if roles[uid] == "validation":
            held.append(uid)
        visible.append({"uid": uid, "role": roles[uid], "detail": ", ".join(images) + f" · {len(common)} points · " + ("static" if static else f"Δt {timing['skew_ms']:.6g} ms")})
    summary = rig_readiness(views, cameras, payload["anchor"], held)
    if summary["blockers"]:
        raise CalibrationError("; ".join(summary["blockers"]))
    return _base("rig", cameras={key: asdict(value) for key, value in cameras.items()}, views=views, anchor=payload["anchor"], validation_ids=held,
                 options={"max_skew_ms": payload["max_skew_ms"], "validation_tolerance_px": payload["validation_tolerance_px"]},
                 source_files=[source], source_images=_image_sources(paths)), visible, summary


def rig_readiness(views, cameras, anchor, held):
    from itertools import combinations
    train = [view for view in views if view["uid"] not in held]
    edges = []
    reached = {anchor}
    for first, second in combinations(cameras, 2):
        count = sum(first in view["observations"] and second in view["observations"] for view in train)
        edges.append({"from": first, "to": second, "shared_training_views": count})
    while True:
        old = len(reached)
        for edge in edges:
            if edge["shared_training_views"] >= 3 and {edge["from"], edge["to"]} & reached:
                reached.update((edge["from"], edge["to"]))
        if old == len(reached):
            break
    blockers = []
    if len(train) < 4 or len(held) < 2:
        blockers.append("Rig needs four training and two independent views")
    if set(cameras) - reached:
        blockers.append("Disconnected training graph: " + ", ".join(sorted(set(cameras) - reached)))
    for key in cameras:
        if sum(view["uid"] in held and key in view["observations"] for view in views) < 2:
            blockers.append("Camera " + key + " needs two independent views")
    return {"training": len(train), "validation": len(held), "edges": edges, "blockers": blockers, "connected": not bool(set(cameras) - reached)}


def _imu_rows(path, directory, time_units, clock):
    rows, _, source = _csv(path, directory, "imu-samples", ("timestamp", "omega_x", "omega_y", "omega_z", "accel_x", "accel_y", "accel_z"), maximum=100_000)
    samples = [{"timestamp_ns": _stamp(row["timestamp"], time_units),
                "angular_velocity": [_number(row[key], key) for key in ("omega_x", "omega_y", "omega_z")],
                "acceleration": [_number(row[key], key) for key in ("accel_x", "accel_y", "accel_z")]} for row in rows]
    imu_samples_checked(samples, angular_velocity_units="rad/s", acceleration_units="m/s^2", clock_domain=clock)
    return samples, source


def build_imu_input(payload, directory):
    from .advanced_jobs import _freeze_images
    camera = CameraGeometry(**payload["camera"])
    kalibr_camera_dict(camera)
    for key in ("camera_clock_domain", "imu_clock_domain"):
        checked_text(payload[key], key)
    if not payload["units_confirmed"] or not payload["raw_confirmed"]:
        raise CalibrationError("Confirm raw rasters, rad/s gyroscope and m/s² specific force")
    target = TargetSpec(**payload["target"])
    if target.kind != "checkerboard" or not target.metric:
        raise CalibrationError("Kalibr preparation requires a physically measured checkerboard")
    rows, root, source = _csv(payload["frames_path"], directory, "camera-frames", ("timestamp", "path"), maximum=1000)
    if len(rows) < 10:
        raise CalibrationError("Sensor package needs at least ten camera frames")
    frames = []
    for row in rows:
        path = Path(row["path"])
        frames.append({"timestamp_ns": _stamp(row["timestamp"], payload["timestamp_units"]),
                       "path": str((path if path.is_absolute() else root / path).resolve(strict=True))})
    if any(b["timestamp_ns"] <= a["timestamp_ns"] for a, b in zip(frames, frames[1:])):
        raise CalibrationError("Camera frame exposure timestamps must increase strictly")
    samples, imu_source = _imu_rows(payload["imu_path"], directory, payload["timestamp_units"], payload["imu_clock_domain"])
    shift = payload["initial_timeshift_cam_imu_seconds"]
    if type(shift) not in (float, int) or not math.isfinite(shift) or abs(shift) > 10:
        raise CalibrationError("Declare initial camera-to-IMU clock shift within ±10 seconds")
    if any(not samples[0]["timestamp_ns"] <= row["timestamp_ns"] + round(shift * 1e9) <= samples[-1]["timestamp_ns"] for row in frames):
        raise CalibrationError("Time-mapped camera frames lie outside IMU recording")
    noise = payload["noise_model"]
    if set(noise) != {"accelerometer_noise_density", "accelerometer_random_walk", "gyroscope_noise_density", "gyroscope_random_walk", "update_rate"} or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in noise.values()):
        raise CalibrationError("Declare positive continuous-time IMU noise densities, random walks and rate")
    rate = 1e9 / float(np.median(np.diff([row["timestamp_ns"] for row in samples])))
    if abs(noise["update_rate"] - rate) > .1 * rate:
        raise CalibrationError("IMU rate differs from timestamps by more than ten percent")
    _freeze_images({"frames": frames}, directory)
    document = _base("camera_imu", camera=asdict(camera), frames=frames, imu_samples=samples,
                     camera_clock_domain=payload["camera_clock_domain"], imu_clock_domain=payload["imu_clock_domain"],
                     angular_velocity_units="rad/s", acceleration_units="m/s^2", offset_convention=OFFSET_CONVENTION,
                     initial_timeshift_cam_imu_seconds=float(shift), noise_model=noise, target=asdict(target), source_files=[source, imu_source], source_images=_image_sources(frames))
    visible = [{"uid": str(row["timestamp_ns"]), "role": "training", "detail": Path(row["path"]).name} for row in frames]
    return document, visible, {"frames": len(frames), "imu_samples": len(samples), "observed_rate_hz": rate,
                               "duration_seconds": (samples[-1]["timestamp_ns"] - samples[0]["timestamp_ns"]) / 1e9}


def build_imu_validation(payload, directory):
    artifact = advanced_from_dict(payload["artifact"])
    if artifact["task"] != "camera_imu":
        raise CalibrationError("Import a camera/IMU result before independent validation")
    result = artifact["result"]
    session = checked_text(payload["independent_session_id"], "independent validation session")
    rows, _, source = _csv(payload["camera_path"], directory, "independent-camera-poses", ("timestamp", "rx", "ry", "rz", "tx", "ty", "tz"), maximum=2000)
    poses = [{"timestamp_ns": _stamp(row["timestamp"], payload["timestamp_units"]),
              "T_camera_from_world": _pose(row, payload["translation_units"], "forward")} for row in rows]
    samples, imu_source = _imu_rows(payload["imu_path"], directory, payload["timestamp_units"], result["imu_clock_domain"])
    document = _base("camera_imu", imported_result=result, camera_poses=poses, imu_samples=samples,
                     options={"independent_session_id": session, "gravity_world_m_s2": payload["gravity_world_m_s2"],
                              "gyro_bias_rad_s": payload["gyro_bias_rad_s"], "accel_bias_m_s2": payload["accel_bias_m_s2"],
                              "rotation_tolerance_deg": payload["rotation_tolerance_deg"], "acceleration_tolerance_m_s2": payload["acceleration_tolerance_m_s2"]},
                     source_files=[source, imu_source])
    return document, [], {"independent_poses": len(poses), "imu_samples": len(samples), "independent_session_id": session}


def run_guided_import(payload, directory):
    directory = Path(directory)
    workflow = payload["workflow"]
    if workflow == "plane_image":
        from .advanced_jobs import _freeze_images
        from .worker import load_image
        import cv2
        frame = {"timestamp_ns": 0, "path": payload["path"]}
        _freeze_images({"frames": [frame]}, directory)
        image = load_image(frame["path"])
        height, width = image.shape[:2]
        scale = min(1., 960 / width, 720 / height)
        image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
        preview = workspace_path(directory, "plane-preview.png")
        if not cv2.imwrite(str(preview), image):
            raise CalibrationError("Cannot create bounded plane preview")
        return {"guided_workflow": workflow, "preview_path": str(preview), "image_size": [width, height],
                "source_path": frame["path"], "source_sha256": _image_sources([frame])[0]["sha256"]}
    if workflow == "stereo_match":
        def files(folder):
            root = Path(folder).resolve(strict=True)
            if not root.is_dir():
                raise CalibrationError("Stereo source must be a directory")
            found = {}
            for index, path in enumerate(root.iterdir()):
                if index >= 10000:
                    raise CalibrationError("Stereo source directory exceeds 10000 entries")
                if path.is_file() and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
                    key = path.name.casefold()
                    if key in found:
                        raise CalibrationError("Ambiguous case-insensitive stereo image filename")
                    found[key] = str(path)
            return found
        left, right = files(payload["left_folder"]), files(payload["right_folder"])
        common = sorted(set(left) & set(right))
        if not 8 <= len(common) <= 100:
            raise CalibrationError("Stereo requires 8 to 100 matched filenames")
        mode = payload.get("timing_mode", "static")
        if mode not in ("static", "timed"):
            raise CalibrationError("Select static or exposure-timed stereo")
        timing = {}
        timing_source = None
        if mode == "timed" and payload.get("timing_path"):
            clock = checked_text(payload["clock_domain"], "shared stereo exposure clock")
            rows, _, timing_source = _csv(payload["timing_path"], directory, "stereo-exposure-times", ("pair_id", "left_timestamp", "right_timestamp"), maximum=100)
            expected = {f"pair-{index:03d}" for index in range(len(common))}
            for row in rows:
                uid = row["pair_id"]
                if uid not in expected or uid in timing:
                    raise CalibrationError("Unknown or duplicate stereo timing pair_id: " + uid)
                first, second = _stamp(row["left_timestamp"], payload["timestamp_units"]), _stamp(row["right_timestamp"], payload["timestamp_units"])
                if abs(first - second) / 1e6 > payload["max_skew_ms"]:
                    raise CalibrationError("Stereo pair " + uid + " exceeds the declared exposure skew")
                timing[uid] = {"left_timestamp_ns": first, "right_timestamp_ns": second, "clock_domain": clock}
            if set(timing) != expected:
                raise CalibrationError("Stereo exposure CSV is missing pairs: " + ", ".join(sorted(expected - set(timing))[:12]))
        original_pairs = [[left[key], right[key]] for key in common]
        # Pair names, exposure times and source bytes are one frozen selection.
        # Subsequent solve never silently reads a replaced original image.
        from .advanced_jobs import _freeze_images
        frozen = {"pairs": [{"left_image_path": first, "right_image_path": second} for first, second in original_pairs]}
        _freeze_images(frozen, directory)
        frozen_pairs = [[row["left_image_path"], row["right_image_path"]] for row in frozen["pairs"]]
        sources = _image_sources([{"timestamp_ns": 0, "path": path, "pair_id": f"pair-{index:03d}"}
                                  for index, pair in enumerate(frozen_pairs) for path in pair])
        return {"guided_workflow": workflow, "pairs": frozen_pairs, "original_pairs": original_pairs, "source_images": sources,
                "left_folder": payload["left_folder"], "right_folder": payload["right_folder"],
                "missing_left": len(set(right) - set(left)), "missing_right": len(set(left) - set(right)),
                "timing_mode": mode, "timing_rows": timing, "timing_ready": mode == "static" or bool(timing), "timing_source": timing_source}
    if workflow == "template":
        template = TEMPLATES.get(payload["template_kind"])
        if template is None:
            raise CalibrationError("Unknown guided CSV template")
        if payload["template_kind"] == "stereo_timing" and payload.get("pair_ids"):
            ids = payload["pair_ids"]
            if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or ids != [f"pair-{index:03d}" for index in range(len(ids))]:
                raise CalibrationError("Stereo timing template requires visible sequential pair IDs")
            stream = io.StringIO(newline="")
            writer = csv.writer(stream)
            writer.writerow(["pair_id", "left_timestamp", "right_timestamp"])
            writer.writerows([[uid, "", ""] for uid in ids])
            template = stream.getvalue()
        path = Path(payload["path"]).absolute()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(template)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return {"guided_workflow": "template", "path": str(path)}
    builders = {"rig": build_rig_input, "robot": build_robot_input, "imu": build_imu_input, "imu_validation": build_imu_validation}
    if workflow not in builders:
        raise CalibrationError("Unsupported guided calibration workflow")
    document, rows, summary = builders[workflow](payload, directory)
    path = workspace_path(directory, "guided-input.json")
    write_json(path, document)
    workspace_bytes(directory.parent)
    result = {"guided_workflow": workflow, "input_path": str(path), "task": document["task"],
              "solve_ready": workflow != "imu", "rows": rows, "summary": summary}
    # Large sensor streams stay in the frozen worker file, not a Qt model.
    if workflow in ("rig", "robot"):
        result["document"] = document
    return result
