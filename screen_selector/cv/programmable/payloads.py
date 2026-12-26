"""Bounded host-side validation at the programmable operation data boundary."""
from __future__ import annotations

import copy
import json
import numpy as np
from .contracts import OperationContract, ContractError

MAX_ITEMS = 10000
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024


def _payload(kind, value):
    if kind == "values":
        from .values import validate_value
        try:
            return validate_value(value)
        except ValueError as exc:
            raise ContractError(str(exc)) from exc
    if value is None:
        raise ContractError("Missing payload; return an explicit empty collection or string.")
    if kind in {"image", "mask"}:
        if not isinstance(value, np.ndarray) or value.dtype != np.uint8 or not value.size:
            raise ContractError("Images and masks must be non-empty uint8 numpy arrays.")
        if value.nbytes > MAX_PAYLOAD_BYTES or value.ndim not in (2, 3):
            raise ContractError("Raster dimensions or size exceed the method contract.")
        if (kind == "mask" and value.ndim != 2) or (value.ndim == 3 and value.shape[2] not in (1, 3, 4)):
            raise ContractError("Masks are H×W; images are H×W or H×W×(1,3,4).")
        return np.array(value, copy=True)
    if kind == "text":
        if not isinstance(value, str) or len(value.encode("utf-8")) > 1024 * 1024:
            raise ContractError("Text must be a string of at most 1 MiB.")
        return value
    if not isinstance(value, (list, tuple)) or len(value) > MAX_ITEMS:
        raise ContractError("Geometry payload must be a bounded collection.")
    if kind == "contours":
        result = []
        total = 0
        for contour in value:
            arr = np.asarray(contour)
            if arr.ndim == 3 and arr.shape[1:] == (1, 2):
                arr = arr.reshape(-1, 2)
            if arr.ndim != 2 or arr.shape[1] != 2 or arr.dtype.kind not in "iuf" or not np.isfinite(arr).all():
                raise ContractError("Contours must contain finite x,y vertices.")
            total += arr.nbytes
            if total > MAX_PAYLOAD_BYTES or np.any(np.abs(arr) > 2**30):
                raise ContractError("Contour data exceeds method limits.")
            dtype = np.float32 if arr.dtype.kind == "f" else np.int32
            result.append(np.array(arr, dtype=dtype).reshape(-1, 1, 2))
        return result
    if any(not isinstance(item, dict) for item in value):
        raise ContractError("Detections and elements must be records.")
    if kind == "elements":
        from .geometry import normalize_geometry
        try:
            from .values import CVValuePayload
            normalized_items = []
            for item in value:
                records = normalize_geometry(item)
                if records and item.get("geometry_format") is not None:
                    # Keep exact OpenCV data in one bounded safe envelope, apart
                    # from display primitives which may subsequently be remapped.
                    records[0]["geometry_source"] = {
                        "coordinate_space": "operation_input_px",
                        "format": item["geometry_format"],
                        "values": CVValuePayload(item["data"]).to_data(),
                    }
                normalized_items.extend(records)
            value = normalized_items
        except (TypeError, ValueError, IndexError) as exc:
            raise ContractError(str(exc)) from exc
        if len(value) > MAX_ITEMS:
            raise ContractError("Normalized geometry item limit exceeded.")
    try:
        encoded = json.dumps(value, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ContractError("Geometry records must contain finite JSON values.") from exc
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise ContractError("Geometry records exceed method limits.")
    return copy.deepcopy(list(value))


def validate_inputs(contract: OperationContract, values: dict) -> dict:
    if set(values) - {p.key for p in contract.inputs}:
        raise ContractError("Undeclared input payload.")
    from .values import CVValuePayload

    def normalize(kind, value):
        return _payload(kind, value.value if isinstance(value, CVValuePayload) else value)

    result = {}
    for port in contract.inputs:
        if port.key not in values or (values[port.key] is None and port.kind != "values"):
            if port.optional:
                continue
            raise ContractError(f"Required input is not connected: {port.key}.")
        value = values[port.key]
        if port.multi_input:
            if not isinstance(value, (list, tuple)) or not value:
                raise ContractError(f"Expected a list of connected values for {port.key}.")
            result[port.key] = [normalize(port.kind, item) for item in value]
        else:
            result[port.key] = normalize(port.kind, value)
    return result


def validate_outputs(contract: OperationContract, values: dict, inputs: dict, *, spatial_shape=None) -> dict:
    if not isinstance(values, dict) or set(values) != {p.key for p in contract.outputs}:
        raise ContractError("Returned keys must exactly match the declared outputs.")
    result = {p.key: _payload(p.kind, values[p.key]) for p in contract.outputs}
    expected_shape = spatial_shape
    for port in contract.inputs:
        if port.kind in {"image", "mask"} and port.key in inputs:
            raster = inputs[port.key]
            expected_shape = (raster[0] if port.multi_input else raster).shape[:2]
            break
    for port in contract.outputs:
        if port.kind == "elements":
            from .geometry import resolve_hough_lines
            result[port.key] = resolve_hough_lines(result[port.key], expected_shape)
    for port in contract.outputs:
        if port.kind in {"image", "mask"}:
            if expected_shape is None or result[port.key].shape[:2] != tuple(expected_shape[:2]):
                raise ContractError("Raster outputs must retain the input coordinate frame dimensions.")
    return result
