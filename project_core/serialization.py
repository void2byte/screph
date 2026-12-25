"""Screph Canonical JSON V1.

The profile is intentionally smaller than arbitrary Python-to-JSON conversion.
It accepts only durable JSON domain values, rejects semantic coercion, and
produces one byte representation for content digests.
"""

from __future__ import annotations

import hashlib
import json
import math
from types import MappingProxyType
from typing import Any, Mapping, TypeAlias

CANONICAL_JSON_PROFILE = "screph.canonical-json.v1"
MIN_SIGNED_64 = -(2**63)
MAX_SIGNED_64 = 2**63 - 1
MAX_CANONICAL_DEPTH = 128
MAX_BOUNDED_JSON_DEPTH = 8
MAX_BOUNDED_JSON_NODES = 4096
MAX_CANONICAL_JSON_BYTES = 16 * 1024 * 1024

JsonScalar: TypeAlias = None | bool | int | float | str
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


class CanonicalJsonError(ValueError):
    """A value cannot be represented by Screph Canonical JSON V1."""


def freeze_json_value(
    value: Any,
    *,
    label: str,
    depth: int = 0,
    node_count: list[int] | None = None,
    max_depth: int = MAX_BOUNDED_JSON_DEPTH,
    max_nodes: int = MAX_BOUNDED_JSON_NODES,
) -> Any:
    """Return a recursively immutable, bounded JSON-domain value.

    This is the neutral form of the bounded freezer first proven by the CV
    transform contracts.  It accepts mappings and tuple/list sequences at an
    adapter boundary, but the thawed form is always ordinary JSON dict/list
    data suitable for canonical serialization.
    """

    if node_count is None:
        node_count = [0]
    node_count[0] += 1
    if node_count[0] > max_nodes:
        raise ValueError(f"{label} exceeds the {max_nodes}-node JSON limit.")
    if depth > max_depth:
        raise ValueError(f"{label} exceeds the {max_depth}-level JSON depth limit.")

    if value is None or type(value) in {str, bool}:
        return value
    if type(value) is int:
        if value < MIN_SIGNED_64 or value > MAX_SIGNED_64:
            raise ValueError(f"{label} contains an integer outside signed 64-bit range.")
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError(f"{label} contains a non-finite float.")
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError(f"{label} JSON object keys must be strings.")
            frozen[key] = freeze_json_value(
                item,
                label=label,
                depth=depth + 1,
                node_count=node_count,
                max_depth=max_depth,
                max_nodes=max_nodes,
            )
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(
            freeze_json_value(
                item,
                label=label,
                depth=depth + 1,
                node_count=node_count,
                max_depth=max_depth,
                max_nodes=max_nodes,
            )
            for item in value
        )
    raise ValueError(
        f"{label} must contain JSON-safe values, got {type(value).__name__}."
    )


def thaw_json_value(value: Any) -> JsonValue:
    """Convert a recursively frozen JSON-domain value to dict/list data."""

    if isinstance(value, Mapping):
        return {str(key): thaw_json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json_value(item) for item in value]
    return value


def freeze_json_mapping(
    value: Mapping[str, Any] | None,
    *,
    label: str,
    max_depth: int = MAX_BOUNDED_JSON_DEPTH,
    max_nodes: int = MAX_BOUNDED_JSON_NODES,
) -> Mapping[str, Any]:
    """Validate and recursively freeze a bounded JSON object."""

    payload: Mapping[str, Any] = {} if value is None else value
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label} must be a JSON object.")
    frozen = freeze_json_value(
        payload,
        label=label,
        max_depth=max_depth,
        max_nodes=max_nodes,
    )
    assert isinstance(frozen, Mapping)
    return frozen


