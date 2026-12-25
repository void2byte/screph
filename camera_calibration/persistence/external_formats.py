"""Bounded optical adapters with explicit model and format dialect versions.

Only optics are exchanged: ROS R/P, Kalibr extrinsics/time offsets and mrcal
optimizer state never become validated Screph spatial results.
"""
from __future__ import annotations

import ast
import hashlib
import json
import tomllib

import cv2
import numpy as np
import yaml

from camera_calibration.domain.profile import create_external_profile
from vision.calibration import CalibrationError

MAX_EXTERNAL_BYTES = 512_000
DIALECTS = {
    "opencv_yaml": "opencv-filestorage-v1", "opencv_xml": "opencv-filestorage-v1",
    "ros": "camera-info-v1", "kalibr": "camchain-v1",
    "mrcal": "cameramodel-v1", "caliscope": "camera-table-v1",
}


class _UniqueSafeLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise CalibrationError("YAML aliases are unsupported in optical import")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise CalibrationError("Duplicate or non-string optical YAML key")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def _yaml(value):
    try:
        result = yaml.load(value, Loader=_UniqueSafeLoader)
    except (yaml.YAMLError, RecursionError, TypeError) as exc:
        raise CalibrationError("Invalid optical YAML") from exc
    if not isinstance(result, dict):
        raise CalibrationError("Optical YAML must contain a mapping")
    return result


def _matrix(value, rows, cols):
    if not isinstance(value, dict) or set(value) != {"rows", "cols", "data"}:
        raise CalibrationError("Invalid external matrix fields")
    if type(value["rows"]) is not int or type(value["cols"]) is not int or (value["rows"], value["cols"]) != (rows, cols):
        raise CalibrationError("Invalid external matrix shape")
    if not isinstance(value["data"], list) or len(value["data"]) != rows * cols:
        raise CalibrationError("Invalid external matrix data")
    return [value["data"][index * cols:(index + 1) * cols] for index in range(rows)]


def _camera_matrix(intrinsics):
    if not isinstance(intrinsics, list) or len(intrinsics) != 4:
        raise CalibrationError("External pinhole intrinsics require fx fy cx cy")
    fx, fy, cx, cy = intrinsics
    return [[fx, 0, cx], [0, fy, cy], [0, 0, 1]]


def import_optical_profile(encoded: bytes, *, format_name: str, format_version: str,
                           name: str, camera_label: str = "", camera_key: str = "",
                           model: str | None = None):
    """Return an unverified profile; never infer fisheye from coefficient count.

    `format_version` names the finite adapter dialect, not an upstream solver
    release. Multi-camera inputs require explicit camera_key selection.
    """
    if format_name not in DIALECTS or format_version != DIALECTS[format_name]:
        raise CalibrationError("Unsupported external optical format/version")
    if not isinstance(encoded, bytes) or not encoded or len(encoded) > MAX_EXTERNAL_BYTES:
        raise CalibrationError("External optical input exceeds size limit")
    try:
        text = encoded.decode("utf-8")
        size, K, D, declared_model = _read_optics(text, format_name, camera_key, model)
        if model is not None and model != declared_model:
            raise CalibrationError("Declared external model does not match chosen model")
        return create_external_profile(name=name, camera_label=camera_label,
            model=declared_model, image_size=size, K=K, D=D,
            format_name=format_name, format_version=format_version,
            source_sha256=hashlib.sha256(encoded).hexdigest())
    except (UnicodeError, TypeError, KeyError, ValueError, OverflowError, RecursionError, cv2.error) as exc:
        if isinstance(exc, CalibrationError):
            raise
        raise CalibrationError("Malformed or unrepresentable external optical profile") from exc


