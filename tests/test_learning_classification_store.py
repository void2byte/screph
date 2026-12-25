from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from learning_data import (
    ClassificationDraftStore,
    DraftContentConflictError,
    DraftRevisionConflictError,
    MediaSourceKind,
    MissingClassError,
    MissingSampleError,
    ImageClassDefinition,
    ImageSampleImport,
    ReviewState,
    SampleStateConflictError,
    UnsupportedDatasetDraftSchemaError,
    inspect_dataset_draft,
)
from project_core import ArtifactRecord


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/draft/media/{index:04d}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100 + index,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-23T10:00:00Z",
        producer="test.learning_import",
    )


def _sample(index: int) -> ImageSampleImport:
    return ImageSampleImport(
        sample_id=f"sample:{index:04d}",
        artifact=_artifact(index),
        width=640,
        height=480,
        original_name=f"image-{index:04d}.png",
        source_kind=MediaSourceKind.FOLDER,
        source_ref=f"folder:item:{index:04d}",
    )


def _draft(tmp_path: Path) -> ClassificationDraftStore:
    return ClassificationDraftStore.create(
        tmp_path / "classification.sqlite3",
        draft_id="dataset:classification-demo",
        name="Classification demo",
        description="Camera frames grouped by animal.",
    )


def test_draft_discovery_reports_legacy_schema_before_reading_new_fields(
    tmp_path: Path,
) -> None:
    database = tmp_path / "legacy-classification.sqlite3"
    ClassificationDraftStore.create(
        database,
        draft_id="dataset:legacy-classification",
        name="Legacy classification",
    ).close()
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE draft DROP COLUMN description")
        connection.execute("PRAGMA user_version = 3")

    with pytest.raises(UnsupportedDatasetDraftSchemaError) as raised:
        inspect_dataset_draft(database)

    error = raised.value
    assert error.name == "Legacy classification"
    assert error.found_version == 3
    assert error.expected_version == 4
    assert "no such column" not in str(error).lower()


def test_classification_store_pages_indexed_managed_samples(tmp_path: Path):
    with _draft(tmp_path) as store:
        revision = store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        revision = store.add_samples(
            (_sample(1), _sample(2), _sample(3)),
            expected_revision=revision,
        )

        first_page = store.list_samples(limit=2)
        second_page = store.list_samples(
            after_ordinal=first_page[-1].ordinal,
            limit=2,
        )

        assert [item.sample_id for item in first_page] == [
            "sample:0001",
            "sample:0002",
        ]
        assert [item.sample_id for item in second_page] == ["sample:0003"]
        assert first_page[0].artifact_ref == "datasets/draft/media/0001.png"
        assert first_page[0].content_sha256 == f"sha256:{1:064x}"
        assert store.summary().revision == revision
        assert store.summary().description == "Camera frames grouped by animal."
        assert store.summary().unlabeled_sample_count == 3


def test_bulk_label_is_one_revision_and_missing_ids_fail_closed(tmp_path: Path):
    with _draft(tmp_path) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:cat", "Cat", "#ef4444"),),
            expected_revision=store.revision,
        )
        revision = store.add_samples(
            (_sample(1), _sample(2), _sample(3)),
            expected_revision=revision,
        )

        change = store.set_label(
            ("sample:0001", "sample:0002", "sample:0001"),
            "class:cat",
            expected_revision=revision,
        )

        assert change.changed_count == 2
        assert change.revision_after == revision + 1
        assert store.summary().labeled_sample_count == 2
        assert [item.sample_id for item in store.list_samples(label_id="class:cat")] == [
            "sample:0001",
            "sample:0002",
        ]

        current_revision = store.revision
        with pytest.raises(MissingSampleError) as error:
            store.set_excluded(
                ("sample:0001", "sample:missing"),
                True,
                expected_revision=current_revision,
            )
        assert error.value.sample_ids == ("sample:missing",)
        assert store.revision == current_revision
        assert store.get_sample("sample:0001").state.excluded is False