def _validate_json_value(
    value: object,
    *,
    path: str,
    depth: int,
    active_containers: set[int],
) -> None:
    if depth > MAX_CANONICAL_DEPTH:
        raise CanonicalJsonError(
            f"{path}: canonical JSON exceeds maximum depth {MAX_CANONICAL_DEPTH}"
        )
    if value is None or type(value) in {bool, str}:
        return
    if type(value) is int:
        if value < MIN_SIGNED_64 or value > MAX_SIGNED_64:
            raise CanonicalJsonError(f"{path}: integer is outside signed 64-bit range")
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise CanonicalJsonError(f"{path}: float must be finite")
        return

    if type(value) is list:
        identity = id(value)
        if identity in active_containers:
            raise CanonicalJsonError(f"{path}: cyclic list is not supported")
        active_containers.add(identity)
        try:
            for index, item in enumerate(value):
                _validate_json_value(
                    item,
                    path=f"{path}[{index}]",
                    depth=depth + 1,
                    active_containers=active_containers,
                )
        finally:
            active_containers.remove(identity)
        return

    if type(value) is dict:
        identity = id(value)
        if identity in active_containers:
            raise CanonicalJsonError(f"{path}: cyclic object is not supported")
        invalid_keys = [key for key in value if type(key) is not str]
        if invalid_keys:
            raise CanonicalJsonError(f"{path}: object keys must be strings")
        active_containers.add(identity)
        try:
            for key, item in value.items():
                _validate_json_value(
                    item,
                    path=f"{path}.{key}",
                    depth=depth + 1,
                    active_containers=active_containers,
                )
        finally:
            active_containers.remove(identity)
        return

    raise CanonicalJsonError(
        f"{path}: unsupported value type {type(value).__name__}; "
        "semantic coercion is forbidden"
    )


def canonical_json_text(value: JsonValue) -> str:
    """Return the exact text representation for Canonical JSON V1."""

    _validate_json_value(
        value,
        path="$",
        depth=0,
        active_containers=set(),
    )
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, UnicodeError) as exc:
        raise CanonicalJsonError("value cannot be encoded as canonical UTF-8 JSON") from exc


def canonical_json_bytes(value: JsonValue) -> bytes:
    """Return UTF-8 canonical bytes without BOM or trailing newline."""

    try:
        return canonical_json_text(value).encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise CanonicalJsonError("canonical JSON contains invalid Unicode") from exc


def parse_canonical_json_bytes(
    payload: bytes | bytearray | memoryview,
    *,
    max_bytes: int = MAX_CANONICAL_JSON_BYTES,
) -> JsonValue:
    """Parse only exact Screph Canonical JSON V1 bytes.

    This is a durable-reader boundary, not a permissive import helper. Duplicate
    keys, BOMs, whitespace, alternate number spellings and trailing newlines are
    rejected rather than normalized silently.
    """

    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("payload must be bytes-like")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes must be a non-negative integer")
    raw = bytes(payload)
    if len(raw) > max_bytes:
        raise CanonicalJsonError(f"canonical JSON exceeds byte limit {max_bytes}")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise CanonicalJsonError("canonical JSON must be strict UTF-8 without BOM") from exc

    def reject_constant(value: str) -> object:
        raise CanonicalJsonError(f"non-finite JSON constant is forbidden: {value}")

    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise CanonicalJsonError(f"duplicate JSON object key: {key!r}")
            result[key] = value
        return result

    try:
        decoded = json.loads(
            text,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except CanonicalJsonError:
        raise
    except RecursionError as exc:
        raise CanonicalJsonError(
            f"canonical JSON exceeds maximum depth {MAX_CANONICAL_DEPTH}"
        ) from exc
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise CanonicalJsonError("invalid canonical JSON syntax") from exc
    _validate_json_value(
        decoded,
        path="$",
        depth=0,
        active_containers=set(),
    )
    if canonical_json_bytes(decoded) != raw:
        raise CanonicalJsonError("bytes are valid JSON but not Screph Canonical JSON V1")
    return decoded


def sha256_bytes(payload: bytes | bytearray | memoryview) -> str:
    """Return the v1 digest spelling for exact bytes."""

    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("payload must be bytes-like")
    return f"sha256:{hashlib.sha256(bytes(payload)).hexdigest()}"


def canonical_json_digest(value: JsonValue) -> str:
    """Return SHA-256 over the exact Canonical JSON V1 bytes."""

    return sha256_bytes(canonical_json_bytes(value))


__all__ = [
    "CANONICAL_JSON_PROFILE",
    "MAX_BOUNDED_JSON_DEPTH",
    "MAX_BOUNDED_JSON_NODES",
    "MAX_CANONICAL_JSON_BYTES",
    "MAX_CANONICAL_DEPTH",
    "MAX_SIGNED_64",
    "MIN_SIGNED_64",
    "CanonicalJsonError",
    "JsonScalar",
    "JsonValue",
    "canonical_json_bytes",
    "canonical_json_digest",
    "canonical_json_text",
    "freeze_json_mapping",
    "freeze_json_value",
    "parse_canonical_json_bytes",
    "sha256_bytes",
    "thaw_json_value",
]
