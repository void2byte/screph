"""Save keeps every published CV reference image of a project."""
import hashlib

import pytest

from project_core.storage import ArtifactStore
from screen_selector.cv import reference_assets
from screen_selector.cv.reference_assets import PREFIX, artifact_ref, preserve_reference_inventory
from screen_selector.selector.persistence.write_report import WriteReport


def _publish(store, count):
    refs = []
    for index in range(count):
        data = b"reference-%d" % index
        ref = artifact_ref(PREFIX + hashlib.sha256(data).hexdigest())
        store.write_bytes(ref, data, media_type="image/png", file_ext="png")
        refs.append((ref, data))
    return refs


def _preserve(project_dir, destination):
    preserve_reference_inventory(source_project_dir=str(project_dir), source_artifact_root_rel="p_artifacts",
                                 destination_store=destination, write_report=WriteReport.create())


def test_markup_project_with_more_than_128_references_saves(tmp_path):
    refs = _publish(ArtifactStore(tmp_path / "p_artifacts"), 130)
    destination = ArtifactStore(tmp_path / "next")

    _preserve(tmp_path, destination)

    assert all(destination.read_bytes(ref) == data for ref, data in refs)


def test_inventory_has_no_project_wide_count_or_size_limit():
    # Save must never fail over the project's own references; only one
    # reference's read and decode are bounded.
    assert not hasattr(reference_assets, "MAX_INVENTORY_FILES")
    assert not hasattr(reference_assets, "MAX_INVENTORY_BYTES")
    assert reference_assets.MAX_BYTES and reference_assets.MAX_PIXELS


def test_foreign_file_in_inventory_is_refused_without_copying(tmp_path):
    _publish(ArtifactStore(tmp_path / "p_artifacts"), 2)
    (tmp_path / "p_artifacts" / "cv" / "reference_images" / "notes.txt").write_text("x", encoding="utf-8")
    destination = ArtifactStore(tmp_path / "next")

    with pytest.raises(ValueError, match="cv.reference_inventory_invalid"):
        _preserve(tmp_path, destination)
