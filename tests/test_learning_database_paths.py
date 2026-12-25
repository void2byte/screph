import pytest

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    inspect_dataset_draft,
)
from learning_data.dataset_version import write_sqlite_draft_snapshot
from project_core import ArtifactStore


@pytest.mark.parametrize(
    "store_type",
    [ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore],
)
def test_dataset_reopen_discovery_and_snapshot_preserve_literal_path(
    tmp_path, store_type
):
    root = tmp_path / "Учебный проект #1 %20"
    root.mkdir()
    path = root / "draft.sqlite3"
    with store_type.create(path, draft_id="dataset:paths", name="Paths") as store:
        revision = store.revision
    with store_type.open(path) as reopened:
        assert reopened.revision == revision
    identity = inspect_dataset_draft(path)
    assert identity.draft_id == "dataset:paths"
    artifacts = ArtifactStore(root / "artifacts")
    snapshot = write_sqlite_draft_snapshot(
        artifacts,
        "snapshots/draft.sqlite3",
        path,
        expected_draft_id=identity.draft_id,
        expected_revision=revision,
        producer="test",
    )
    copied = inspect_dataset_draft(artifacts.resolve_ref(snapshot.artifact_ref))
    assert copied.draft_id == identity.draft_id
    assert copied.revision == revision
