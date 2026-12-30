from pathlib import Path

import pytest

from project_core.paths import project_artifact_dir
from screen_selector.selector.persistence.project_artifact_storage_preparer import (
    ProjectArtifactStoragePreparer as Storage,
)


def _prepare(directory: Path, *, name="project", new=False):
    canonical = directory / f"{name}.json"
    active = directory / f"{name}_artifacts"
    if not new:
        canonical.write_bytes(b'{"revision":"before"}')
        (active / "modules").mkdir(parents=True)
        (active / "modules/helper.py").write_bytes(b"before")
        (active / "old.txt").write_bytes(b"old")
    storage = Storage.prepare_for_save(str(canonical))
    (Path(storage.staging_dir_path) / "new.txt").write_bytes(b"new")
    temporary = directory / "next.json"
    temporary.write_bytes(b'{"revision":"after"}')
    return canonical, active, storage, temporary


def _recover(storage):
    Storage.recover_interrupted_publication(
        canonical_path=storage.canonical_path, artifact_dir_path=storage.artifact_dir_path,
    )


@pytest.mark.parametrize("commit", [False, True])
def test_changes_after_staging_survive_publication_and_recovery(tmp_path, commit):
    canonical, active, storage, temporary = _prepare(tmp_path)
    modules = active / "modules"
    (modules / "helper.py").write_bytes(b"edited before publish")
    (modules / "draft.py").write_bytes(b"created before publish")
    Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary, canonical_verified=True)
    if commit:
        temporary.replace(canonical)
    _recover(storage)
    assert (modules / "helper.py").read_bytes() == b"edited before publish"
    assert (modules / "draft.py").read_bytes() == b"created before publish"
    assert (active / "new.txt").exists() is commit
    assert (active / "old.txt").exists() is not commit


@pytest.mark.parametrize("recover", [False, True])
def test_external_changes_during_publication_survive_rollback(tmp_path, recover):
    _, active, storage, temporary = _prepare(tmp_path)
    modules = active / "modules"
    (modules / "deleted.py").write_bytes(b"remove me")
    Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    (modules / "helper.py").write_bytes(b"edited during publication")
    (modules / "draft.py").write_bytes(b"created during publication")
    (modules / "deleted.py").unlink(missing_ok=True)
    if recover:
        _recover(storage)
    else:
        Storage.rollback_published_storage(storage)
    assert (modules / "helper.py").read_bytes() == b"edited during publication"
    assert (modules / "draft.py").read_bytes() == b"created during publication"
    assert not (modules / "deleted.py").exists()
    assert (active / "old.txt").exists()
    assert not (active / "new.txt").exists()


def test_rollback_of_first_save_keeps_new_external_modules(tmp_path):
    _, active, storage, temporary = _prepare(tmp_path, new=True)
    Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    (active / "modules").mkdir()
    (active / "modules/external").write_bytes(b"external")
    _recover(storage)
    assert (active / "modules/external").read_bytes() == b"external"
    assert not (active / "new.txt").exists()


def test_failed_migration_retains_live_copy_without_shadowing_original(tmp_path, caplog):
    canonical, earlier, storage, temporary = _prepare(tmp_path, name="Проект")
    active = Path(storage.artifact_dir_path)
    assert active != earlier
    Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    (active / "modules/helper.py").write_bytes(b"edited migration")
    _recover(storage)
    assert project_artifact_dir(canonical) == earlier
    assert (earlier / "modules/helper.py").read_bytes() == b"before"
    saved, = tmp_path.glob(f"{active.name}.__recovered-*")
    assert (saved / "modules/helper.py").read_bytes() == b"edited migration"
    assert str(saved) in caplog.text


