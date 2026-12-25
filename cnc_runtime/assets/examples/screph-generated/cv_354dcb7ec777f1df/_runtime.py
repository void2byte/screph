"""Small source-delivered frame/serialization helpers, with no Screph imports.

This module is copied verbatim into a generated source package as _runtime.py.
It does not execute a recipe or look up methods; pipeline.py contains the calls.
"""
from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
import platform
import sys

import numpy as np
import cv2


def runtime_identity():
    """Identity of the numerical runtime actually imported in this process."""
    major = int(np.__version__.split(".")[0])
    core = importlib.import_module("numpy._core._multiarray_umath" if major >= 2 else "numpy.core._multiarray_umath")
    cv_root = Path(cv2.__file__).resolve().parent
    native = sorted([*cv_root.glob("cv2*.pyd"), *cv_root.glob("cv2*.so")])
    if not native:
        raise RuntimeError("OpenCV native implementation identity is unresolved")
    paths = {"python": Path(sys.executable), "numpy_native": Path(core.__file__),
             "cv2_import": Path(cv2.__file__), **{f"cv2_native_{i}": p for i, p in enumerate(native)}}
    hashes = {}
    for key, path in paths.items():
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
        hashes[key] = hasher.hexdigest()
    return {"python_version": platform.python_version(), "numpy_version": np.__version__,
            "opencv_version": cv2.__version__, "platform": platform.platform(), "implementation_files": hashes}


def numerical_runtime_identity(identity):
    """Native numerical identity; the application and Python entrypoints differ."""
    return {**{key: identity[key] for key in ("python_version", "numpy_version", "opencv_version", "platform")},
            "implementation_files": {key: value for key, value in identity["implementation_files"].items()
                                     if key == "numpy_native" or key.startswith("cv2_native_")}}


def validate_input(image, source):
    if not isinstance(image, np.ndarray) or image.size == 0:
        raise ValueError("Expected a non-empty numpy input image")
    if tuple(image.shape) != tuple(source["shape"]) or str(image.dtype) != source["dtype"]:
        raise ValueError("Input shape/dtype differs from the declared CV contract")
    return np.ascontiguousarray(image).copy()


def crop_input(image, roi):
    x, y, width, height = roi
    return image[y:y + height, x:x + width].copy()


def next_frame(frame, result):
    """Supported non-spatial CVFrame.apply_result effects, projected by emitter."""
    out = dict(frame)
    if result.get("image") is not None:
        out["image"] = result["image"]
        if not result.get("preserve_derived_payloads", False):
            for kind in ("mask", "contours"):
                if result.get(kind) is None:
                    out[kind] = None
    if result.get("mask") is not None:
        out["mask"] = result["mask"]
        if result.get("contours") is None:
            out["contours"] = None
    if result.get("contours") is not None:
        out["contours"] = result["contours"]
    return out


def payload_state(value, kind):
    if value is None:
        return "absent"
    if isinstance(value, np.ndarray):
        return "empty" if value.size == 0 or kind == "mask" and not value.any() else "present"
    if isinstance(value, (list, tuple, dict, str)) and not value:
        return "empty"
    return "present"


def output_bundle(values, outputs, source):
    ports = {}
    for binding in outputs:
        key = binding["key"]
        value = values.get(key)
        ports[key] = {
            "kind": binding["kind"], "state": payload_state(value, binding["kind"]),
            "coordinate_space": binding["coordinate_space"], "units": "px",
            "roi_offset": source["roi"][:2], "value": value,
        }
    return {"schema_version": "1.0.0", "source": source, "ports": ports}


def write_result(value, output_directory):
    """Write arrays as non-pickle NPY; hashes are checked by the host consumer."""
    root = Path(output_directory)
    root.mkdir(parents=False, exist_ok=False)
    count = 0
    total_bytes = 0

    def encode(item):
        nonlocal count, total_bytes
        if isinstance(item, np.ndarray):
            if item.dtype.hasobject:
                raise TypeError("Object arrays cannot be CV outputs")
            count += 1
            if count > 4096:
                raise ValueError("Too many CV output arrays")
            name = f"array_{count:04d}.npy"
            np.save(root / name, item, allow_pickle=False)
            data = (root / name).read_bytes()
            total_bytes += len(data)
            if total_bytes > 128 * 1024 * 1024:
                raise ValueError("CV output byte limit exceeded")
            return {"array_ref": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        if isinstance(item, np.generic):
            return item.item()
        if isinstance(item, dict):
            return {str(key): encode(payload) for key, payload in item.items()}
        if isinstance(item, (list, tuple)):
            return [encode(payload) for payload in item]
        if item is None or isinstance(item, (str, int, float, bool)):
            return item
        raise TypeError(f"Unsupported CV output: {type(item).__name__}")

    encoded = json.dumps(encode(value), ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(encoded) > 8 * 1024 * 1024:
        raise ValueError("CV output metadata limit exceeded")
    (root / "outputs.json").write_bytes(encoded)
