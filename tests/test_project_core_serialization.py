"""Durable-reader limits and immutable metadata isolation."""

import pytest

from project_core.serialization import (
    MAX_CANONICAL_DEPTH,
    CanonicalJsonError,
    canonical_json_bytes,
    freeze_json_mapping,
    parse_canonical_json_bytes,
    thaw_json_value,
)


@pytest.mark.parametrize("depth", [MAX_CANONICAL_DEPTH + 1, 10_000])
def test_deep_json_uses_the_typed_reader_error(depth):
    raw = b"[" * depth + b"0" + b"]" * depth

    with pytest.raises(CanonicalJsonError):
        parse_canonical_json_bytes(raw)


def test_reader_accepts_exact_depth_and_byte_limits():
    raw = b"[" * MAX_CANONICAL_DEPTH + b"0" + b"]" * MAX_CANONICAL_DEPTH
    assert canonical_json_bytes(parse_canonical_json_bytes(raw, max_bytes=len(raw))) == raw
    with pytest.raises(CanonicalJsonError, match="byte limit"):
        parse_canonical_json_bytes(raw, max_bytes=len(raw) - 1)


@pytest.mark.parametrize("max_bytes", [-1, True, 1.5])
def test_reader_rejects_invalid_byte_limits(max_bytes):
    with pytest.raises(ValueError, match="non-negative integer"):
        parse_canonical_json_bytes(b"0", max_bytes=max_bytes)


@pytest.mark.parametrize("payload", [b'"\xff"', b'"\\ud800"', b"NaN", b"Infinity"])
def test_reader_rejects_invalid_unicode_and_nonfinite_numbers(payload):
    with pytest.raises(CanonicalJsonError):
        parse_canonical_json_bytes(payload)


def test_frozen_metadata_is_detached_in_both_directions():
    original = {"items": [{"value": 1}]}
    frozen = freeze_json_mapping(original, label="metadata")
    original["items"][0]["value"] = 2
    thawed = thaw_json_value(frozen)
    assert thawed == {"items": [{"value": 1}]}
    thawed["items"][0]["value"] = 3
    assert thaw_json_value(frozen) == {"items": [{"value": 1}]}
    with pytest.raises(TypeError):
        frozen["items"][0]["value"] = 4


def test_frozen_metadata_enforces_depth_and_total_node_limits():
    with pytest.raises(ValueError, match="depth limit"):
        freeze_json_mapping({"nested": {"value": 1}}, label="metadata", max_depth=1)
    with pytest.raises(ValueError, match="node JSON limit"):
        freeze_json_mapping({"left": [1], "right": [2]}, label="metadata", max_nodes=4)
