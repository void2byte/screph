"""Frozen project publication rejects invalid contributions without residue."""

from dataclasses import replace
from pathlib import Path

import pytest

from project_core import (
    FrozenProjectSnapshotError,
    ProjectModuleSnapshotContribution,
    export_frozen_project_snapshot,
    sha256_bytes,
)


def _contribution(context):
    record = context.artifacts.write_json("module/catalog.json", {"revision": 1})
    return ProjectModuleSnapshotContribution(
        module_id="test.catalog", module_contract_version="1.0.0", owner_id="test",
        artifact_ref=record.artifact_ref, content_sha256=record.content_sha256,
        materiality="material", observed_at=context.created_at,
        observed_generation={"revision": 1},
    )


@pytest.mark.parametrize("fault", ["duplicate", "missing", "digest", "revision"])
def test_invalid_contribution_never_publishes_and_cleans_staging(tmp_path, fault):
    destination = tmp_path / "snapshot"
    retained = []

    def owner(context):
        contribution = _contribution(context)
        retained.append(contribution)
        if fault == "missing":
            return replace(contribution, artifact_ref="module/missing.json")
        if fault == "digest":
            return replace(contribution, content_sha256=sha256_bytes(b"not the catalog"))
        return contribution

    freezers = (owner, lambda _context: retained[0]) if fault == "duplicate" else (owner,)
    with pytest.raises(FrozenProjectSnapshotError):
        export_frozen_project_snapshot(
            destination, project_id="project:test", module_freezers=freezers,
            project_revision=2 if fault == "revision" else 1,
        )

    assert not destination.exists()
    assert not list(tmp_path.glob(".snapshot-*"))


def test_existing_snapshot_is_preserved_before_any_owner_is_called(tmp_path):
    destination = tmp_path / "snapshot"
    destination.mkdir()
    marker = destination / "user-file.txt"
    marker.write_text("keep me", encoding="utf-8")

    def owner(_context):
        pytest.fail("an existing destination must be rejected before freezing")

    with pytest.raises(FileExistsError):
        export_frozen_project_snapshot(
            destination, project_id="project:test", module_freezers=(owner,),
        )

    assert marker.read_text(encoding="utf-8") == "keep me"
    assert not list(tmp_path.glob(".snapshot-*"))


def test_published_snapshot_receipt_needs_no_further_destination_reads(tmp_path, monkeypatch):
    import project_core.frozen_snapshot as owner
    destination = tmp_path / "snapshot"
    original_replace, original_resolve = owner.os.replace, Path.resolve
    committed = []
    def publish(source, target):
        result = original_replace(source, target)
        if Path(target) == destination:
            committed.append(True)
        return result
    def resolve(path, *args, **kwargs):
        if committed and path == destination:
            raise OSError("postcommit path observation failed")
        return original_resolve(path, *args, **kwargs)
    monkeypatch.setattr(owner.os, "replace", publish)
    monkeypatch.setattr(Path, "resolve", resolve)
    receipt = export_frozen_project_snapshot(
        destination, project_id="00000000-0000-4000-8000-000000000501",
        module_freezers=(_contribution,),
    )
    assert receipt.directory == str(destination)
    assert Path(receipt.project_path).is_file()
    assert Path(receipt.snapshot_manifest_path).is_file()
