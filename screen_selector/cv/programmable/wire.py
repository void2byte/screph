"""Bounded, non-pickle wire format for programmable CV workers."""

from __future__ import annotations

import hashlib
import base64
import json
import math
import re
from collections.abc import Mapping
from typing import Any

import numpy as np


MAX_METADATA_BYTES = 4 * 1024 * 1024
MAX_ARRAY_BYTES = 256 * 1024 * 1024
MAX_TOTAL_ARRAY_BYTES = 256 * 1024 * 1024
MAX_ARRAYS = 1024
MAX_ITEMS = 100_000
MAX_DEPTH = 32
MAX_STRING_CHARS = 1_000_000
MAX_PORTS = 1024
MAX_ARRAY_DIMENSIONS = 32
MAX_ARRAY_AXIS = 2**31 - 1


class WireError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = str(code)
        self.message = str(message)[:1024]
        super().__init__(f"{self.code}: {self.message}")


class RemoteExecutionError(WireError):
    def __init__(self, code: str, message: str, diagnostics=None) -> None:
        super().__init__(code, message)
        self.diagnostics = validate_failure_diagnostics(diagnostics)


def validate_failure_diagnostics(value) -> dict[str, object]:
    """Finite code-location metadata; never exception text or traceback paths."""
    if value is None:
        return {}
    if (not isinstance(value, dict)
            or set(value) not in ({"exception_type", "locations"},
                                 {"exception_type", "locations", "opencv_error_code"})):
        raise WireError("invalid_diagnostics", "worker diagnostics fields are invalid")
    exception_type = value["exception_type"]
    if (not isinstance(exception_type, str) or len(exception_type) > 128
            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", exception_type) is None):
        raise WireError("invalid_diagnostics", "worker exception type is invalid")
    locations = value["locations"]
    if not isinstance(locations, list) or len(locations) > 4:
        raise WireError("invalid_diagnostics", "worker code locations exceed their limit")
    result = {"exception_type": exception_type, "locations": []}
    for location in locations:
        if (not isinstance(location, dict) or set(location) != {"source", "function", "line"}
                or location["source"] != "<cv-code>"):
            raise WireError("invalid_diagnostics", "worker code location is invalid")
        function = location["function"]
        if (not isinstance(function, str) or len(function) > 96
                or (function not in {"<module>", "<lambda>"}
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function) is None)):
            raise WireError("invalid_diagnostics", "worker function is invalid")
        line = _bounded_integer(location["line"], "worker code line", 1, 10_000_000)
        result["locations"].append({"source": "<cv-code>", "function": function, "line": line})
    if "opencv_error_code" in value:
        if exception_type != "cv2.error":
            raise WireError("invalid_diagnostics", "worker OpenCV exception type is invalid")
        result["opencv_error_code"] = _bounded_integer(value["opencv_error_code"], "OpenCV error code", -(2**31), 2**31 - 1)
    return result