def test_bulk_change_undo_redo_uses_row_state_and_new_revisions(tmp_path: Path):
    with _draft(tmp_path) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:dog", "Dog", "#3b82f6"),),
            expected_revision=store.revision,
        )
        revision = store.add_samples(
            (_sample(1), _sample(2)), expected_revision=revision
        )
        change = store.set_label(
            ("sample:0001", "sample:0002"),
            "class:dog",
            expected_revision=revision,
        )

        undone = store.restore_change(
            change,
            undo=True,
            expected_revision=store.revision,
        )
        assert undone.changed_count == 2
        assert store.summary().labeled_sample_count == 0

        redone = store.restore_change(
            change,
            undo=False,
            expected_revision=store.revision,
        )
        assert redone.changed_count == 2
        assert store.summary().labeled_sample_count == 2
        assert redone.revision_after > change.revision_after


def test_stale_revision_unknown_class_and_invalid_approval_do_not_mutate(tmp_path: Path):
    with _draft(tmp_path) as store:
        revision = store.add_samples((_sample(1),), expected_revision=store.revision)

        with pytest.raises(DraftRevisionConflictError):
            store.set_excluded(
                ("sample:0001",),
                True,
                expected_revision=revision - 1,
            )
        with pytest.raises(MissingClassError):
            store.set_label(
                ("sample:0001",),
                "class:missing",
                expected_revision=revision,
            )
        with pytest.raises(SampleStateConflictError):
            store.set_review_state(
                ("sample:0001",),
                ReviewState.APPROVED,
                expected_revision=revision,
            )

        assert store.revision == revision
        assert store.summary().approved_sample_count == 0


def test_duplicate_media_batch_is_rejected_without_partial_insert(tmp_path: Path):
    with _draft(tmp_path) as store:
        duplicate = ImageSampleImport(
            sample_id="sample:duplicate",
            artifact=_artifact(1),
            width=320,
            height=240,
            original_name="duplicate.png",
            source_kind=MediaSourceKind.IMPORT,
            source_ref="import:duplicate",
        )
        with pytest.raises(DraftContentConflictError):
            store.add_samples(
                (_sample(1), duplicate),
                expected_revision=store.revision,
            )
        assert store.summary().sample_count == 0
        assert store.revision == 1


def test_open_reuses_the_same_indexed_draft(tmp_path: Path):
    path = tmp_path / "classification.sqlite3"
    with ClassificationDraftStore.create(
        path,
        draft_id="dataset:classification-demo",
        name="Classification demo",
    ) as store:
        revision = store.add_samples((_sample(1),), expected_revision=store.revision)

    with ClassificationDraftStore.open(path) as reopened:
        assert reopened.revision == revision
        assert reopened.get_sample("sample:0001").original_name == "image-0001.png"


def test_class_statistics_follow_labels_reviews_and_exclusions(tmp_path: Path):
    with _draft(tmp_path) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_sample(1), _sample(2), _sample(3)),
            expected_revision=store.revision,
        )
        store.set_label(
            ("sample:0001", "sample:0002"),
            "class:cat",
            expected_revision=store.revision,
        )
        store.set_label(
            ("sample:0003",),
            "class:dog",
            expected_revision=store.revision,
        )
        store.set_review_state(
            ("sample:0001",),
            ReviewState.APPROVED,
            expected_revision=store.revision,
        )
        store.set_excluded(
            ("sample:0002",),
            True,
            expected_revision=store.revision,
        )

        statistics = store.class_statistics()

    assert [item.class_id for item in statistics] == ["class:cat", "class:dog"]
    assert statistics[0].sample_count == 2
    assert statistics[0].active_sample_count == 1
    assert statistics[0].approved_sample_count == 1
    assert statistics[1].sample_count == 1
    assert statistics[1].active_sample_count == 1


def test_import_batch_adds_classes_and_labeled_samples_in_one_revision(
    tmp_path: Path,
):
    with _draft(tmp_path) as store:
        before = store.revision
        labeled_sample = ImageSampleImport(
            sample_id="sample:imported",
            artifact=_artifact(90),
            width=320,
            height=240,
            original_name="imported.png",
            source_kind=MediaSourceKind.FOLDER,
            source_ref="folder:Cat/imported.png",
            initial_class_id="class:cat",
        )

        after = store.import_batch(
            classes=(ImageClassDefinition("class:cat", "Cat", "#ef4444"),),
            samples=(labeled_sample,),
            expected_revision=before,
        )

        assert after == before + 1
        assert store.revision == before + 1
        assert store.summary().labeled_sample_count == 1
        assert store.get_sample("sample:imported").state.label_id == "class:cat"
