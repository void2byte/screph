"""Bounded CVFrame/trace snapshots without executable object serialization."""
from dataclasses import dataclass, fields
from enum import Enum
from hashlib import sha256
import json
import math
import re

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

from screen_selector.cv.methods.core.types import CVFrame, CVIssue, CVResultStatus
from screen_selector.cv.programmable.values import CVValuePayload

MAX_RESULT_BYTES = 128 * 1024 * 1024
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_ASSETS = 4096
MAX_ITEMS = 100000
MAX_IMAGE_PIXELS = 32 * 1024 * 1024


@dataclass(frozen=True)
class TrialResult:
    frame: CVFrame
    pipeline_trace: tuple[dict, ...]
    recipe_hash: str
    mode: str
    ui_mode: str
    input_image: np.ndarray | None = None


class ResultCodec:
    def __init__(self, assets=None):
        self.assets = dict(assets or {})
        self._items = 0
        self._bytes = 0
        self._decoded = {}
        self._used_assets = set()

    def _visit(self, depth):
        self._items += 1
        if depth > 32 or self._items > MAX_ITEMS:
            raise ValueError("Trial result nesting/item budget exceeded")

    def _blob(self, data):
        key = sha256(data).hexdigest()
        if key not in self.assets:
            if len(self.assets) >= MAX_ASSETS or sum(map(len, self.assets.values())) + len(data) > MAX_RESULT_BYTES:
                raise ValueError("Trial result asset budget exceeded")
            self.assets[key] = data
        return key

    def _asset(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("Invalid trial result asset identity")
        data = self.assets[key]
        if sha256(data).hexdigest() != key:
            raise ValueError("Trial result asset digest mismatch")
        self._used_assets.add(key)
        return data

    def encode(self, value, depth=0):
        self._visit(depth)
        if isinstance(value, np.ndarray):
            if value.dtype.kind not in "biufc" or value.dtype.hasobject or value.ndim > 8 or value.nbytes > MAX_RESULT_BYTES:
                raise ValueError("Unsafe or oversized trial result array")
            return {"$type": "array", "asset": self._blob(value.tobytes(order="C")), "dtype": value.dtype.str, "shape": list(value.shape)}
        if isinstance(value, QImage):
            if value.isNull() or value.width() * value.height() > MAX_IMAGE_PIXELS or value.sizeInBytes() > MAX_RESULT_BYTES:
                raise ValueError("Trial result preview dimensions exceed budget")
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not value.save(buffer, "PNG"):
                raise ValueError("Trial result preview encoding failed")
            return {"$type": "image", "asset": self._blob(bytes(buffer.data())), "width": value.width(), "height": value.height()}
        if isinstance(value, CVFrame):
            return {"$type": "frame", "fields": self.encode({item.name: getattr(value, item.name) for item in fields(CVFrame)}, depth + 1)}
        if isinstance(value, CVIssue):
            return {"$type": "issue", "value": self.encode(value.to_data(), depth + 1)}
        if isinstance(value, CVValuePayload):
            return {"$type": "values", "value": self.encode(value.value, depth + 1)}
        if isinstance(value, Enum):
            return self.encode(value.value, depth + 1)
        if isinstance(value, np.generic):
            return self.encode(value.item(), depth + 1)
        if isinstance(value, dict):
            if any(not isinstance(key, str) for key in value):
                raise ValueError("Trial result mapping keys must be strings")
            return {"$type": "mapping", "items": [[key, self.encode(item, depth + 1)] for key, item in value.items()]}
        if isinstance(value, (tuple, list)):
            return {"$type": "tuple" if isinstance(value, tuple) else "list", "items": [self.encode(item, depth + 1) for item in value]}
        if value is None or type(value) in (str, bool, int):
            return value
        if type(value) is float and math.isfinite(value):
            return value
        raise ValueError(f"Unsupported trial result value: {type(value).__name__}")

    def _allocate(self, count):
        self._bytes += count
        if count > MAX_RESULT_BYTES or self._bytes > MAX_RESULT_BYTES:
            raise ValueError("Decoded trial result budget exceeded")

    def decode(self, value, depth=0):
        self._visit(depth)
        if not isinstance(value, dict):
            if value is None or type(value) in (str, bool, int) or type(value) is float and math.isfinite(value):
                return value
            raise ValueError("Invalid trial result scalar")
        kind = value.get("$type")
        if kind == "array" and set(value) == {"$type", "asset", "dtype", "shape"}:
            shape, dtype_text = value["shape"], value["dtype"]
            if not isinstance(shape, list) or len(shape) > 8 or any(type(axis) is not int or not 0 <= axis <= 2**31 - 1 for axis in shape) or not isinstance(dtype_text, str) or len(dtype_text) > 64:
                raise ValueError("Invalid trial result array geometry")
            dtype = np.dtype(dtype_text)
            if dtype.hasobject or dtype.kind not in "biufc":
                raise ValueError("Unsafe trial result array dtype")
            expected = math.prod(shape) * dtype.itemsize
            key = ("array", value["asset"], dtype.str, tuple(shape))
            if key in self._decoded:
                return self._decoded[key]
            self._allocate(expected)
            data = self._asset(value["asset"])
            if len(data) != expected:
                raise ValueError("Trial result array byte/shape mismatch")
            decoded = np.frombuffer(data, dtype=dtype).reshape(shape)
            self._decoded[key] = decoded
            return decoded
        if kind == "image" and set(value) == {"$type", "asset", "width", "height"}:
            width, height = value["width"], value["height"]
            if type(width) is not int or type(height) is not int or not 0 < width <= 16384 or not 0 < height <= 16384 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError("Trial result image dimensions exceed budget")
            key = ("image", value["asset"], width, height)
            if key in self._decoded:
                return self._decoded[key]
            data = self._asset(value["asset"])
            if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or data[24] not in (1, 2, 4, 8, 16):
                raise ValueError("Invalid trial result PNG header")
            bytes_per_pixel = 8 if data[24] == 16 else 4
            self._allocate(width * height * bytes_per_pixel)
            buffer = QBuffer()
            buffer.setData(data)
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer, b"PNG")
            if (reader.size().width(), reader.size().height()) != (width, height):
                raise ValueError("Trial result image header mismatch")
            image = reader.read()
            if image.isNull() or image.sizeInBytes() > width * height * bytes_per_pixel:
                raise ValueError("Invalid trial result image")
            self._decoded[key] = image
            return image
        if kind in {"list", "tuple"} and set(value) == {"$type", "items"} and isinstance(value["items"], list):
            result = [self.decode(item, depth + 1) for item in value["items"]]
            return tuple(result) if kind == "tuple" else result
        if kind == "mapping" and set(value) == {"$type", "items"} and isinstance(value["items"], list):
            result = {}
            for pair in value["items"]:
                if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or pair[0] in result:
                    raise ValueError("Invalid trial result mapping")
                result[pair[0]] = self.decode(pair[1], depth + 1)
            return result
        if kind == "frame" and set(value) == {"$type", "fields"}:
            frame = self.decode(value["fields"], depth + 1)
            if not isinstance(frame, dict) or set(frame) != {item.name for item in fields(CVFrame)}:
                raise ValueError("Invalid trial CVFrame fields")
            for key in ("image", "base_image", "mask"):
                if frame[key] is not None and not isinstance(frame[key], np.ndarray):
                    raise ValueError("Invalid trial CVFrame raster field")
            if frame["preview_qimg"] is not None and not isinstance(frame["preview_qimg"], QImage):
                raise ValueError("Invalid trial CVFrame preview field")
            if frame["values"] is not None and not isinstance(frame["values"], CVValuePayload):
                raise ValueError("Invalid trial CVFrame values field")
            if frame["status"] is not None and frame["status"] not in {item.value for item in CVResultStatus}:
                raise ValueError("Unknown trial CVFrame status")
            if any(not isinstance(frame[key], dict) for key in ("metrics", "data", "artifacts", "prompt")):
                raise ValueError("Invalid trial CVFrame mapping field")
            if not isinstance(frame["issues"], (tuple, list)) or any(not isinstance(item, CVIssue) for item in frame["issues"]):
                raise ValueError("Invalid trial CVFrame issues field")
            return CVFrame(**frame)
        if kind in {"issue", "values"} and set(value) == {"$type", "value"}:
            decoded = self.decode(value["value"], depth + 1)
            if kind == "issue":
                return CVIssue.from_any(decoded)
            # CVValuePayload validates presence, finite scalars and typed arrays.
            def copied_bytes(value):
                if isinstance(value, np.ndarray):
                    return value.nbytes
                if isinstance(value, dict):
                    return sum(copied_bytes(item) for item in value.values())
                if isinstance(value, (tuple, list)):
                    return sum(copied_bytes(item) for item in value)
                return 0
            self._allocate(copied_bytes(decoded))
            return CVValuePayload(decoded)
        raise ValueError("Unknown or malformed trial result descriptor")


