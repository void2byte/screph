"""Fixed operations consumed by the existing bounded calibration worker."""
from pathlib import Path
import hashlib
import re

import cv2
import numpy as np

from .advanced import ADVANCED_SCHEMA, INPUT_SCHEMA, advanced_from_dict, solve_advanced
from .job_protocol import MAX_IMAGE_BYTES, MAX_JOB_BYTES, read_json, workspace_bytes, workspace_path, write_json

ADVANCED_KINDS = frozenset({"advanced_solve", "advanced_load", "advanced_export", "advanced_sensor_prepare",
                            "advanced_sensor_import", "advanced_sensor_execute", "advanced_rectify"})


def _document(payload):
    if "document" in payload:
        return payload["document"]
    path = Path(payload["input_path"]).resolve(strict=True)
    value = read_json(path)
    _resolve_paths(value, path.parent)
    return value


def _resolve_paths(value, root):
    """Only declared raw-image fields are resolved, never arbitrary strings."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("left_image_path", "right_image_path") or (key == "path" and "timestamp_ns" in value):
                path = Path(child)
                value[key] = str((path if path.is_absolute() else root / path).resolve(strict=True))
            else:
                _resolve_paths(child, root)
    elif isinstance(value, list):
        for child in value:
            _resolve_paths(child, root)


def _freeze_images(document, directory):
    total = workspace_bytes(directory.parent)
    files = {}

    def walk(value):
        nonlocal total
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("left_image_path", "right_image_path") or (key == "path" and "timestamp_ns" in value):
                    source = Path(child).resolve(strict=True)
                    expected = value.get("sha256" if key == "path" else key.replace("_path", "_sha256"))
                    if expected is not None and (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)):
                        raise ValueError("Advanced source image requires a valid declared SHA-256")
                    if str(source) not in files:
                        before = source.stat()
                        size = before.st_size
                        if not source.is_file() or not 0 < size <= MAX_IMAGE_BYTES:
                            raise ValueError("Advanced raw image is missing or exceeds 100 MiB")
                        total += size
                        if total > MAX_JOB_BYTES:
                            raise ValueError("Advanced frozen dataset exceeds 1 GiB session budget")
                        destination = workspace_path(directory, f"raw-{len(files):04d}{source.suffix.lower()}")
                        with source.open("rb") as input_file, destination.open("wb") as output_file:
                            copied = 0
                            digest = hashlib.sha256()
                            while chunk := input_file.read(1024 * 1024):
                                copied += len(chunk)
                                if copied > size:
                                    raise ValueError("Advanced raw image changed during freeze")
                                output_file.write(chunk)
                                digest.update(chunk)
                        after = source.stat()
                        if copied != size or (after.st_size, after.st_mtime_ns, after.st_ino) != (before.st_size, before.st_mtime_ns, before.st_ino):
                            raise ValueError("Advanced raw image changed during freeze")
                        files[str(source)] = (str(destination), digest.hexdigest())
                    frozen, digest = files[str(source)]
                    if expected is not None and expected != digest:
                        raise ValueError("Advanced source image integrity mismatch")
                    value[key] = frozen
                else:
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(document)
    return document


def run_advanced(kind, payload, directory):
    directory = Path(directory)
    if kind not in ADVANCED_KINDS:
        raise ValueError("Unsupported advanced calibration operation")
    if kind == "advanced_load":
        document = payload["artifact"] if "artifact" in payload else _document({"input_path": payload["path"]})
        if document.get("schema") == ADVANCED_SCHEMA:
            artifact = advanced_from_dict(document)
            path = workspace_path(directory, "advanced-result.json")
            write_json(path, artifact)
            return {"artifact": artifact, "result_path": str(path), "input_path": "", "task": artifact["task"], "status": "reopened_exact_artifact"}
        if document.get("schema") != INPUT_SCHEMA or type(document.get("version")) is not int or document.get("version") != 1:
            raise ValueError("Select an advanced calibration input or native result JSON")
        document = _freeze_images(document, directory)
        path = workspace_path(directory, "advanced-input.json")
        write_json(path, document)
        counts = {key: len(document[key]) for key in ("pairs", "views", "samples", "frames", "imu_samples", "image_points") if key in document}
        return {"input_path": str(path), "task": document["task"], "counts": counts, "status": "frozen_offline_input",
                "solve_ready": document["task"] != "camera_imu" or "imported_result" in document}
    if kind == "advanced_solve":
        document = _freeze_images(_document(payload), directory)
        input_path = workspace_path(directory, "advanced-input.json")
        write_json(input_path, document)
        artifact = solve_advanced(document)
        path = workspace_path(directory, "advanced-result.json")
        write_json(path, artifact)
        return {"artifact": artifact, "result_path": str(path), "input_path": str(input_path), "task": document["task"]}
    if kind == "advanced_export":
        if "package_path" in payload:
            from .advanced_sensors import export_sensor_package
            return export_sensor_package(payload)
        artifact = advanced_from_dict(payload["artifact"])
        path = Path(payload["path"]).absolute()
        write_json(path, artifact)
        if advanced_from_dict(read_json(path))["digest"] != artifact["digest"]:
            raise ValueError("Advanced export read-back failed")
        return {"path": str(path), "digest": artifact["digest"]}
    if kind == "advanced_sensor_prepare":
        from .advanced_sensors import prepare_sensor_package
        document = _freeze_images(_document(payload), directory)
        result = prepare_sensor_package(document, directory)
        # The prepared package is the frozen pixel owner for subsequent stages;
        # do not retain mutable original camera frame paths in the UI draft.
        document["frames"] = [{"timestamp_ns": row["timestamp_ns"], "path": str(Path(result["package_directory"]) / row["path"])}
                              for row in result["manifest"]["frames"]]
        document.setdefault("schema", INPUT_SCHEMA)
        document.setdefault("version", 1)
        input_path = workspace_path(directory, "sensor-input.json")
        write_json(input_path, document)
        return {**result, "input_path": str(input_path), "task": "camera_imu", "solve_ready": False}
    if kind == "advanced_sensor_import":
        from .advanced_sensors import import_sensor_result
        document = _document(payload)
        camera = document["camera"]
        context = {"path": payload["path"], "camera": camera, "transform_units": "m",
                   "offset_convention": document["offset_convention"], "camera_clock_domain": document["camera_clock_domain"],
                   "imu_clock_domain": document["imu_clock_domain"], "solver_release": payload["solver_release"]}
        return {**import_sensor_result(context, directory), "input_path": payload.get("input_path", ""), "task": "camera_imu", "solve_ready": False}
    if kind == "advanced_sensor_execute":
        from .advanced_sensors import execute_sensor_solver
        config = payload["config"] if "config" in payload else read_json(Path(payload["config_path"]).resolve(strict=True))
        if not isinstance(config, dict):
            raise ValueError("Explicit installed Kalibr configuration must be an object")
        return execute_sensor_solver({**config, "package_directory": payload["package_directory"]}, directory)
    from vision.calibration.advanced_geometry import CameraGeometry
    from vision.calibration.stereo import rectify_stereo_images
    from .worker import _Images, load_image
    document = _document(payload)
    artifact = advanced_from_dict(payload["artifact"])
    pair = next((pair for pair in document["pairs"] if pair["uid"] == payload["pair_id"]), None)
    if pair is None or "left_image_path" not in pair:
        raise ValueError("Rectification preview requires a paired offline raw-image input")
    left, right, mask = rectify_stereo_images(load_image(pair["left_image_path"]), load_image(pair["right_image_path"]),
        CameraGeometry(**document["left_camera"]), CameraGeometry(**document["right_camera"]), artifact["result"])
    images = _Images(directory)
    left_path = images.write("rectified-left.png", left)
    right_path = images.write("rectified-right.png", right)
    mask_path = images.write("valid-overlap.png", mask.astype(np.uint8) * 255)
    # Bound visualization memory separately from source raster width.
    scale = min(1.0, 720 / left.shape[1], 720 / left.shape[0])
    size = (max(1, round(left.shape[1] * scale)), max(1, round(left.shape[0] * scale)))
    montage = np.hstack([cv2.resize(image, size, interpolation=cv2.INTER_AREA) for image in (left, right)])
    if artifact["result"]["rectification"]["disparity_axis"] == "x":
        for y in range(0, montage.shape[0], 32):
            cv2.line(montage, (0, y), (montage.shape[1] - 1, y), (0, 220, 255), 1)
    else:
        for x in range(0, size[0], 32):
            for offset in (0, size[0]):
                cv2.line(montage, (x + offset, 0), (x + offset, size[1] - 1), (0, 220, 255), 1)
    preview = images.write("rectification-preview.png", montage)
    return {"left_path": str(left_path), "right_path": str(right_path), "mask_path": str(mask_path),
            "preview_path": str(preview), "valid_overlap_fraction": float(mask.mean()), "pair_id": pair["uid"]}
