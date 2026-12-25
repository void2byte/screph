"""Pointer publication must not roll back a concurrent writer's file."""

import os

import pytest

from project_core.safe_fs import PinnedDirectory, PinnedDirectoryError
from project_core.storage import (
    AtomicFileStore,
    AtomicStoreConflictError,
    AtomicStoreRollbackError,
    AtomicStoreRootChangedError,
)


@pytest.mark.parametrize("change", ["same_size_restored_metadata", "same_bytes_replacement", "removed"])
def test_staging_drift_preserves_the_external_pointer(tmp_path, monkeypatch, change):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.publish_pointer_bytes("heads/current.json", b"older", expected_current_digest=None)
    target = tmp_path / "heads" / "current.json"
    before = target.stat()
    original_stage = store._stage_bytes

    def stage_then_change(*args):
        temporary = original_stage(*args)
        if change == "same_size_restored_metadata":
            target.write_bytes(b"other")
            os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
            assert target.stat().st_size == before.st_size
            assert target.stat().st_mtime_ns == before.st_mtime_ns
        elif change == "same_bytes_replacement":
            foreign = tmp_path / "foreign"
            foreign.write_bytes(b"older")
            os.utime(foreign, ns=(before.st_atime_ns, before.st_mtime_ns))
            os.replace(foreign, target)
            assert target.stat().st_ino != before.st_ino
        else:
            target.unlink()
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_change)
    with pytest.raises(AtomicStoreConflictError):
        store.publish_pointer_bytes("heads/current.json", b"newer", expected_current_digest=first.content_sha256)

    if change == "removed":
        assert not target.exists()
    else:
        assert target.read_bytes() == (b"other" if change == "same_size_restored_metadata" else b"older")
    assert not list(store.coordination_root.glob("stage-*"))
    assert not list(store.coordination_root.glob("backup-*"))


def test_pointer_appearing_during_staging_is_never_overwritten(tmp_path, monkeypatch):
    store = AtomicFileStore(tmp_path.resolve())
    target = tmp_path / "heads" / "current.json"
    original_stage = store._stage_bytes

    def stage_then_create(*args):
        temporary = original_stage(*args)
        target.write_bytes(b"foreign")
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_create)
    with pytest.raises(AtomicStoreConflictError):
        store.publish_pointer_bytes("heads/current.json", b"ours", expected_current_digest=None)
    assert target.read_bytes() == b"foreign"
    assert not list(store.coordination_root.glob("stage-*"))


@pytest.mark.parametrize("change", ["target_before_backup", "target_after_backup", "backup"])
def test_backup_link_must_preserve_the_accepted_pointer(tmp_path, monkeypatch, change):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.publish_pointer_bytes("heads/current.json", b"old", expected_current_digest=None)
    target = tmp_path / "heads" / "current.json"
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"foreign")
    original_link = PinnedDirectory.link_from

    def change_while_linking(self, source, source_name, target_name):
        is_backup = self.path == store.coordination_root and target_name.startswith("backup-")
        if is_backup and change == "target_before_backup":
            os.replace(foreign, target)
        result = original_link(self, source, source_name, target_name)
        if is_backup and change in {"target_after_backup", "backup"}:
            os.replace(foreign, target if change == "target_after_backup" else self.child_path(target_name))
        return result

    monkeypatch.setattr(PinnedDirectory, "link_from", change_while_linking)
    with pytest.raises(AtomicStoreConflictError):
        store.publish_pointer_bytes("heads/current.json", b"new", expected_current_digest=first.content_sha256)
    assert target.read_bytes() == (b"old" if change == "backup" else b"foreign")
    assert not list(store.coordination_root.glob("stage-*"))
    assert not list(store.coordination_root.glob("backup-*"))


def test_failed_replace_does_not_restore_backup_over_foreign_pointer(
    tmp_path, monkeypatch
):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.publish_pointer_bytes(
        "heads/current.json", b"old", expected_current_digest=None
    )
    target = tmp_path / "heads" / "current.json"
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"foreign")
    original_replace = PinnedDirectory.replace_from

    def foreign_replace(self, source, source_name, target_name):
        if target_name == "current.json":
            os.replace(foreign, target)
            raise PinnedDirectoryError("pointer changed before replace")
        return original_replace(self, source, source_name, target_name)

    monkeypatch.setattr(PinnedDirectory, "replace_from", foreign_replace)
    with pytest.raises(AtomicStoreRootChangedError):
        store.publish_pointer_bytes(
            "heads/current.json",
            b"new",
            expected_current_digest=first.content_sha256,
        )

    assert target.read_bytes() == b"foreign"
    assert not list(store.coordination_root.glob("backup-*"))


