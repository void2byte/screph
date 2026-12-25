from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from learning_data import (
    BinaryInstanceMask,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewSegmentationInstance,
    SegmentationContentConflict,
    SegmentationDraftRevisionConflict,
    SegmentationDraftSchemaError,
    SegmentationDraftStore,
    SegmentationReviewState,
    SegmentationSceneDisposition,
    encode_source_evidence_link,
)
from project_core import ArtifactRecord


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/segmentation/media/{index:04d}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100 + index,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-24T10:00:00Z",
        producer="test.learning_segmentation",
    )


def _sample(index: int, *, source_ref: str | None = None) -> ImageSampleImport:
    return ImageSampleImport(
        sample_id=f"sample:{index:04d}",
        artifact=_artifact(index),
        width=8,
        height=6,
        original_name=f"image-{index:04d}.png",
        source_kind=MediaSourceKind.FILE,
        source_ref=source_ref or f"file:item:{index:04d}",
    )


def _mask(*indices: int) -> BinaryInstanceMask:
    return BinaryInstanceMask.from_foreground_indices(
        width=8,
        height=6,
        indices=indices,
    )


def _store(tmp_path: Path) -> SegmentationDraftStore:
    store = SegmentationDraftStore.create(
        tmp_path / "segmentation.sqlite3",
        draft_id="dataset:segmentation-demo",
        name="Segmentation demo",
        description="Pixel-accurate animal silhouettes.",
    )
    revision = store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples((_sample(1), _sample(2)), expected_revision=revision)
    return store


def test_segmentation_store_round_trips_canonical_mask(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        assert store.summary().description == "Pixel-accurate animal silhouettes."
        created = store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:first",
                sample_id="sample:0001",
                class_id="class:cat",
                mask=_mask(10, 11, 18, 19),
            ),
            expected_revision=store.revision,
        )

        assert created.mask.foreground_indices() == (10, 11, 18, 19)
        assert created.mask.bounds.as_tuple() == (2.0, 1.0, 4.0, 3.0)
        assert created.mask_sha256.startswith("sha256:")
        assert created.mask_revision == 1
        sample = store.get_sample("sample:0001")
        assert sample.state.instance_count == 1
        assert sample.state.disposition is SegmentationSceneDisposition.ANNOTATED
        assert store.summary().instance_count == 1


def test_segmentation_sample_pages_apply_workflow_filters(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:filtered",
                sample_id="sample:0001",
                class_id="class:cat",
                mask=_mask(1, 2, 9, 10),
            ),
            expected_revision=store.revision,
        )
        store.update_sample_workflow(
            "sample:0001",
            review_state=SegmentationReviewState.NEEDS_REVIEW,
            expected_revision=store.revision,
        )
        store.update_sample_workflow(
            "sample:0002",
            excluded=True,
            expected_revision=store.revision,
        )

        assert tuple(
            item.sample_id
            for item in store.list_samples(
                disposition=SegmentationSceneDisposition.ANNOTATED,
                review_state=SegmentationReviewState.NEEDS_REVIEW,
                excluded=False,
            )
        ) == ("sample:0001",)
        assert tuple(
            item.sample_id
            for item in store.list_samples(
                disposition=SegmentationSceneDisposition.UNANNOTATED,
                excluded=True,
            )
        ) == ("sample:0002",)
        assert store.list_samples(
            disposition=SegmentationSceneDisposition.EMPTY,
        ) == ()


