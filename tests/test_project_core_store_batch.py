"""Resource ownership when a pinned batch cannot start or is nested."""

import pytest

from project_core import ArtifactStore, LockUnavailableError
from project_core import storage_batch


def test_failed_batch_entry_releases_directory_and_allows_a_fresh_batch(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path / "artifacts")

    def refuse_lock(_lock):
        raise LockUnavailableError("injected busy topology lock")

    with monkeypatch.context() as patch:
        patch.setattr(storage_batch.AdvisoryFileLock, "acquire", refuse_lock)
        with pytest.raises(LockUnavailableError, match="busy topology"):
            with store.pinned_batch():
                pytest.fail("the failed batch must not run its body")

    coordination = store._atomic.coordination_root
    renamed = coordination.with_name(coordination.name + "-released")
    coordination.rename(renamed)
    renamed.rename(coordination)
    with store.pinned_batch():
        record = store.write_bytes("result.bin", b"recovered")
    assert store.current_digest(record.artifact_ref) == record.content_sha256


def test_rejected_nested_batch_leaves_outer_batch_usable(tmp_path):
    store = ArtifactStore(tmp_path / "artifacts")
    with store.pinned_batch():
        with pytest.raises(RuntimeError, match="Nested"):
            with store.pinned_batch():
                pytest.fail("the nested batch must not run its body")
        store.write_bytes("result.bin", b"outer batch")
        assert store.read_bytes("result.bin") == b"outer batch"
    store.root_dir.rename(tmp_path / "released")
