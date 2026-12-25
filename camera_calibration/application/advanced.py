"""Finite advanced calibration operations and integrity-checked result artifacts."""
import hashlib
import json
import re
from uuid import UUID, uuid4

import numpy as np

from camera_calibration.domain.profile import canonical_bytes
from vision.calibration.advanced_geometry import CameraGeometry, matrix4
from vision.calibration.contracts import CalibrationError, TargetSpec, finite_tuple, image_size_checked
from vision.calibration.plane import estimate_camera_pose, solve_plane
from vision.calibration.stereo import StereoPair, solve_stereo
from vision.calibration.rig import RigView, solve_rig
from vision.calibration.hand_eye import PoseSample, solve_hand_eye, solve_robot_world

ADVANCED_SCHEMA = "screph.camera-calibration-advanced"
INPUT_SCHEMA = "screph.camera-calibration-advanced-input"
TASKS = ("plane", "camera_pose", "stereo", "rig", "hand_eye", "robot_world", "camera_imu")


def _ref(value):
    if (not isinstance(value, dict) or set(value) != {"id", "revision", "digest"}
            or not isinstance(value["id"], str) or not value["id"]
            or type(value["revision"]) is not int or value["revision"] < 1
            or not isinstance(value["digest"], str) or not re.fullmatch("[0-9a-f]{64}", value["digest"])):
        raise CalibrationError("Invalid exact optical reference")


def validate_advanced_result(result):
    if not isinstance(result, dict) or result.get("task") not in TASKS or result.get("units") != "mm":
        raise CalibrationError("Unsupported advanced calibration result")
    if type(result.get("qualified")) is not bool or not isinstance(result.get("solver_provenance"), str):
        raise CalibrationError("Advanced result requires qualification and solver provenance")
    raw = canonical_bytes(result)
    if len(raw) > 8 * 1024 * 1024:
        raise CalibrationError("Advanced result exceeds 8 MiB")
    task = result["task"]
    if task == "plane":
        image_size_checked(result["image_size"])
        matrix = np.asarray(finite_tuple(result["H_plane_from_corrected_px"], (3, 3), "plane homography"))
        if np.linalg.cond(matrix) > 1e12:
            raise CalibrationError("Degenerate persisted plane homography")
        hull = result["working_polygon_corrected_px"]
        finite_tuple(hull, (len(hull), 2), "plane working polygon")
        if not 3 <= len(hull) <= 4096:
            raise CalibrationError("Invalid plane working polygon")
        physical_hull = result["working_polygon_plane_mm"]
        if not 3 <= len(physical_hull) <= 4096:
            raise CalibrationError("Invalid metric plane working polygon")
        finite_tuple(physical_hull, (len(physical_hull), 2), "metric plane working polygon")
        heights = finite_tuple(result["height_range_mm"], (2,), "plane height envelope")
        if not heights[0] <= 0 <= heights[1]:
            raise CalibrationError("Invalid plane height envelope")
        if result.get("lens") is not None:
            CameraGeometry(**result["lens"])
            matrix4(result["T_camera_from_plane"], "metric plane pose")
        elif heights != (0, 0):
            raise CalibrationError("Known-height plane requires an exact lens and plane pose")
        if result["qualified"] != (result["validation_max_mm"] <= result["validation_tolerance_mm"]):
            raise CalibrationError("Plane qualification does not match independent validation")
    elif task == "camera_pose":
        _ref(result["lens_ref"])
        candidates = result["candidates"]
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= 2:
            raise CalibrationError("Invalid planar pose candidates")
        for candidate in candidates:
            matrix4(candidate["T_camera_from_reference"])
        if result["qualified"] == result["ambiguous"]:
            raise CalibrationError("Ambiguous planar pose cannot be qualified")
    elif task == "stereo":
        matrix4(result["T_right_from_left"])
        _ref(result["left_lens_ref"])
        _ref(result["right_lens_ref"])
        image_size_checked(result["image_size"])
        rect = result["rectification"]
        for key, shape in (("R_left", (3, 3)), ("R_right", (3, 3)), ("P_left", (3, 4)), ("P_right", (3, 4)), ("Q", (4, 4))):
            finite_tuple(rect[key], shape, "stereo " + key)
        controls = [row for row in result["pairs"] if row["held_out"]]
        passed = all(row["cross_reprojection_rms_px"] <= result["validation_tolerance_px"]
                     and row["epipolar_rms_px"] <= result["validation_tolerance_px"]
                     and row["dimension_rms_mm"] <= result["dimension_tolerance_mm"] for row in controls)
        if len(controls) < 2 or result["qualified"] != passed:
            raise CalibrationError("Stereo qualification requires independent pairs")
    elif task == "rig":
        poses, refs = result["T_camera_from_anchor"], result["lens_refs"]
        if not isinstance(poses, dict) or not 2 <= len(poses) <= 12 or set(poses) != set(refs) or result["anchor"] not in poses:
            raise CalibrationError("Invalid persisted rig composition")
        for key, pose in poses.items():
            matrix4(pose)
            _ref(refs[key])
        if not np.allclose(poses[result["anchor"]], np.eye(4), atol=1e-8):
            raise CalibrationError("Rig anchor must fix gauge to identity")
        controls = [row for row in result["view_errors"] if row["held_out"]]
        if len(controls) < 2 or result["qualified"] != all(row["rms_px"] <= result["validation_tolerance_px"] for row in controls):
            raise CalibrationError("Rig qualification requires independent views")
    elif task in ("hand_eye", "robot_world"):
        keys = [key for key in result if key.startswith("T_")]
        if len(keys) != 2:
            raise CalibrationError("Robot result requires both closed-chain transforms")
        for key in keys:
            matrix4(result[key], key)
        controls = [row for row in result["closure_errors"] if row["held_out"]]
        passed = all(row["rotation_deg"] <= result["rotation_tolerance_deg"] and row["translation_mm"] <= result["translation_tolerance_mm"] for row in controls)
        if len(controls) < 2 or result["qualified"] != passed:
            raise CalibrationError("Robot qualification requires independent closure controls")
    elif task == "camera_imu":
        from vision.calibration.sensors import OFFSET_CONVENTION
        matrix4(result["T_camera_from_imu"])
        _ref(result["lens_ref"])
        if result["offset_convention"] != OFFSET_CONVENTION or abs(result["timeshift_cam_imu_seconds"]) > 10:
            raise CalibrationError("Invalid persisted sensor clock convention")
        if result["qualified"]:
            validation = result["validation"]
            if (len(validation["rotation_errors_deg"]) < 4 or len(validation["acceleration_errors_m_s2"]) < 3
                    or max(validation["rotation_errors_deg"]) > validation["rotation_tolerance_deg"]
                    or max(validation["acceleration_errors_m_s2"]) > validation["acceleration_tolerance_m_s2"]):
                raise CalibrationError("Sensor qualification requires independent dynamics validation")
    return json.loads(raw)


