"""Canonical UTF-8 byte budget shared by authored CV documents."""

import json


MAX_AUTHORING_BYTES = 512 * 1024


def encode_authoring_json(value: object, label: str) -> bytes:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    if len(encoded) > MAX_AUTHORING_BYTES:
        raise ValueError(f"{label} exceeds its byte budget ({len(encoded)} > {MAX_AUTHORING_BYTES} UTF-8 bytes).")
    return encoded
