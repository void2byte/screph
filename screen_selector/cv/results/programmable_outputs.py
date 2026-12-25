"""Finite persistence helpers for programmable CV operation outputs."""

from __future__ import annotations

import re
from typing import Any, Mapping


_OPERATION_TYPES = {
    "PythonCode": "python_code",
    "AIRequest": "ai_request",
    "python_code": "python_code",
    "ai_request": "ai_request",
}


def programmable_operation_type(method_key: str) -> str:
    """Resolve only identities published by the custom-method catalog."""

    key = str(method_key or "").strip()
    direct = _OPERATION_TYPES.get(key)
    if direct:
        return direct
    match = re.fullmatch(
        r"custom-method:(python_code|ai_request):[a-f0-9]{24}",
        key,
    )
    return str(match.group(1)) if match is not None else ""


def declared_output_kinds(
    method_key: str,
    params: Mapping[str, Any],
) -> tuple[str, ...]:
    """Resolve the versioned output contract for one finite programmable operation."""

    operation_type = programmable_operation_type(method_key)
    if not operation_type:
        return ()
    from screen_selector.cv.programmable.contracts import resolve_contract

    contract = resolve_contract(params, operation_type)
    return tuple(port.kind for port in contract.outputs)


def raster_png_bytes(kind: str, value) -> bytes:
    """Encode a validated output without substituting the ROI or UI preview."""

    import cv2
    import numpy as np

    if not isinstance(value, np.ndarray) or value.dtype != np.uint8 or not value.size:
        raise ValueError(f"Declared {kind} output is unavailable")
    if kind == "mask":
        if value.ndim != 2:
            raise ValueError("Declared mask output must be a 2D uint8 array")
        encode_source = value
    elif kind == "image":
        if value.ndim == 2:
            encode_source = value
        elif value.ndim == 3 and value.shape[2] == 1:
            encode_source = value[:, :, 0]
        elif value.ndim == 3 and value.shape[2] == 3:
            encode_source = value
        elif value.ndim == 3 and value.shape[2] == 4:
            encode_source = value
        else:
            raise ValueError("Declared image output has an unsupported shape")
    else:
        raise ValueError(f"Unsupported programmable raster output: {kind}")

    ok, encoded = cv2.imencode(".png", encode_source)
    if not ok:
        raise ValueError("Failed to encode programmable raster output as PNG")
    return bytes(encoded.tobytes())


__all__ = ["declared_output_kinds", "programmable_operation_type", "raster_png_bytes"]