def test_segmentation_store_rejects_wrong_mask_dimensions_atomically(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        revision = store.revision
        wrong = BinaryInstanceMask.from_foreground_indices(
            width=4,
            height=3,
            indices=(0,),
        )

        with pytest.raises(ValueError, match="do not match"):
            store.add_instance(
                NewSegmentationInstance(
                    instance_id="instance:wrong-size",
                    sample_id="sample:0001",
                    class_id="class:cat",
                    mask=wrong,
                ),
                expected_revision=revision,
            )

        assert store.revision == revision
        assert store.list_instances("sample:0001") == ()


def test_segmentation_store_adds_and_deletes_proposal_batch_atomically(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        revision = store.revision
        created = store.add_instances(
            (
                NewSegmentationInstance(
                    instance_id="instance:batch-one",
                    sample_id="sample:0001",
                    class_id="class:cat",
                    mask=_mask(1, 2),
                ),
                NewSegmentationInstance(
                    instance_id="instance:batch-two",
                    sample_id="sample:0001",
                    class_id="class:dog",
                    mask=_mask(20, 21),
                ),
            ),
            expected_revision=revision,
        )

        assert store.revision == revision + 1
        assert [item.ordinal for item in created] == [0, 1]
        deleted = store.delete_instances(
            (item.instance_id for item in created),
            expected_revision=store.revision,
        )
        assert deleted == created
        assert store.list_instances("sample:0001") == ()
        assert (
            store.get_sample("sample:0001").state.disposition
            is SegmentationSceneDisposition.UNANNOTATED
        )


def test_segmentation_instance_mask_and_class_update_is_atomic(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        created = store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:editable",
                sample_id="sample:0001",
                class_id="class:cat",
                mask=_mask(10, 11),
            ),
            expected_revision=store.revision,
        )
        change = store.update_instance(
            created.instance_id,
            class_id="class:dog",
            mask=_mask(10, 11, 12, 18),
            expected_revision=store.revision,
        )

        assert change.before.class_id == "class:cat"
        assert change.after.class_id == "class:dog"
        assert change.after.mask.area == 4
        assert change.after.mask_revision == created.mask_revision + 1
        assert change.revision_after == change.revision_before + 1

        revision = store.revision
        unchanged = store.update_instance(
            created.instance_id,
            class_id="class:dog",
            mask=change.after.mask,
            expected_revision=revision,
        )
        assert not unchanged.changed
        assert store.revision == revision


def test_segmentation_instance_delete_and_restore_support_undo(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        created = store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:undo",
                sample_id="sample:0001",
                class_id="class:dog",
                mask=_mask(1, 2, 9, 10),
            ),
            expected_revision=store.revision,
        )
        deleted = store.delete_instance(
            created.instance_id,
            expected_revision=store.revision,
        )
        assert (
            store.get_sample("sample:0001").state.disposition
            is SegmentationSceneDisposition.UNANNOTATED
        )

        restored = store.add_instance(
            deleted.as_new(),
            expected_revision=store.revision,
        )
        assert restored.mask == created.mask
        assert restored.class_id == created.class_id


def test_segmentation_empty_scene_review_and_revision_are_explicit(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        revision = store.revision
        store.set_scene_disposition(
            "sample:0002",
            SegmentationSceneDisposition.EMPTY,
            expected_revision=revision,
        )
        with pytest.raises(SegmentationDraftRevisionConflict):
            store.set_scene_disposition(
                "sample:0001",
                SegmentationSceneDisposition.EMPTY,
                expected_revision=revision,
            )
        with pytest.raises(SegmentationContentConflict, match="fully annotated"):
            store.update_sample_workflow(
                "sample:0001",
                review_state=SegmentationReviewState.APPROVED,
                expected_revision=store.revision,
            )

        approved = store.update_sample_workflow(
            "sample:0002",
            review_state=SegmentationReviewState.APPROVED,
            expected_revision=store.revision,
        )
        assert approved.after.review_state is SegmentationReviewState.APPROVED


def test_segmentation_class_source_groups_count_independent_sources(
    tmp_path: Path,
) -> None:
    def evidence_ref(entry: int, group: str) -> str:
        return encode_source_evidence_link(
            "datasets/source-evidence.json",
            f"sha256:{99:064x}",
            f"entry:{entry}",
            group,
        )

    with SegmentationDraftStore.create(
        tmp_path / "groups.sqlite3",
        draft_id="dataset:groups",
        name="Groups",
    ) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:cat", "Cat", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _sample(1, source_ref=evidence_ref(1, "source-group:shared")),
                _sample(2, source_ref=evidence_ref(2, "source-group:shared")),
                _sample(
                    3,
                    source_ref=evidence_ref(3, "source-group:independent"),
                ),
            ),
            expected_revision=revision,
        )
        for index in (1, 2, 3):
            store.add_instance(
                NewSegmentationInstance(
                    instance_id=f"instance:{index}",
                    sample_id=f"sample:{index:04d}",
                    class_id="class:cat",
                    mask=_mask(index),
                ),
                expected_revision=store.revision,
            )

        assert store.class_source_group_counts() == {"class:cat": 2}


def test_segmentation_store_detects_corrupt_mask_bytes(tmp_path: Path) -> None:
    path = tmp_path / "segmentation.sqlite3"
    with _store(tmp_path) as store:
        store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:corrupt",
                sample_id="sample:0001",
                class_id="class:cat",
                mask=_mask(1, 2),
            ),
            expected_revision=store.revision,
        )

    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "UPDATE instances SET mask_payload = ? WHERE instance_id = ?",
            (sqlite3.Binary(b"corrupt"), "instance:corrupt"),
        )
        connection.commit()
    finally:
        connection.close()

    with SegmentationDraftStore.open(path) as store:
        with pytest.raises(SegmentationDraftSchemaError, match="digest mismatch"):
            store.get_instance("instance:corrupt")