class _Budget:
    def __init__(self) -> None:
        self.items = 0
        self.arrays = 0
        self.array_bytes = 0

    def item(self, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise WireError("wire_depth", "payload nesting exceeds its limit")
        self.items += 1
        if self.items > MAX_ITEMS:
            raise WireError("wire_items", "payload item count exceeds its limit")


def _encode(value: object, root, budget: _Budget, depth: int) -> object:
    budget.item(depth)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if not -(2**63) <= value <= 2**63 - 1:
            raise WireError("invalid_integer", "integer is outside signed 64-bit range")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WireError("invalid_number", "non-finite numbers are unsupported")
        return value
    if isinstance(value, str):
        return _bounded_text(value, "string", MAX_STRING_CHARS)
    if isinstance(value, np.ndarray):
        return _write_array(value, root, budget)
    if isinstance(value, np.generic):
        return _encode(value.item(), root, budget, depth + 1)
    # Only actual finite OpenCV value classes are adapted. Never invoke arbitrary
    # object methods, serialize repr(), or load executable/pickle material.
    import cv2
    if isinstance(value, cv2.KeyPoint):
        return _encode({"pt": list(value.pt), "size": value.size, "angle": value.angle,
                        "response": value.response, "octave": value.octave,
                        "class_id": value.class_id}, root, budget, depth + 1)
    if isinstance(value, cv2.DMatch):
        return _encode({"opencv_type": "DMatch", "queryIdx": value.queryIdx,
                        "trainIdx": value.trainIdx, "imgIdx": value.imgIdx,
                        "distance": value.distance}, root, budget, depth + 1)
    if isinstance(value, Mapping):
        items: list[list[object]] = []
        for key, item in value.items():
            name = _bounded_text(key, "mapping key", 256)
            items.append([name, _encode(item, root, budget, depth + 1)])
        return {"$type": "map", "items": items}
    if isinstance(value, (list, tuple)):
        return {
            "$type": "list",
            "items": [_encode(item, root, budget, depth + 1) for item in value],
        }
    raise WireError(
        "unsupported_value", f"unsupported payload value: {type(value).__name__}"
    )


def _decode(value: object, root, budget: _Budget, depth: int) -> object:
    budget.item(depth)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if not -(2**63) <= value <= 2**63 - 1:
            raise WireError("invalid_integer", "integer is outside signed 64-bit range")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WireError("invalid_number", "non-finite numbers are unsupported")
        return value
    if isinstance(value, str):
        return _bounded_text(value, "string", MAX_STRING_CHARS)
    if not isinstance(value, dict):
        raise WireError("invalid_payload", "payload node has an invalid type")
    kind = value.get("$type")
    if kind == "list" and set(value) == {"$type", "items"}:
        items = value["items"]
        if not isinstance(items, list):
            raise WireError("invalid_payload", "list node items must be an array")
        return [_decode(item, root, budget, depth + 1) for item in items]
    if kind == "map" and set(value) == {"$type", "items"}:
        items = value["items"]
        if not isinstance(items, list):
            raise WireError("invalid_payload", "map node items must be an array")
        output: dict[str, object] = {}
        for pair in items:
            if not isinstance(pair, list) or len(pair) != 2:
                raise WireError("invalid_payload", "map entry is invalid")
            key = _bounded_text(pair[0], "mapping key", 256)
            if key in output:
                raise WireError("invalid_payload", "map contains a duplicate key")
            output[key] = _decode(pair[1], root, budget, depth + 1)
        return output
    if kind == "ndarray":
        return _read_array(value, root, budget)
    raise WireError("invalid_payload", "payload node tag is invalid")


def _write_array(value, root, budget):
    if value.dtype.hasobject:
        raise WireError("object_array", "object dtype arrays are unsupported")
    if value.ndim > MAX_ARRAY_DIMENSIONS or any(axis > MAX_ARRAY_AXIS for axis in value.shape):
        raise WireError("array_shape", "array shape exceeds its limit")
    budget.arrays += 1
    if budget.arrays > MAX_ARRAYS:
        raise WireError("array_count", "array count exceeds its limit")
    if value.nbytes > MAX_ARRAY_BYTES:
        raise WireError("array_size", "one array exceeds its byte limit")
    return root.write_array(f"array_{budget.arrays:04d}", value, budget)


def _read_array(value, root, budget):
    return root.read_array(value, budget)


def _validate_port_map(value: Mapping[str, object], label: str) -> None:
    if len(value) > MAX_PORTS:
        raise WireError("port_count", f"{label} contains too many ports")
    for key in value:
        if not isinstance(key, str) or not key or len(key) > 256 or "\x00" in key:
            raise WireError("invalid_port", f"{label} contains an invalid port name")


def _bounded_text(value: object, label: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise WireError("invalid_text", f"{label} is invalid")
    return value


def _bounded_token(value: object, label: str) -> str:
    text = _bounded_text(value, label, 128)
    if not text or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for char in text):
        raise WireError("invalid_text", f"{label} is invalid")
    return text


def _bounded_integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise WireError("invalid_integer", f"{label} is invalid")
    return value


def _constant_digest_equal(left: str, right: str) -> bool:
    import hmac

    return hmac.compare_digest(left, right)


def _raise_nonfinite(token: str) -> object:
    raise WireError("invalid_number", f"non-finite JSON number is unsupported: {token}")


def _reject_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise WireError("invalid_manifest", "manifest contains a duplicate key")
        value[key] = item
    return value


# ASCII framing belongs to the existing RAW_DUPLEX process channel. Array
# content remains typed and hash-bound; pickle and executable payloads are absent.
MEMORY_WIRE_SCHEMA = "screph.cv.code-memory.v1"
MAX_MEMORY_ENVELOPE_BYTES = 4 * ((MAX_TOTAL_ARRAY_BYTES + 2) // 3) + 32 * 1024 * 1024


def _json_bytes_bounded(document, maximum):
    output = bytearray()
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    for text in encoder.iterencode(document):
        raw = text.encode("ascii")
        if len(output) + len(raw) > maximum:
            raise WireError("memory_envelope_size", "memory envelope exceeds its byte limit")
        output.extend(raw)
    return bytes(output)


class _MemoryArrays:
    def __init__(self, arrays=None):
        self.arrays = {} if arrays is None else arrays
        self.read_names = set()

    def write_array(self, name, value, budget):
        budget.array_bytes += value.nbytes
        if budget.array_bytes > MAX_TOTAL_ARRAY_BYTES:
            raise WireError("array_size", "array payload exceeds its byte limit")
        raw = value.tobytes(order="C")
        self.arrays[name] = base64.b64encode(raw).decode("ascii")
        return {"$type": "ndarray", "file": name, "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw), "nbytes": value.nbytes, "shape": list(value.shape),
                "dtype": value.dtype.str, "dtype_descr": np.lib.format.dtype_to_descr(value.dtype)}

    def read_array(self, value, budget):
        if set(value) != {"$type", "file", "sha256", "size", "nbytes", "shape", "dtype", "dtype_descr"}:
            raise WireError("invalid_array", "memory array fields are invalid")
        name = value["file"]
        if (not isinstance(name, str) or re.fullmatch(r"array_[0-9]{4}", name) is None
                or name not in self.arrays or name in self.read_names):
            raise WireError("invalid_array", "memory array identity is missing or repeated")
        shape = value["shape"]
        if (not isinstance(shape, list) or len(shape) > MAX_ARRAY_DIMENSIONS
                or any(type(axis) is not int or not 0 <= axis <= MAX_ARRAY_AXIS for axis in shape)):
            raise WireError("array_contract", "array shape is invalid")
        try:
            dtype = np.lib.format.descr_to_dtype(value["dtype_descr"])
        except (TypeError, ValueError, RecursionError) as error:
            raise WireError("array_contract", "array dtype is invalid") from error
        if dtype.hasobject:
            raise WireError("object_array", "object dtype arrays are unsupported")
        nbytes = math.prod(shape) * dtype.itemsize
        if (value["dtype"] != dtype.str or type(value["nbytes"]) is not int
                or type(value["size"]) is not int or value["nbytes"] != nbytes or value["size"] != nbytes
                or nbytes > MAX_ARRAY_BYTES):
            raise WireError("array_contract", "array contract differs from its payload")
        budget.arrays += 1
        budget.array_bytes += nbytes
        if budget.arrays > MAX_ARRAYS or budget.array_bytes > MAX_TOTAL_ARRAY_BYTES:
            raise WireError("array_size", "array payload exceeds its byte limit")
        digest = value["sha256"]
        if type(digest) is not str or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
            raise WireError("array_digest", "array digest is invalid")
        encoded = self.arrays[name]
        if type(encoded) is not str or len(encoded) != 4 * ((nbytes + 2) // 3):
            raise WireError("array_size", "encoded array size differs from its contract")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as error:
            raise WireError("invalid_array", "encoded array is invalid") from error
        if len(raw) != nbytes or not _constant_digest_equal(hashlib.sha256(raw).hexdigest(), digest):
            raise WireError("array_digest", "array digest mismatch")
        self.read_names.add(name)
        return (np.frombuffer(raw, dtype=dtype).reshape(shape).copy()
                if dtype.itemsize else np.empty(shape, dtype=dtype))


def encode_memory_message(values, *, identity, source=None, error=None):
    """Serialize stock typed values into one bounded ASCII process message."""
    if not isinstance(values, Mapping):
        raise WireError("invalid_inputs", "memory values must be a mapping")
    _validate_port_map(values, "memory")
    if source is not None and (type(source) is not str or not 0 < len(source.encode("utf-8")) <= 4 * 1024 * 1024):
        raise WireError("invalid_source", "memory source exceeds its UTF-8 byte limit")
    if error is not None:
        if not isinstance(error, dict) or set(error) != {"code", "message", "diagnostics"}:
            raise WireError("invalid_manifest", "memory worker error is invalid")
        _bounded_token(error["code"], "error code")
        _bounded_text(error["message"], "error message", 1024)
        validate_failure_diagnostics(error["diagnostics"])
    arrays = _MemoryArrays()
    payload = _encode(values, arrays, _Budget(), 0)
    document = dict(schema=MEMORY_WIRE_SCHEMA, identity=identity, payload=payload, arrays=arrays.arrays)
    if source is not None:
        document["source"] = source
    if error is not None:
        document["error"] = error
    # Metadata has its own bound, independent of the admitted array bytes.
    metadata = {key: value for key, value in document.items() if key != "arrays" and key != "source"}
    _json_bytes_bounded(metadata, MAX_METADATA_BYTES)
    return _json_bytes_bounded(document, MAX_MEMORY_ENVELOPE_BYTES)


def decode_memory_message(raw, *, expected_identity, expect_source=False):
    """Validate identity and array contracts before allocating decoded arrays."""
    if not isinstance(raw, bytes) or len(raw) > MAX_MEMORY_ENVELOPE_BYTES:
        raise WireError("memory_envelope_size", "memory envelope exceeds its byte limit")
    try:
        document = json.loads(raw, parse_constant=_raise_nonfinite,
                              object_pairs_hook=_reject_duplicate_pairs)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise WireError("invalid_manifest", "memory envelope JSON is invalid") from error
    if (not isinstance(document, dict) or document.get("schema") != MEMORY_WIRE_SCHEMA
            or document.get("identity") != expected_identity
            or set(document) - {"schema", "identity", "payload", "arrays", "source", "error"}
            or not {"schema", "identity", "payload", "arrays"} <= set(document)):
        raise WireError("invalid_manifest", "memory envelope identity or fields are invalid")
    if ("source" in document) is not expect_source:
        raise WireError("invalid_manifest", "memory source presence differs from the operation")
    if expect_source:
        source = document["source"]
        if type(source) is not str or not 0 < len(source) <= 4 * 1024 * 1024:
            raise WireError("invalid_source", "memory source exceeds its limit")
        try:
            source_size = len(source.encode("utf-8"))
        except UnicodeError as error:
            raise WireError("invalid_source", "memory source is not UTF-8") from error
        if source_size > 4 * 1024 * 1024:
            raise WireError("invalid_source", "memory source exceeds its UTF-8 byte limit")
    metadata = {key: value for key, value in document.items() if key not in {"arrays", "source"}}
    _json_bytes_bounded(metadata, MAX_METADATA_BYTES)
    if "error" in document:
        error = document["error"]
        if not isinstance(error, dict) or set(error) != {"code", "message", "diagnostics"}:
            raise WireError("invalid_manifest", "memory worker error is invalid")
        raise RemoteExecutionError(_bounded_token(error["code"], "error code"),
                                   _bounded_text(error["message"], "error message", 1024), error["diagnostics"])
    entries = document["arrays"]
    if not isinstance(entries, dict) or len(entries) > MAX_ARRAYS:
        raise WireError("array_count", "memory array count exceeds its limit")
    arrays = _MemoryArrays(entries)
    values = _decode(document["payload"], arrays, _Budget(), 0)
    if not isinstance(values, dict) or set(entries) != arrays.read_names:
        raise WireError("invalid_payload", "memory arrays or values are incomplete")
    _validate_port_map(values, "memory")
    return values, document.get("source")
