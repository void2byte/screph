"""Pointer CAS must compare integer revisions without Python numeric coercion."""

import pytest

from project_core import (
    AtomicFileStore,
    AtomicStoreConflictError,
    canonical_json_bytes,
)


@pytest.mark.parametrize("revision", [2.0, True, "2", None, 3])
def test_replacement_requires_exact_next_integer_revision(tmp_path, revision):
    store = AtomicFileStore(tmp_path.resolve())
    original = canonical_json_bytes({"generation": 1})
    first = store.create_pointer_json(
        "heads/current.json", {"generation": 1}, revision_field="generation"
    )

    with pytest.raises(ValueError, match="generation"):
        store.replace_pointer_json(
            "heads/current.json",
            {"generation": revision},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="generation",
        )

    assert store.read_bytes("heads/current.json") == original
    assert not list(store.coordination_root.glob("stage-*"))


@pytest.mark.parametrize("revision", [1.0, True, "1", None])
def test_corrupt_current_revision_cannot_match_expected_integer(tmp_path, revision):
    store = AtomicFileStore(tmp_path.resolve())
    original = canonical_json_bytes({"generation": revision})
    first = store.publish_pointer_bytes(
        "heads/current.json", original, expected_current_digest=None
    )

    with pytest.raises(AtomicStoreConflictError, match="revision"):
        store.replace_pointer_json(
            "heads/current.json",
            {"generation": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="generation",
        )

    assert store.read_bytes("heads/current.json") == original
    assert not list(store.coordination_root.glob("stage-*"))


@pytest.mark.parametrize("expected", [1.0, True, 0, -1])
def test_invalid_expected_revision_cannot_replace_pointer(tmp_path, expected):
    store = AtomicFileStore(tmp_path.resolve())
    original = canonical_json_bytes({"generation": 1})
    first = store.create_pointer_json(
        "heads/current.json", {"generation": 1}, revision_field="generation"
    )

    with pytest.raises(ValueError, match="expected_revision"):
        store.replace_pointer_json(
            "heads/current.json",
            {"generation": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=expected,
            revision_field="generation",
        )

    assert store.read_bytes("heads/current.json") == original
