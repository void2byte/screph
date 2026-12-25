"""Text-only projection of the CV owner's explicit values payload."""
from __future__ import annotations

from collections import Counter
import math
import re

import numpy as np

from screen_selector.cv.programmable.values import CVValuePayload


_MEDIA_KEYS = frozenset({"image", "images", "mask", "masks", "pixels", "rgba", "bgra", "rgb", "bgr",
    "bytes", "binary", "base64", "bytes_base64", "image_data", "image_base64", "png", "jpeg", "jpg", "data_url"})


def project_cv_values(payload):
    """Copy complete JSON readings without a separate CV delivery budget.

    Omitted mapping entries are absent from the projected mapping. Omitted
    sequence entries use null to retain positions, with their full paths
    reported separately. These placeholders are not owner nulls. Iterative
    traversal detects ancestor cycles in mutated payloads without limiting
    nesting or rejecting repeated, independently copied container references.
    """
    present = isinstance(payload, CVValuePayload)
    reasons = Counter()
    paths = []

    def omit(path, reason):
        reasons[reason] += 1
        paths.append({"path": path, "reason": reason, "count": 1})

    root = [None]
    ancestors = set()
    pending = [("visit", payload.value, "", root, 0)] if present else []
    if payload is not None and not present:
        omit("", "untyped_payload")

    while pending:
        action, value, path, parent, key = pending.pop()
        if action == "exit":
            ancestors.remove(id(value))
            continue
        if action == "mapping_entry":
            if type(key) is not str:
                omit(path, "mapping_key")
                continue
            child = path + "/" + key.replace("~", "~0").replace("/", "~1")
            lowered = key.lower()
            if lowered in _MEDIA_KEYS or lowered.endswith(("_base64", "_bytes", "_image", "_mask")):
                omit(child, "media_field")
                continue
            pending.append(("visit", value, child, parent, key))
            continue

        if isinstance(value, np.ndarray):
            omit(path, "array_payload")
        elif isinstance(value, (bytes, bytearray, memoryview)):
            omit(path, "binary_payload")
        elif value is None or type(value) in {bool, int, float}:
            if type(value) is float and not math.isfinite(value):
                omit(path, "non_finite_number")
            elif type(value) is int and not -(2**63) <= value <= 2**63 - 1:
                omit(path, "integer_range")
            else:
                parent[key] = value
        elif type(value) is str:
            stripped = value.lstrip()
            data_header = stripped.partition(",")[0].lower() if stripped[:5].lower() == "data:" else ""
            if (data_header and (";base64" in data_header or data_header.startswith("data:image/"))) or (
                    len(value) >= 128 and re.fullmatch(r"[A-Za-z0-9+/]+={0,2}",
                        value.replace("\r", "").replace("\n", ""))):
                omit(path, "encoded_payload")
            else:
                parent[key] = value
        elif type(value) in {dict, list, tuple}:
            if id(value) in ancestors:
                omit(path, "cyclic_payload")
                continue
            ancestors.add(id(value))
            pending.append(("exit", value, path, parent, key))
            if type(value) is dict:
                result = {}
                parent[key] = result
                pending.extend(("mapping_entry", item, path, result, child_key)
                    for child_key, item in reversed(value.items()))
            else:
                result = [None] * len(value)
                parent[key] = result
                pending.extend(("visit", value[index], path + "/" + str(index), result, index)
                    for index in range(len(value) - 1, -1, -1))
        else:
            omit(path, "unsupported_payload")

    return {"values_present": present, "values": root[0],
        "values_projection": {"truncated": bool(reasons), "omitted_count": sum(reasons.values()),
            "omitted_reasons": dict(reasons), "omitted_paths": paths,
            "sequence_omissions_use_null": True}}
