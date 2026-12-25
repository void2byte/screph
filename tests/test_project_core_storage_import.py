"""Bulk immutable import: per-file proofs kept under one pinned topology."""

import hashlib
import os

import pytest

from project_core import ArtifactStore
from project_core.paths import ArtifactPathError
from project_core.storage import AtomicStoreRootChangedError, AtomicStoreSourceChangedError
from project_core.storage_import import ImmutableImport


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _source(tmp_path, files):
    root = tmp_path / "source_artifacts"
    for ref, data in files.items():
        path = root / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def _leftover_stages(store):
    return [path.name for path in store._atomic.coordination_root.iterdir()
            if path.name.startswith("stage-")]


def test_import_copies_every_file_with_its_digest_and_record(tmp_path):
    files = {f"frames/f{index:03d}.png": bytes([index]) * (1000 + index) for index in range(40)}
    files["context/base/base.png"] = b"base screenshot"
    root = _source(tmp_path, files)
    store = ArtifactStore(tmp_path / "staging_artifacts")
    items = [ImmutableImport(f"imports/a/{ref}", ref, _digest(data), media_type="image/png",
                             file_ext="png") for ref, data in files.items()]

    records = store.import_files(root, items, producer="test.import")

    assert set(records) == {item.artifact_ref for item in items}
    for ref, data in files.items():
        target = f"imports/a/{ref}"
        assert store.read_bytes(target) == data
        assert records[target].content_sha256 == _digest(data)
        assert records[target].size_bytes == len(data)
        assert records[target].producer == "test.import"
        # A copy, never a second name of the source file.
        assert (store.root_dir / target).stat().st_nlink == 1
        assert (root / ref).stat().st_nlink == 1
    assert _leftover_stages(store) == []


def test_import_never_overwrites_an_existing_artifact(tmp_path):
    root = _source(tmp_path, {"a.bin": b"new bytes"})
    store = ArtifactStore(tmp_path / "staging_artifacts")
    store.write_bytes("a.bin", b"existing bytes")

    with pytest.raises(FileExistsError):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"new bytes"))])

    assert store.read_bytes("a.bin") == b"existing bytes"
    assert _leftover_stages(store) == []


def test_import_publishes_nothing_for_a_source_with_other_bytes(tmp_path):
    root = _source(tmp_path, {"a.bin": b"changed on disk"})
    store = ArtifactStore(tmp_path / "staging_artifacts")

    with pytest.raises(AtomicStoreSourceChangedError, match="digest"):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"declared bytes"))])

    assert not store.has_artifact("a.bin")
    assert _leftover_stages(store) == []


def test_import_rejects_missing_sources_and_invalid_records_before_publishing(tmp_path):
    root = _source(tmp_path, {"a.bin": b"a"})
    store = ArtifactStore(tmp_path / "staging_artifacts")
    with pytest.raises(ArtifactPathError, match="unavailable"):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"a")),
                                  ImmutableImport("b.bin", "b.bin", _digest(b"b"))])
    with pytest.raises(ValueError, match="media_type"):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"a"),
                                                  media_type="Not A Type")])
    with pytest.raises(ArtifactPathError, match="absolute"):
        store.import_files("relative/root", [ImmutableImport("a.bin", "a.bin", _digest(b"a"))])
    assert not store.has_artifact("a.bin")


def test_cancellation_stops_dispatch_and_propagates_unchanged(tmp_path):
    files = {f"f{index:03d}.bin": bytes([index]) * 64 for index in range(30)}
    root = _source(tmp_path, files)
    store = ArtifactStore(tmp_path / "staging_artifacts")
    calls = []

    class Superseded(Exception):
        pass

    def check_current():
        calls.append(1)
        if len(calls) > 3:
            raise Superseded()

    with pytest.raises(Superseded):
        store.import_files(root, [ImmutableImport(ref, ref, _digest(data)) for ref, data in files.items()],
                           workers=2, check_current=check_current)

    published = [ref for ref in files if store.has_artifact(ref)]
    assert len(published) <= 3
    for ref in published:
        assert store.read_bytes(ref) == files[ref]
    assert _leftover_stages(store) == []


def test_a_replaced_store_root_fails_the_import(tmp_path):
    root = _source(tmp_path, {"a.bin": b"a"})
    store = ArtifactStore(tmp_path / "staging_artifacts")
    store.root_dir.rename(tmp_path / "moved_artifacts")
    (tmp_path / "staging_artifacts").mkdir()

    with pytest.raises(AtomicStoreRootChangedError):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"a"))])

    assert not (tmp_path / "staging_artifacts" / "a.bin").exists()
    assert not (tmp_path / "moved_artifacts" / "a.bin").exists()


def test_import_inside_a_pinned_batch_is_refused(tmp_path):
    root = _source(tmp_path, {"a.bin": b"a"})
    store = ArtifactStore(tmp_path / "staging_artifacts")
    with store.pinned_batch():
        with pytest.raises(RuntimeError, match="pinned store batch"):
            store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"a"))])


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs a privilege on Windows")
def test_a_linked_source_is_refused(tmp_path):
    root = _source(tmp_path, {"real.bin": b"secret"})
    (root / "a.bin").symlink_to(root / "real.bin")
    store = ArtifactStore(tmp_path / "staging_artifacts")
    with pytest.raises(Exception):
        store.import_files(root, [ImmutableImport("a.bin", "a.bin", _digest(b"secret"))])
    assert not store.has_artifact("a.bin")