@pytest.mark.parametrize("commit", [False, True])
def test_conflicting_modules_keep_both_roots_and_journal(tmp_path, commit):
    canonical, active, storage, temporary = _prepare(tmp_path)
    previous = Path(Storage.previous_artifact_storage_path(storage.artifact_dir_path))
    marker = Storage.publication_marker_path(storage.artifact_dir_path)
    Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary, canonical_verified=True)
    if commit:
        temporary.replace(canonical)
    (previous / "modules").mkdir()
    (previous / "modules/helper.py").write_bytes(b"other")
    with pytest.raises(RuntimeError, match="module"):
        _recover(storage)
    assert marker.exists()
    assert (previous / "modules/helper.py").read_bytes() == b"other"
    assert (active / "modules/helper.py").read_bytes() == b"before"
    (previous / "modules").rename(tmp_path / "other")
    _recover(storage)
    assert not marker.exists()
    assert (active / "modules/helper.py").read_bytes() == b"before"
    assert (active / "new.txt").exists() is commit


def test_external_modules_created_between_root_and_module_rename_are_not_replaced(
    tmp_path, monkeypatch,
):
    _, active, storage, temporary = _prepare(tmp_path)
    previous = Path(Storage.previous_artifact_storage_path(storage.artifact_dir_path))
    marker = Storage.publication_marker_path(storage.artifact_dir_path)
    rename = Storage._safe_rename

    def create_external_modules(source, target):
        rename(source, target)
        if source == Path(storage.staging_dir_path):
            (active / "modules").mkdir()
            (active / "modules/helper.py").write_bytes(b"external")

    monkeypatch.setattr(Storage, "_safe_rename", staticmethod(create_external_modules))
    with pytest.raises(RuntimeError, match="Conflicting module paths"):
        Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    assert marker.exists()
    assert (active / "modules/helper.py").read_bytes() == b"external"
    assert (previous / "modules/helper.py").read_bytes() == b"before"
    (active / "modules").rename(tmp_path / "external")
    _recover(storage)
    assert not marker.exists()
    assert (active / "modules/helper.py").read_bytes() == b"before"


@pytest.mark.parametrize("stage", ["publish", "rollback"])
def test_failed_module_transfer_can_be_retried_without_data_loss(tmp_path, monkeypatch, stage):
    _, active, storage, temporary = _prepare(tmp_path)
    marker = Storage.publication_marker_path(storage.artifact_dir_path)
    rename = Storage._safe_rename

    def deny_modules(source, target):
        if source.name == "modules":
            raise PermissionError("busy modules")
        rename(source, target)

    if stage == "rollback":
        Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    (active / "modules/helper.py").write_bytes(b"edited")
    with monkeypatch.context() as patch:
        patch.setattr(Storage, "_safe_rename", staticmethod(deny_modules))
        with pytest.raises(PermissionError, match="busy modules"):
            if stage == "publish":
                Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
            else:
                Storage.rollback_published_storage(storage)
    assert marker.exists() is (stage == "rollback")
    _recover(storage)
    assert (active / "modules/helper.py").read_bytes() == b"edited"
    assert (active / "old.txt").exists()
    assert not marker.exists()


@pytest.mark.parametrize("pause", ["before_rotation", "after_rotation", "before_transfer", "after_transfer"])
def test_recovery_between_renames_keeps_modules_even_without_old_json(tmp_path, monkeypatch, pause):
    canonical, active, storage, temporary = _prepare(tmp_path)
    canonical.unlink()
    rename = Storage._safe_rename

    class Interrupted(BaseException):
        pass

    def interrupt(source, target):
        if (pause == "before_rotation" and source == active
                or pause == "before_transfer" and source.name == "modules"):
            raise Interrupted()
        rename(source, target)
        if (pause == "after_rotation" and source == active
                or pause == "after_transfer" and source.name == "modules"):
            raise Interrupted()

    with monkeypatch.context() as patch:
        patch.setattr(Storage, "_safe_rename", staticmethod(interrupt))
        with pytest.raises(Interrupted):
            Storage.publish_prepared_storage(storage, canonical_tmp_path=temporary)
    _recover(storage)
    assert (active / "modules/helper.py").read_bytes() == b"before"
    assert (active / "old.txt").exists()
    assert not (active / "new.txt").exists()