def encode_result(result):
    codec = ResultCodec()
    request = result.request
    payload = {"role": "cv_frame_trial_result", "version": 1,
               "recipe_hash": result.execution_recipe_hash, "mode": request.mode, "ui_mode": request.ui_mode,
               "frame": codec.encode(result.frame), "pipeline_trace": codec.encode(tuple(result.pipeline_trace)),
               "input_image": codec.encode(getattr(request, "image", None))}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("Trial result document exceeds budget")
    return data, codec.assets


def decode_result(data, assets):
    if len(data) > MAX_DOCUMENT_BYTES or len(assets) > MAX_ASSETS or sum(map(len, assets.values())) > MAX_RESULT_BYTES:
        raise ValueError("Trial result snapshot budget exceeded")
    payload = json.loads(data)
    if not isinstance(payload, dict) or set(payload) != {"role", "version", "recipe_hash", "mode", "ui_mode", "frame", "pipeline_trace", "input_image"} or payload["role"] != "cv_frame_trial_result" or payload["version"] != 1:
        raise ValueError("Unsupported trial result document")
    for key in ("recipe_hash", "mode", "ui_mode"):
        if not isinstance(payload[key], str) or not payload[key] or len(payload[key]) > 1024:
            raise ValueError("Invalid trial result identity")
    codec = ResultCodec(assets)
    frame, trace = codec.decode(payload["frame"]), codec.decode(payload["pipeline_trace"])
    input_image = codec.decode(payload["input_image"])
    if input_image is not None and (not isinstance(input_image, np.ndarray) or input_image.ndim not in (2, 3)):
        raise ValueError("Invalid trial input image")
    if not isinstance(frame, CVFrame) or not isinstance(trace, tuple) or any(not isinstance(item, dict) for item in trace):
        raise ValueError("Invalid trial frame/trace snapshot")
    if codec._used_assets != set(assets):
        raise ValueError("Unreferenced trial result asset")
    return TrialResult(frame, trace, payload["recipe_hash"], payload["mode"], payload["ui_mode"], input_image)
