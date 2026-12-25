from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from learning_data import (
    CorrectionDraftForkRequest,
    CorrectionDraftLineage,
    ClassificationDraftStore,
    ClassificationVersionRequest,
    DetectionDraftStore,
    DetectionVersionRequest,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    freeze_classification_version,
    freeze_detection_version,
    fork_correction_draft,
)
from project_core import ArtifactStore
from visual_authoring import GeometryBounds


@pytest.fixture
def correction_request(tmp_path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    source = tmp_path / "source.sqlite3"
    with ClassificationDraftStore.create(
        source, draft_id="dataset:source", name="Source",
    ) as store:
        store.add_classes((ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                           ImageClassDefinition("class:dog", "Dog", "#22c55e")),
                          expected_revision=store.revision)
        store.add_samples(tuple(_sample(artifacts, "source", index,
                                        label_id="class:cat" if index < 3 else "class:dog")
                                for index in range(6)), expected_revision=store.revision)
        revision = store.revision
    parent = freeze_classification_version(ClassificationVersionRequest(
        database_path=str(source), artifact_root=str(artifacts.root_dir),
        dataset_token="source", expected_revision=revision,
        validation_fraction=.34, test_fraction=.1, seed=42,
    ))
    metrics = artifacts.write_json("metrics.json", {"errors": ["sample:0"]}, producer="test")
    return CorrectionDraftForkRequest(
        source_database_path=str(source),
        destination_database_path=str(tmp_path / "child" / "draft.sqlite3"),
        artifact_root=str(artifacts.root_dir), new_draft_id="dataset:child", new_name="Child",
        lineage=_lineage(artifacts, parent, metrics, "sample:0"),
    )


def _competing_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE user_data(value TEXT)")
        connection.execute("INSERT INTO user_data VALUES ('preserve me')")


@pytest.mark.parametrize("failure", ["prepare", "publish"])
def test_correction_preserves_destination_claimed_after_initial_check(
    correction_request, monkeypatch, failure,
):
    import learning_data.correction_lineage as owner
    target = Path(correction_request.destination_database_path)
    original_link = owner.os.link
    original_metadata = owner._write_correction_metadata
    if failure == "prepare":
        def metadata(connection, request):
            _competing_database(target)
            original_metadata(connection, request)
            raise RuntimeError("preparation failed")
        monkeypatch.setattr(owner, "_write_correction_metadata", metadata)
        expected = RuntimeError
    else:
        def publish(source, destination):
            _competing_database(target)
            return original_link(source, destination)
        monkeypatch.setattr(owner.os, "link", publish)
        expected = FileExistsError
    with pytest.raises(expected):
        fork_correction_draft(correction_request)
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT value FROM user_data").fetchone() == ("preserve me",)
    assert not list(target.parent.glob(".screph-correction-*"))


def test_correction_failure_rolls_back_private_staging(correction_request, monkeypatch):
    import learning_data.correction_lineage as owner
    def fail(connection, request):
        connection.execute("UPDATE draft SET name = 'uncommitted'")
        raise RuntimeError("metadata failed")
    monkeypatch.setattr(owner, "_write_correction_metadata", fail)
    with pytest.raises(RuntimeError, match="metadata failed"):
        fork_correction_draft(correction_request)
    target = Path(correction_request.destination_database_path)
    assert not target.exists()
    assert not list(target.parent.glob(".screph-correction-*"))
    with ClassificationDraftStore.open(correction_request.source_database_path) as store:
        assert store.summary().name == "Source"


def test_correction_commit_survives_staging_cleanup_failure(correction_request, monkeypatch, caplog):
    original_unlink = Path.unlink
    def unlink(path, *args, **kwargs):
        if path.parent.name.startswith(".screph-correction-"):
            raise OSError("cleanup unavailable")
        return original_unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", unlink)
    result = fork_correction_draft(correction_request)
    with ClassificationDraftStore.open(result.database_path) as store:
        assert store.draft_id == "dataset:child"
        assert store.revision == 1 and store.correction_lineage() == result.lineage
    assert "staging cleanup failed" in caplog.text


@pytest.mark.parametrize("failure", ["source_open", "source_close"])
def test_correction_releases_all_acquired_sources(correction_request, monkeypatch, failure):
    import learning_data.correction_lineage as owner
    original_connect = sqlite3.connect
    opened, closed = [], []
    class TrackedConnection(sqlite3.Connection):
        def close(self):
            super().close()
            closed.append(self)
            if failure == "source_close" and self is opened[1]:
                raise OSError("source close failed")
    def connect(path, *args, **kwargs):
        if len(opened) == 1 and failure == "source_open":
            raise OSError("source open failed")
        connection = original_connect(path, *args, factory=TrackedConnection, **kwargs)
        opened.append(connection)
        return connection
    monkeypatch.setattr(owner.sqlite3, "connect", connect)
    with pytest.raises(OSError, match="source (open|close) failed"):
        fork_correction_draft(correction_request)
    assert set(opened) == set(closed)
    assert not Path(correction_request.destination_database_path).exists()


def _sample(artifacts: ArtifactStore, token: str, index: int, *, label_id=None):
    record = artifacts.write_bytes(
        f"datasets/{token}/media/{index}.png",
        f"image-{token}-{index}".encode("ascii"),
        media_type="image/png",
        file_ext="png",
        producer="test.correction_lineage",
    )
    return ImageSampleImport(
        sample_id=f"sample:{index}",
        artifact=record,
        width=64,
        height=48,
        original_name=f"image-{index}.png",
        source_kind=MediaSourceKind.FILE,
        source_ref=f"file:test:{token}:{index}",
        initial_class_id=label_id,
    )


def _lineage(artifacts, parent, metrics, *sample_ids) -> CorrectionDraftLineage:
    return CorrectionDraftLineage(
        parent_version_ref=parent.version_ref,
        parent_version_digest=parent.version_digest,
        evaluation_run_id="run:correction-test",
        evaluation_metrics_ref=metrics.artifact_ref,
        evaluation_metrics_digest=metrics.content_sha256,
        correction_sample_ids=tuple(sample_ids),
    )


def test_classification_correction_draft_publishes_parent_and_label_diff(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    source_path = tmp_path / "source.sqlite3"
    with ClassificationDraftStore.create(
        source_path,
        draft_id="dataset:classification-source",
        name="Classification source",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        store.add_samples(
            tuple(
                _sample(
                    artifacts,
                    "classification-source",
                    index,
                    label_id="class:cat" if index < 3 else "class:dog",
                )
                for index in range(6)
            ),
            expected_revision=store.revision,
        )
        source_revision = store.revision
    parent = freeze_classification_version(
        ClassificationVersionRequest(
            database_path=str(source_path),
            artifact_root=str(artifacts.root_dir),
            dataset_token="classification-source",
            expected_revision=source_revision,
            validation_fraction=0.34,
            test_fraction=0.1,
            seed=42,
        )
    )
    metrics = artifacts.write_json(
        "experiments/runs/correction-test/metrics.json",
        {"format": "test.metrics", "errors": [{"sample_id": "sample:0"}]},
        producer="test.correction_lineage",
    )
    child_path = tmp_path / "child" / "draft.sqlite3"
    forked = fork_correction_draft(
        CorrectionDraftForkRequest(
            source_database_path=str(source_path),
            destination_database_path=str(child_path),
            artifact_root=str(artifacts.root_dir),
            new_draft_id="dataset:classification-correction",
            new_name="Classification correction",
            lineage=_lineage(artifacts, parent, metrics, "sample:0"),
        )
    )

    with ClassificationDraftStore.open(forked.database_path) as child:
        assert child.revision == 1
        assert child.correction_lineage() == forked.lineage
        assert child.get_sample("sample:0").state.label_id == "class:cat"
        child.set_label(
            ("sample:0",),
            "class:dog",
            expected_revision=child.revision,
        )
        child_revision = child.revision
    corrected = freeze_classification_version(
        ClassificationVersionRequest(
            database_path=forked.database_path,
            artifact_root=str(artifacts.root_dir),
            dataset_token="classification-correction",
            expected_revision=child_revision,
            validation_fraction=0.34,
            test_fraction=0.1,
            seed=42,
        )
    )

    manifest = json.loads(
        artifacts.resolve_ref(corrected.version_ref).read_text("utf-8")
    )
    diff = json.loads(
        artifacts.resolve_ref(manifest["version_diff_ref"]).read_text("utf-8")
    )
    assert manifest["parent_version_ref"] == parent.version_ref
    assert manifest["parent_version_digest"] == parent.version_digest
    assert diff["summary"]["relabelled"] == 1
    assert any(
        item["kind"] == "label_changed" and item["sample_id"] == "sample:0"
        for item in diff["events"]
    )


def test_detection_correction_draft_publishes_geometry_diff(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    source_path = tmp_path / "detection-source.sqlite3"
    with DetectionDraftStore.create(
        source_path,
        draft_id="dataset:detection-source",
        name="Detection source",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        store.add_samples(
            tuple(_sample(artifacts, "detection-source", index) for index in range(4)),
            expected_revision=store.revision,
        )
        for index in range(4):
            store.add_object(
                NewDetectionObject(
                    object_id=f"object:{index}",
                    sample_id=f"sample:{index}",
                    class_id="class:cat" if index < 2 else "class:dog",
                    bounds=GeometryBounds.from_xywh(5 + index, 6, 20, 16),
                ),
                expected_revision=store.revision,
            )
        source_revision = store.revision
    parent = freeze_detection_version(
        DetectionVersionRequest(
            database_path=str(source_path),
            artifact_root=str(artifacts.root_dir),
            dataset_token="detection-source",
            expected_revision=source_revision,
            validation_fraction=0.25,
            test_fraction=0.1,
            seed=42,
        )
    )
    metrics = artifacts.write_json(
        "experiments/runs/detection-correction/metrics.json",
        {"format": "test.metrics", "errors": [{"sample_id": "sample:0"}]},
        producer="test.correction_lineage",
    )
    forked = fork_correction_draft(
        CorrectionDraftForkRequest(
            source_database_path=str(source_path),
            destination_database_path=str(
                tmp_path / "detection-child" / "draft.sqlite3"
            ),
            artifact_root=str(artifacts.root_dir),
            new_draft_id="dataset:detection-correction",
            new_name="Detection correction",
            lineage=CorrectionDraftLineage(
                parent_version_ref=parent.version_ref,
                parent_version_digest=parent.version_digest,
                evaluation_run_id="run:detection-correction",
                evaluation_metrics_ref=metrics.artifact_ref,
                evaluation_metrics_digest=metrics.content_sha256,
                correction_sample_ids=("sample:0",),
            ),
        )
    )
    with DetectionDraftStore.open(forked.database_path) as child:
        child.update_object(
            "object:0",
            bounds=GeometryBounds.from_xywh(8, 9, 19, 15),
            expected_revision=child.revision,
        )
        child_revision = child.revision
    corrected = freeze_detection_version(
        DetectionVersionRequest(
            database_path=forked.database_path,
            artifact_root=str(artifacts.root_dir),
            dataset_token="detection-correction",
            expected_revision=child_revision,
            validation_fraction=0.25,
            test_fraction=0.1,
            seed=42,
        )
    )

    manifest = json.loads(
        artifacts.resolve_ref(corrected.version_ref).read_text("utf-8")
    )
    diff = json.loads(
        artifacts.resolve_ref(manifest["version_diff_ref"]).read_text("utf-8")
    )
    assert diff["summary"]["geometry_changed"] == 1
    assert any(
        item["kind"] == "geometry_changed" and item["object_id"] == "object:0"
        for item in diff["events"]
    )


def test_correction_fork_uses_the_evaluated_snapshot_after_source_changes(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    source_path = tmp_path / "source.sqlite3"
    with ClassificationDraftStore.create(
        source_path,
        draft_id="dataset:changed-source",
        name="Changed source",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        store.add_samples(
            tuple(
                _sample(
                    artifacts,
                    "changed-source",
                    index,
                    label_id="class:cat" if index < 2 else "class:dog",
                )
                for index in range(4)
            ),
            expected_revision=store.revision,
        )
        parent_revision = store.revision
    parent = freeze_classification_version(
        ClassificationVersionRequest(
            database_path=str(source_path),
            artifact_root=str(artifacts.root_dir),
            dataset_token="changed-source",
            expected_revision=parent_revision,
            validation_fraction=0.25,
            test_fraction=0.1,
            seed=7,
        )
    )
    with ClassificationDraftStore.open(source_path) as store:
        store.set_label(
            ("sample:0",),
            "class:dog",
            expected_revision=store.revision,
        )
    metrics = artifacts.write_json(
        "experiments/runs/changed-source/metrics.json",
        {"format": "test.metrics"},
        producer="test.correction_lineage",
    )

    forked = fork_correction_draft(
        CorrectionDraftForkRequest(
            source_database_path=str(source_path),
            destination_database_path=str(
                tmp_path / "snapshot-child" / "draft.sqlite3"
            ),
            artifact_root=str(artifacts.root_dir),
            new_draft_id="dataset:snapshot-correction",
            new_name="Snapshot correction",
            lineage=_lineage(artifacts, parent, metrics, "sample:0"),
        )
    )

    with ClassificationDraftStore.open(source_path) as source:
        assert source.get_sample("sample:0").state.label_id == "class:dog"
    with ClassificationDraftStore.open(forked.database_path) as child:
        assert child.get_sample("sample:0").state.label_id == "class:cat"
