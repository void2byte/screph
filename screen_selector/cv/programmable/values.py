"""Bounded non-spatial values; explicit presence and lossless safe storage."""
from __future__ import annotations

import base64
import math
from dataclasses import dataclass
import numpy as np

MAX_BYTES = 64 * 1024 * 1024
MAX_ITEMS = 100_000
MAX_DEPTH = 32


def validate_value(value):
    budget = [0, 0]
    def visit(item, depth=0):
        budget[0] += 1
        if depth > MAX_DEPTH or budget[0] > MAX_ITEMS:
            raise ValueError("Values nesting/item limit exceeded.")
        if isinstance(item, np.generic):
            item = item.item()
        if item is None or isinstance(item, bool):
            return item
        if isinstance(item, (int, float)):
            if (isinstance(item, int) and not -(2**63) <= item <= 2**63-1) or not math.isfinite(item):
                raise ValueError("Values must contain finite numbers.")
            return item
        if isinstance(item, str):
            budget[1] += len(item.encode("utf-8"))
            result = item
        elif isinstance(item, np.ndarray):
            if item.nbytes > MAX_BYTES - budget[1] or item.ndim > 32:
                raise ValueError("Values byte/dimension limit exceeded.")
            if item.dtype.kind not in "biuf" or not np.isfinite(item).all():
                raise ValueError("Values arrays require finite numeric/bool dtype.")
            budget[1] += item.nbytes
            result = np.array(item, copy=True)
        elif isinstance(item, dict):
            if any(not isinstance(key, str) for key in item):
                raise ValueError("Values mapping keys must be strings.")
            result = {visit(key, depth + 1): visit(val, depth + 1) for key, val in item.items()}
        elif isinstance(item, (list, tuple)):
            result = [visit(val, depth + 1) for val in item]
        else:
            import cv2
            if isinstance(item, cv2.KeyPoint):
                return visit({"pt": list(item.pt), "size": item.size, "angle": item.angle,
                              "response": item.response, "octave": item.octave,
                              "class_id": item.class_id}, depth + 1)
            if isinstance(item, cv2.DMatch):
                return visit({"opencv_type": "DMatch", "queryIdx": item.queryIdx,
                              "trainIdx": item.trainIdx, "imgIdx": item.imgIdx,
                              "distance": item.distance}, depth + 1)
            raise ValueError(f"Unsupported non-spatial value: {type(item).__name__}")
        if budget[1] > MAX_BYTES:
            raise ValueError("Values byte limit exceeded.")
        return result
    return visit(value)


def _encode(value):
    if isinstance(value, np.ndarray):
        return {"type": "ndarray", "dtype": value.dtype.str, "shape": list(value.shape),
                "bytes_base64": base64.b64encode(value.tobytes(order="C")).decode("ascii")}
    if isinstance(value, dict):
        return {"type": "mapping", "items": [[key, _encode(item)] for key, item in value.items()]}
    if isinstance(value, list):
        return {"type": "sequence", "items": [_encode(item) for item in value]}
    return {"type": "scalar", "value": value}


@dataclass(frozen=True)
class CVValuePayload:
    """None field means absent; CVValuePayload(None) is an explicit null result."""
    value: object

    def __post_init__(self):
        object.__setattr__(self, "value", validate_value(self.value))

    def summary(self):
        value = self.value
        if isinstance(value, np.ndarray):
            return {"classification": "ndarray", "dtype": str(value.dtype),
                    "shape": list(value.shape), "size": int(value.size)}
        kind = "null" if value is None else "boolean" if isinstance(value, bool) else \
            "number" if isinstance(value, (int, float)) else "string" if isinstance(value, str) else \
            "mapping" if isinstance(value, dict) else "sequence"
        return {"classification": kind, **({"size": len(value)} if isinstance(value, (str, dict, list)) else {})}

    def to_data(self):
        return {"schema": "screph.cv.values.v1", "payload": _encode(self.value)}

    @classmethod
    def from_data(cls, data):
        if not isinstance(data, dict) or set(data) != {"schema", "payload"} or data["schema"] != "screph.cv.values.v1":
            raise ValueError("Invalid values envelope.")
        budget = [0, 0]
        def decode(node, depth=0):
            budget[0] += 1
            if depth > MAX_DEPTH or budget[0] > MAX_ITEMS or not isinstance(node, dict):
                raise ValueError("Invalid values nesting/item count.")
            kind = node.get("type")
            if kind == "scalar" and set(node) == {"type", "value"}:
                if not (node["value"] is None or isinstance(node["value"], (str, int, float, bool))):
                    raise ValueError("Invalid scalar value.")
                if isinstance(node["value"], str):
                    budget[1] += len(node["value"].encode("utf-8"))
                    if budget[1] > MAX_BYTES:
                        raise ValueError("Values byte limit exceeded.")
                return node["value"]
            if kind == "ndarray" and set(node) == {"type", "dtype", "shape", "bytes_base64"}:
                shape = node["shape"]
                if not isinstance(shape, list) or len(shape) > 32 or any(type(axis) is not int or not 0 <= axis <= 2**31-1 for axis in shape):
                    raise ValueError("Invalid values array shape.")
                if not isinstance(node["dtype"], str) or len(node["dtype"]) > 128:
                    raise ValueError("Invalid values array dtype.")
                dtype = np.dtype(node["dtype"])
                if dtype.kind not in "biuf" or dtype.hasobject:
                    raise ValueError("Invalid values array dtype.")
                count = math.prod(shape)
                size = count * dtype.itemsize
                budget[1] += size
                encoded = node["bytes_base64"]
                if size > MAX_BYTES or budget[1] > MAX_BYTES or not isinstance(encoded, str) or len(encoded) > (size+2)//3*4:
                    raise ValueError("Values array byte limit exceeded.")
                raw = base64.b64decode(encoded, validate=True)
                if len(raw) != size:
                    raise ValueError("Values array size/shape mismatch.")
                return np.frombuffer(raw, dtype=dtype).reshape(shape).copy()
            if kind == "sequence" and set(node) == {"type", "items"} and isinstance(node["items"], list):
                return [decode(item, depth+1) for item in node["items"]]
            if kind == "mapping" and set(node) == {"type", "items"} and isinstance(node["items"], list):
                result = {}
                for pair in node["items"]:
                    if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or pair[0] in result:
                        raise ValueError("Invalid values mapping.")
                    budget[1] += len(pair[0].encode("utf-8"))
                    if budget[1] > MAX_BYTES:
                        raise ValueError("Values byte limit exceeded.")
                    result[pair[0]] = decode(pair[1], depth+1)
                return result
            raise ValueError("Unknown values node.")
        return cls(decode(data["payload"]))