def advanced_to_dict(result, *, artifact_id=None, revision=1):
    result = validate_advanced_result(result)
    artifact_id = artifact_id or str(uuid4())
    if str(UUID(artifact_id)) != artifact_id or type(revision) is not int or not 1 <= revision < 2**31:
        raise CalibrationError("Invalid advanced artifact identity/revision")
    payload = {"schema": ADVANCED_SCHEMA, "version": 1, "id": artifact_id, "revision": revision,
               "task": result["task"], "result": result}
    return {**payload, "digest": hashlib.sha256(canonical_bytes(payload)).hexdigest()}


def advanced_from_dict(value):
    if not isinstance(value, dict) or set(value) != {"schema", "version", "id", "revision", "task", "result", "digest"}:
        raise CalibrationError("Invalid advanced artifact fields")
    if value["schema"] != ADVANCED_SCHEMA or type(value["version"]) is not int or value["version"] != 1:
        raise CalibrationError("Unsupported advanced artifact schema/version")
    if value["task"] != value["result"].get("task"):
        raise CalibrationError("Advanced artifact task mismatch")
    normalized = advanced_to_dict(value["result"], artifact_id=value["id"], revision=value["revision"])
    if normalized["digest"] != value["digest"]:
        raise CalibrationError("Advanced artifact integrity mismatch")
    return normalized


def solve_advanced(document):
    if (not isinstance(document, dict) or document.get("schema") != INPUT_SCHEMA
            or type(document.get("version")) is not int or document["version"] != 1
            or document.get("units") != "mm" or document.get("task") not in TASKS):
        raise CalibrationError("Advanced input requires version 1 schema and millimetres")
    task, options = document["task"], document.get("options", {})
    if not isinstance(options, dict):
        raise CalibrationError("Advanced options must be an object")
    if task == "plane":
        result = solve_plane(document["image_points"], document["plane_points_mm"], document["validation_image_points"],
                             document["validation_plane_points_mm"], image_size=document["image_size"],
                             camera=CameraGeometry(**document["camera"]) if document.get("camera") else None, **options)
    elif task == "camera_pose":
        result = estimate_camera_pose(document["image_points"], document["object_points_mm"], CameraGeometry(**document["camera"]), **options)
    elif task == "stereo":
        left, right = CameraGeometry(**document["left_camera"]), CameraGeometry(**document["right_camera"])
        rows = _stereo_rows(document)
        result = solve_stereo(left, right, [StereoPair(**row) for row in rows], document["validation_ids"], **options)
    elif task == "rig":
        cameras = {key: CameraGeometry(**value) for key, value in document["cameras"].items()}
        result = solve_rig(cameras, [RigView(**row) for row in document["views"]], document["anchor"], document["validation_ids"], **options)
    elif task in ("hand_eye", "robot_world"):
        samples = [PoseSample(**row) for row in document["samples"]]
        operation = solve_hand_eye if task == "hand_eye" else solve_robot_world
        result = operation(samples, document["validation_ids"], **options)
    else:
        from vision.calibration.sensors import validate_camera_imu
        result = validate_camera_imu(document["imported_result"], document["camera_poses"], document["imu_samples"], **options)
    return advanced_to_dict(result)


def _stereo_rows(document):
    """Optional offline images are detected by the existing target owner."""
    from vision.calibration import detect_target
    from .worker import load_image
    rows = document["pairs"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise CalibrationError("Stereo pair input exceeds bounded size")
    target = TargetSpec(**document["target"]) if "target" in document else None
    result = []
    for pair in rows:
        if "left_image_path" not in pair:
            result.append(pair)
            continue
        if target is None or not target.metric:
            raise CalibrationError("Paired image solve requires a physically confirmed metric target in millimetres")
        observations = [detect_target(load_image(pair[side + "_image_path"]), target, pair["uid"] + "-" + side).observation
                        for side in ("left", "right")]
        if any(observation is None for observation in observations):
            raise CalibrationError("Target could not be detected in pair " + pair["uid"])
        first, second = observations
        common = sorted(set(first.object_points) & set(second.object_points))
        if len(common) < 6:
            raise CalibrationError("Stereo pair has fewer than six common target point identities")
        lp = dict(zip(first.object_points, first.image_points))
        rp = dict(zip(second.object_points, second.image_points))
        metadata = {key: value for key, value in pair.items() if key not in ("left_image_path", "right_image_path")}
        result.append({**metadata, "object_points_mm": common, "left_points": [lp[key] for key in common],
                       "right_points": [rp[key] for key in common]})
    return result