def test_failed_link_does_not_unlink_foreign_pointer(tmp_path, monkeypatch):
    store = AtomicFileStore(tmp_path.resolve())
    target = tmp_path / "heads" / "current.json"
    original_link = PinnedDirectory.link_from

    def foreign_link(self, source, source_name, target_name):
        if target_name == "current.json":
            target.write_bytes(b"foreign")
            raise FileExistsError("pointer appeared before link")
        return original_link(self, source, source_name, target_name)

    monkeypatch.setattr(PinnedDirectory, "link_from", foreign_link)
    with pytest.raises(FileExistsError):
        store.publish_pointer_bytes(
            "heads/current.json", b"new", expected_current_digest=None
        )

    assert target.read_bytes() == b"foreign"


@pytest.mark.parametrize("had_previous", [False, True])
def test_rollback_preserves_foreign_replacement_after_publication(
    tmp_path, had_previous
):
    store = AtomicFileStore(tmp_path.resolve())
    previous_digest = None
    if had_previous:
        previous_digest = store.publish_pointer_bytes(
            "heads/current.json", b"old", expected_current_digest=None
        ).content_sha256
    target = tmp_path / "heads" / "current.json"
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"foreign")
    validation_calls = 0

    def replace_during_validation(_raw):
        nonlocal validation_calls
        validation_calls += 1
        if validation_calls == 3:
            os.replace(foreign, target)
            raise ValueError("published validation failed")

    with pytest.raises(AtomicStoreRollbackError) as caught:
        store.publish_pointer_bytes(
            "heads/current.json",
            b"new",
            expected_current_digest=previous_digest,
            validator=replace_during_validation,
        )

    assert validation_calls == 3
    assert target.read_bytes() == b"foreign"
    recovery_path = caught.value.recovery_path
    if had_previous:
        assert recovery_path is not None
        assert recovery_path.read_bytes() == b"old"
    else:
        assert recovery_path is None


def test_rollback_detects_in_place_change_even_when_metadata_is_restored(tmp_path):
    store = AtomicFileStore(tmp_path.resolve())
    previous = store.publish_pointer_bytes(
        "heads/current.json", b"older", expected_current_digest=None
    )
    target = tmp_path / "heads" / "current.json"
    validation_calls = 0

    def mutate_during_validation(_raw):
        nonlocal validation_calls
        validation_calls += 1
        if validation_calls == 3:
            original_stat = target.stat()
            target.write_bytes(b"other")
            os.utime(
                target,
                ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
            )
            raise ValueError("published validation failed")

    with pytest.raises(AtomicStoreRollbackError) as caught:
        store.publish_pointer_bytes(
            "heads/current.json",
            b"newer",
            expected_current_digest=previous.content_sha256,
            validator=mutate_during_validation,
        )

    assert target.read_bytes() == b"other"
    assert caught.value.recovery_path is not None
    assert caught.value.recovery_path.read_bytes() == b"older"


def test_rollback_rechecks_target_after_validating_backup(tmp_path, monkeypatch):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.publish_pointer_bytes("heads/current.json", b"old", expected_current_digest=None)
    target = tmp_path / "heads" / "current.json"
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"foreign")
    original_digest = store._digest_guarded_file
    validation_calls = 0
    rolling_back = False

    def reject_published(_raw):
        nonlocal validation_calls, rolling_back
        validation_calls += 1
        if validation_calls == 3:
            rolling_back = True
            raise ValueError("published validation failed")

    def replace_after_backup_digest(directory, name):
        result = original_digest(directory, name)
        if rolling_back and directory.path == store.coordination_root and name.startswith("backup-"):
            os.replace(foreign, target)
        return result

    monkeypatch.setattr(store, "_digest_guarded_file", replace_after_backup_digest)
    with pytest.raises(AtomicStoreRollbackError) as caught:
        store.publish_pointer_bytes(
            "heads/current.json", b"new", expected_current_digest=first.content_sha256,
            validator=reject_published,
        )
    assert target.read_bytes() == b"foreign"
    assert caught.value.recovery_path is not None
    assert caught.value.recovery_path.read_bytes() == b"old"
    assert not list(store.coordination_root.glob("stage-*"))
