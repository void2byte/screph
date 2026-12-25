"""Exact artifact closure, retry, and corruption boundaries for frozen exports."""

import pytest

from project_core import (
    ArtifactSnapshotCollector,
    ArtifactSnapshotError,
    ArtifactStore,
    CanonicalJsonError,
    canonical_json_bytes,
    sha256_bytes,
)
from project_core import artifact_snapshot


@pytest.fixture
def stores(tmp_path):
    return ArtifactStore(tmp_path / "source"), ArtifactStore(tmp_path / "destination")


def _reference(record):
    return {"artifact_ref": record.artifact_ref, "content_sha256": record.content_sha256}


@pytest.mark.parametrize("uppercase", [False, True])
@pytest.mark.parametrize("reuse_destination", [False, True])
def test_snapshot_copies_json_and_jsonl_closure_once(stores, uppercase, reuse_destination):
    source, destination = stores
    leaf = source.write_bytes("images/leaf.bin", b"exact source bytes")
    suffix = "JSONL" if uppercase else "jsonl"
    rows = source.write_bytes(
        f"events/log.{suffix}",
        canonical_json_bytes({"evidence_ref": leaf.artifact_ref,
                              "evidence_sha256": leaf.content_sha256}) + b"\n",
    )
    suffix = "JSON" if uppercase else "json"
    root = source.write_json(f"catalog/root.{suffix}", {
        "nested": [_reference(rows), _reference(rows)],
    })
    if reuse_destination:
        destination.write_bytes(root.artifact_ref, source.read_bytes(root.artifact_ref))

    collector = ArtifactSnapshotCollector(source, destination)
    collector.include_document({"roots": [_reference(root), _reference(root)]})
    collector.include(None, None)

    expected = {record.artifact_ref: record for record in (root, rows, leaf)}
    assert [record.artifact_ref for record in collector.records] == sorted(expected)
    for record in collector.records:
        assert record.content_sha256 == expected[record.artifact_ref].content_sha256
        assert record.size_bytes == expected[record.artifact_ref].size_bytes
        assert destination.read_bytes(record.artifact_ref) == source.read_bytes(record.artifact_ref)


@pytest.mark.parametrize("nested", [False, True])
def test_failed_include_keeps_failing_until_missing_bytes_are_restored(stores, nested):
    source, destination = stores
    missing_ref, missing_bytes = "images/missing.bin", b"restored exact bytes"
    expected_digest = sha256_bytes(missing_bytes)
    artifact_ref, digest = missing_ref, expected_digest
    if nested:
        root = source.write_json("root.json", {
            "artifact_ref": missing_ref, "content_sha256": expected_digest,
        })
        artifact_ref, digest = root.artifact_ref, root.content_sha256
    collector = ArtifactSnapshotCollector(source, destination)

    for _attempt in range(2):
        with pytest.raises(ArtifactSnapshotError, match="unavailable"):
            collector.include(artifact_ref, digest)

    source.write_bytes(missing_ref, missing_bytes)
    collector.include(artifact_ref, digest)

    assert destination.read_bytes(missing_ref) == missing_bytes
    assert {record.artifact_ref for record in collector.records} == {artifact_ref, missing_ref}


def test_failed_json_validation_cannot_be_bypassed_by_repeating_include(stores):
    source, destination = stores
    root = source.write_bytes("root.json", b'{"z":1,"a":2}')
    collector = ArtifactSnapshotCollector(source, destination)

    for _attempt in range(2):
        with pytest.raises(CanonicalJsonError):
            collector.include(root.artifact_ref, root.content_sha256)


def test_snapshot_refuses_conflicting_digests_and_preserves_copied_bytes(stores):
    source, destination = stores
    root = source.write_bytes("item.bin", b"original")
    collector = ArtifactSnapshotCollector(source, destination)
    collector.include(root.artifact_ref, root.content_sha256)

    with pytest.raises(ArtifactSnapshotError, match="conflicting snapshot digests"):
        collector.include(root.artifact_ref, sha256_bytes(b"different"))

    assert destination.read_bytes(root.artifact_ref) == b"original"
    assert len(collector.records) == 1


def test_snapshot_never_overwrites_an_unrelated_destination(stores):
    source, destination = stores
    root = source.write_bytes("item.bin", b"source")
    destination.write_bytes(root.artifact_ref, b"foreign destination")
    collector = ArtifactSnapshotCollector(source, destination)

    with pytest.raises(ArtifactSnapshotError, match="different bytes"):
        collector.include(root.artifact_ref, root.content_sha256)

    assert destination.read_bytes(root.artifact_ref) == b"foreign destination"
    assert collector.records == ()


def test_source_change_during_copy_is_rejected_and_exact_retry_recovers(stores, monkeypatch):
    source, destination = stores
    root = source.write_bytes("item.bin", b"original")
    copy_file = destination.write_file

    def change_source_after_copy(*args, **kwargs):
        copied = copy_file(*args, **kwargs)
        source.resolve_ref(root.artifact_ref).write_bytes(b"changed during copy")
        return copied

    monkeypatch.setattr(destination, "write_file", change_source_after_copy)
    collector = ArtifactSnapshotCollector(source, destination)
    with pytest.raises(ArtifactSnapshotError, match="changed after it was copied"):
        collector.include(root.artifact_ref, root.content_sha256)
    assert collector.records == ()

    source.resolve_ref(root.artifact_ref).write_bytes(b"original")
    collector.include(root.artifact_ref, root.content_sha256)
    assert destination.read_bytes(root.artifact_ref) == b"original"
    assert len(collector.records) == 1


@pytest.mark.parametrize(("artifact_ref", "digest"), [
    (None, "sha256:" + "1" * 64),
    ("item.bin", None),
    ("../outside.bin", "sha256:" + "1" * 64),
    ("item.bin", "sha256:" + "A" * 64),
])
def test_invalid_reference_pairs_are_rejected_before_copy(stores, artifact_ref, digest):
    source, destination = stores
    collector = ArtifactSnapshotCollector(source, destination)

    with pytest.raises(ArtifactSnapshotError):
        collector.include(artifact_ref, digest)

    assert collector.records == ()
    assert list(destination.root_dir.iterdir()) == []


@pytest.mark.parametrize("payload", [b"{}", b"\n", b"{}\n\n"])
def test_jsonl_requires_nonempty_canonical_rows_terminated_by_newline(stores, payload):
    source, destination = stores
    root = source.write_bytes("events.jsonl", payload)
    collector = ArtifactSnapshotCollector(source, destination)

    for _attempt in range(2):
        with pytest.raises(ArtifactSnapshotError, match="invalid row"):
            collector.include(root.artifact_ref, root.content_sha256)


def test_snapshot_rejects_json_larger_than_the_reader_limit(stores, monkeypatch):
    source, destination = stores
    root = source.write_json("root.json", {"value": "0123456789"})
    monkeypatch.setattr(artifact_snapshot, "MAX_CANONICAL_JSON_BYTES", 8)
    collector = ArtifactSnapshotCollector(source, destination)

    with pytest.raises(ArtifactSnapshotError, match="canonical limit"):
        collector.include(root.artifact_ref, root.content_sha256)
