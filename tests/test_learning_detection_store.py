from __future__ import annotations

from pathlib import Path

import pytest

from learning_data import (
    DetectionContentConflict,
    DetectionDraftRevisionConflict,
    DetectionDraftStore,
    DetectionReviewState,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    SceneDisposition,
)
from project_core import ArtifactRecord
from visual_authoring import GeometryBounds


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/detection/media/{index:04d}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100 + index,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-23T10:00:00Z",
        producer="test.learning_detection",
    )


def _sample(index: int) -> ImageSampleImport:
    return ImageSampleImport(
        sample_id=f"sample:{index:04d}",
        artifact=_artifact(index),
        width=640,
        height=480,
        original_name=f"image-{index:04d}.png",
        source_kind=MediaSourceKind.FILE,
        source_ref=f"file:item:{index:04d}",
    )


def _store(tmp_path: Path) -> DetectionDraftStore:
    store = DetectionDraftStore.create(
        tmp_path / "detection.sqlite3",
        draft_id="dataset:detection-demo",
        name="Detection demo",
        description="Objects visible on the conveyor.",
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


def test_detection_store_creates_source_bounded_objects(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        assert store.summary().description == "Objects visible on the conveyor."
        created = store.add_object(
            NewDetectionObject(
                object_id="object:first",
                sample_id="sample:0001",
                class_id="class:cat",
                bounds=GeometryBounds.from_xywh(10, 20, 100, 80),
            ),
            expected_revision=store.revision,
        )

        assert created.bounds.to_bbox_payload() == {
            "x": 10,
            "y": 20,
            "w": 100,
            "h": 80,
        }
        assert store.get_sample("sample:0001").state.object_count == 1
        assert store.get_sample("sample:0001").state.disposition is SceneDisposition.ANNOTATED
        summary = store.summary()
        assert summary.object_count == 1
        assert summary.annotated_sample_count == 1
        assert summary.unannotated_sample_count == 1


def test_detection_store_rejects_out_of_bounds_without_advancing_revision(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        revision = store.revision
        with pytest.raises(ValueError, match="exceeds source image bounds"):
            store.add_object(
                NewDetectionObject(
                    object_id="object:outside",
                    sample_id="sample:0001",
                    class_id="class:cat",
                    bounds=GeometryBounds.from_xywh(620, 20, 40, 80),
                ),
                expected_revision=revision,
            )

        assert store.revision == revision
        assert store.list_objects("sample:0001") == ()


def test_detection_object_delete_and_restore_support_undo(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        created = store.add_object(
            NewDetectionObject(
                object_id="object:undo",
                sample_id="sample:0001",
                class_id="class:dog",
                bounds=GeometryBounds.from_xywh(1, 2, 30, 40),
            ),
            expected_revision=store.revision,
        )
        deleted = store.delete_object(
            created.object_id,
            expected_revision=store.revision,
        )
        assert deleted.object_id == created.object_id
        assert store.get_sample("sample:0001").state.disposition is SceneDisposition.UNANNOTATED

        restored = store.add_object(
            deleted.as_new(),
            expected_revision=store.revision,
        )
        assert restored.object_id == created.object_id
        assert restored.bounds == created.bounds


def test_detection_empty_scene_is_explicit_and_revision_checked(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        revision = store.revision
        store.set_scene_disposition(
            "sample:0002",
            SceneDisposition.EMPTY,
            expected_revision=revision,
        )
        assert store.get_sample("sample:0002").state.disposition is SceneDisposition.EMPTY
        with pytest.raises(DetectionDraftRevisionConflict):
            store.set_scene_disposition(
                "sample:0001",
                SceneDisposition.EMPTY,
                expected_revision=revision,
            )

        store.add_object(
            NewDetectionObject(
                object_id="object:present",
                sample_id="sample:0001",
                class_id="class:cat",
                bounds=GeometryBounds.from_xywh(5, 6, 20, 30),
            ),
            expected_revision=store.revision,
        )
        with pytest.raises(DetectionContentConflict, match="cannot be marked"):
            store.set_scene_disposition(
                "sample:0001",
                SceneDisposition.EMPTY,
                expected_revision=store.revision,
            )


def test_detection_object_geometry_and_class_update_is_atomic(
    tmp_path: Path,
) -> None:
    with _store(tmp_path) as store:
        created = store.add_object(
            NewDetectionObject(
                object_id="object:editable",
                sample_id="sample:0001",
                class_id="class:cat",
                bounds=GeometryBounds.from_xywh(10, 20, 30, 40),
            ),
            expected_revision=store.revision,
        )
        change = store.update_object(
            created.object_id,
            class_id="class:dog",
            bounds=GeometryBounds.from_xywh(15, 25, 50, 60),
            expected_revision=store.revision,
        )

        assert change.before.class_id == "class:cat"
        assert change.after.class_id == "class:dog"
        assert change.after.bounds.to_bbox_payload() == {
            "x": 15,
            "y": 25,
            "w": 50,
            "h": 60,
        }
        assert change.after.geometry_revision == created.geometry_revision + 1
        assert change.revision_after == change.revision_before + 1


def test_detection_sample_review_and_exclusion_are_explicit(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        with pytest.raises(DetectionContentConflict, match="fully annotated"):
            store.update_sample_workflow(
                "sample:0001",
                review_state=DetectionReviewState.APPROVED,
                expected_revision=store.revision,
            )
        store.add_object(
            NewDetectionObject(
                object_id="object:reviewed",
                sample_id="sample:0001",
                class_id="class:cat",
                bounds=GeometryBounds.from_xywh(5, 6, 20, 30),
            ),
            expected_revision=store.revision,
        )
        approved = store.update_sample_workflow(
            "sample:0001",
            review_state=DetectionReviewState.APPROVED,
            expected_revision=store.revision,
        )
        assert approved.after.review_state is DetectionReviewState.APPROVED

        excluded = store.update_sample_workflow(
            "sample:0001",
            excluded=True,
            expected_revision=store.revision,
        )
        assert excluded.after.excluded is True
        assert excluded.after.review_state is DetectionReviewState.UNREVIEWED
        assert store.summary().excluded_sample_count == 1