def _read_optics(text, format_name, camera_key, model):
    if format_name.startswith("opencv_"):
        if model not in ("pinhole_brown5", "opencv_fisheye4"):
            raise CalibrationError("OpenCV files require an explicit optical model")
        if "<!" in text:
            raise CalibrationError("XML declarations/entities are unsupported")
        storage = cv2.FileStorage(text, cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        try:
            if not storage.isOpened():
                raise CalibrationError("OpenCV optical file could not be read")
            dimensions = [storage.getNode("image_width"), storage.getNode("image_height")]
            if not all(node.isInt() for node in dimensions):
                raise CalibrationError("OpenCV image dimensions must be explicit integers")
            size = [int(node.real()) for node in dimensions]
            K = storage.getNode("camera_matrix").mat()
            D = storage.getNode("distortion_coefficients").mat()
            if K is None or D is None:
                raise CalibrationError("OpenCV optical matrices are missing")
            declared = storage.getNode("distortion_model").string()
            if declared and declared != model:
                raise CalibrationError("OpenCV optical model mismatch")
            return size, K.tolist(), D.reshape(-1).tolist(), model
        finally:
            storage.release()
    if format_name == "ros":
        payload = _yaml(text)
        models = {"plumb_bob": "pinhole_brown5", "equidistant": "opencv_fisheye4"}
        declared = models.get(payload.get("distortion_model"))
        if declared is None:
            raise CalibrationError("Unsupported ROS distortion model")
        K = _matrix(payload["camera_matrix"], 3, 3)
        coefficients = payload["distortion_coefficients"]
        count = 5 if declared == "pinhole_brown5" else 4
        D = _matrix(coefficients, 1, count)[0]
        return [payload["image_width"], payload["image_height"]], K, D, declared
    if format_name == "kalibr":
        payload = _yaml(text)
        if not camera_key or camera_key not in payload:
            raise CalibrationError("Kalibr import requires an explicit camera key")
        camera = payload[camera_key]
        if camera.get("camera_model") != "pinhole":
            raise CalibrationError("Kalibr camera model is not representable")
        distortion = camera.get("distortion_model")
        if distortion == "radtan":
            D = camera["distortion_coeffs"]
            if not isinstance(D, list) or len(D) != 4:
                raise CalibrationError("Kalibr radtan requires four coefficients")
            return camera["resolution"], _camera_matrix(camera["intrinsics"]), D + [0.0], "pinhole_brown5"
        if distortion == "equidistant":
            return camera["resolution"], _camera_matrix(camera["intrinsics"]), camera["distortion_coeffs"], "opencv_fisheye4"
        raise CalibrationError("Kalibr distortion model is not representable")
    if format_name == "mrcal":
        payload = ast.literal_eval(text)
        if not isinstance(payload, dict) or payload.get("lensmodel") != "LENSMODEL_OPENCV5":
            raise CalibrationError("mrcal lens model is not exactly representable")
        intrinsics = payload["intrinsics"]
        if not isinstance(intrinsics, (list, tuple)) or len(intrinsics) != 9:
            raise CalibrationError("mrcal OpenCV5 requires nine intrinsics")
        return list(payload["imagersize"]), _camera_matrix(list(intrinsics[:4])), list(intrinsics[4:]), "pinhole_brown5"
    payload = tomllib.loads(text)
    if not camera_key or camera_key not in payload:
        raise CalibrationError("Caliscope import requires an explicit camera table")
    camera = payload[camera_key]
    # Caliscope's matrix/distortions camera table is Brown optics. A schema
    # with additional lens parameters must use a new explicit dialect.
    if camera.get("fisheye", False) or camera.get("lens_model", "pinhole_brown5") != "pinhole_brown5":
        raise CalibrationError("Caliscope model is not representable by this adapter")
    D = camera["distortions"]
    if isinstance(D, list) and len(D) == 1 and isinstance(D[0], list):
        D = D[0]
    return camera["size"], camera["matrix"], D, "pinhole_brown5"


def export_optical_profile(profile, *, format_name: str, format_version: str,
                           camera_key: str = "cam0") -> bytes:
    if format_name not in DIALECTS or format_version != DIALECTS[format_name]:
        raise CalibrationError("Unsupported external optical format/version")
    K, D = np.asarray(profile.K), list(profile.D)
    width, height = profile.image_size
    if format_name.startswith("opencv_"):
        flag = cv2.FILE_STORAGE_FORMAT_XML if format_name.endswith("xml") else cv2.FILE_STORAGE_FORMAT_YAML
        storage = cv2.FileStorage("memory.xml" if format_name.endswith("xml") else "memory.yml", cv2.FILE_STORAGE_WRITE | cv2.FILE_STORAGE_MEMORY | flag)
        storage.write("image_width", width)
        storage.write("image_height", height)
        storage.write("distortion_model", profile.model)
        storage.write("camera_matrix", K)
        storage.write("distortion_coefficients", np.asarray(D).reshape(1, -1))
        return storage.releaseAndGetString().encode("utf-8")
    intrinsics = [K[0, 0].item(), K[1, 1].item(), K[0, 2].item(), K[1, 2].item()]
    if format_name == "ros":
        payload = {"image_width": width, "image_height": height, "camera_name": profile.camera_label,
                   "distortion_model": "plumb_bob" if profile.model == "pinhole_brown5" else "equidistant",
                   "camera_matrix": {"rows": 3, "cols": 3, "data": K.reshape(-1).tolist()},
                   "distortion_coefficients": {"rows": 1, "cols": len(D), "data": D}}
        return yaml.safe_dump(payload, sort_keys=False).encode("utf-8")
    if format_name == "kalibr":
        if profile.model == "pinhole_brown5" and D[4] != 0:
            raise CalibrationError("Kalibr radtan cannot represent nonzero k3")
        payload = {camera_key: {"camera_model": "pinhole", "intrinsics": intrinsics,
                   "distortion_model": "radtan" if profile.model == "pinhole_brown5" else "equidistant",
                   "distortion_coeffs": D[:4], "resolution": [width, height]}}
        return yaml.safe_dump(payload, sort_keys=False).encode("utf-8")
    if profile.model != "pinhole_brown5":
        raise CalibrationError("This external dialect cannot represent the optical model")
    if format_name == "mrcal":
        return repr({"lensmodel": "LENSMODEL_OPENCV5", "intrinsics": intrinsics + D,
                     "imagersize": [width, height], "extrinsics": [0.0] * 6}).encode("utf-8")
    if not camera_key.replace("_", "").isalnum():
        raise CalibrationError("Invalid Caliscope camera table key")
    return (f"[{camera_key}]\nsize = {json.dumps([width, height])}\n"
            f"matrix = {json.dumps(K.tolist())}\ndistortions = {json.dumps(D)}\n").encode("utf-8")
