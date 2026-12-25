"""Immutable rollback may remove only the file published by this operation."""

import os

import pytest

from project_core import AtomicFileStore, AtomicStoreRollbackError, sha256_bytes
from project_core.safe_fs import PinnedDirectory


@pytest.fixture(params=["bytes", "file"])
def publication(tmp_path, request):
    store = AtomicFileStore((tmp_path / "store").resolve())
    target = tmp_path / "store" / "artifacts" / "item.bin"
    source = tmp_path / "source.bin"
    source.write_bytes(b"owned")

    def create():
        if request.param == "bytes":
            return store.create_immutable_bytes("artifacts/item.bin", b"owned")
        return store.create_immutable_file("artifacts/item.bin", source)

    return store, target, create


def _fail_after_publication(monkeypatch, target, mutate=lambda: None):
    original_fsync = PinnedDirectory.fsync
    failed = False

    def fsync(self):
        nonlocal failed
        if self.path == target.parent and target.exists() and not failed:
            failed = True
            mutate()
            raise OSError("injected publication failure")
        return original_fsync(self)

    monkeypatch.setattr(PinnedDirectory, "fsync", fsync)


def test_failed_link_preserves_foreign_artifact(publication, monkeypatch):
    store, target, create = publication
    original_link = PinnedDirectory.link_from

    def link(self, source, source_name, target_name):
        if self.path == target.parent and target_name == target.name:
            target.write_bytes(b"other")
            raise FileExistsError("another writer created the artifact")
        return original_link(self, source, source_name, target_name)

    monkeypatch.setattr(PinnedDirectory, "link_from", link)
    with pytest.raises(FileExistsError):
        create()

    assert target.read_bytes() == b"other"
    assert not list(store.coordination_root.glob("stage-*"))


@pytest.mark.parametrize(
    "mutation", ["replace", "replace_same_bytes", "in_place", "directory"]
)
def test_rollback_preserves_changed_artifact(
    publication, monkeypatch, tmp_path, mutation
):
    store, target, create = publication
    foreign_bytes = b"owned" if mutation == "replace_same_bytes" else b"other"
    foreign = tmp_path / "foreign.bin"
    foreign.write_bytes(foreign_bytes)

    def mutate():
        if mutation == "in_place":
            previous = target.stat()
            target.write_bytes(foreign_bytes)
            os.utime(target, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            current = target.stat()
            assert (current.st_ino, current.st_size, current.st_mtime_ns) == (
                previous.st_ino, previous.st_size, previous.st_mtime_ns
            )
        elif mutation == "directory":
            target.unlink()
            target.mkdir()
        else:
            os.replace(foreign, target)

    _fail_after_publication(monkeypatch, target, mutate)
    with pytest.raises(AtomicStoreRollbackError) as caught:
        create()

    assert caught.value.recovery_path is None
    if mutation == "directory":
        assert target.is_dir()
    else:
        assert target.read_bytes() == foreign_bytes
    assert not list(store.coordination_root.glob("stage-*"))


def test_verified_rollback_removes_own_artifact_and_allows_retry(publication, monkeypatch):
    store, target, create = publication
    _fail_after_publication(monkeypatch, target)
    with pytest.raises(OSError, match="injected publication failure"):
        create()

    assert not target.exists()
    assert not list(store.coordination_root.glob("stage-*"))
    record = create()
    assert target.read_bytes() == b"owned"
    assert record.content_sha256 == sha256_bytes(b"owned")


def test_rollback_unlink_failure_reports_unverified_state(publication, monkeypatch):
    store, target, create = publication
    original_unlink = PinnedDirectory.unlink

    def unlink(self, name, *, missing_ok=False):
        if self.path == target.parent and name == target.name:
            raise PermissionError("injected rollback failure")
        return original_unlink(self, name, missing_ok=missing_ok)

    monkeypatch.setattr(PinnedDirectory, "unlink", unlink)
    _fail_after_publication(monkeypatch, target)
    with pytest.raises(AtomicStoreRollbackError) as caught:
        create()

    assert isinstance(caught.value.__cause__, PermissionError)
    assert target.read_bytes() == b"owned"
    assert not list(store.coordination_root.glob("stage-*"))


def test_rollback_preserves_replacement_arriving_during_digest_check(
    publication, monkeypatch, tmp_path
):
    store, target, create = publication
    foreign = tmp_path / "foreign.bin"
    foreign.write_bytes(b"owned")
    original_digest = store._digest_guarded_file

    def digest(directory, name):
        result = original_digest(directory, name)
        if directory.path == target.parent and name == target.name:
            os.replace(foreign, target)
        return result

    monkeypatch.setattr(store, "_digest_guarded_file", digest)
    _fail_after_publication(monkeypatch, target)
    with pytest.raises(AtomicStoreRollbackError):
        create()

    assert target.read_bytes() == b"owned"
    assert not foreign.exists()
    assert not list(store.coordination_root.glob("stage-*"))
