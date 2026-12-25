from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning_data import (
    DetectionDraftStore,
    DetectionVersionError,
    DetectionVersionRequest,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    encode_source_evidence_link,
    freeze_detection_version,
)
from project_core import ArtifactStore
from visual_authoring import GeometryBounds


def _ready_draft(
    tmp_path: Path,
    *,
    samples_per_class: int = 2,
    source_groups: tuple[str, ...] | None = None,
):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = DetectionDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:detection-version-test",
        name="Detection version test",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    samples = []
    sample_count = samples_per_class * 2
    evidence = None
    if source_groups is not None:
        if len(source_groups) != sample_count:
            raise ValueError("source_groups must match the sample count")
        evidence = artifacts.write_json(
            "datasets/detection-version-test/imports/test-source-evidence.json",
            {"format": "test.source-evidence.v1"},
            producer="test.detection_version",
        )
    for index in range(sample_count):
        artifact = artifacts.write_bytes(
            f"datasets/detection-version-test/media/{index}.png",
            f"image-{index}".encode("ascii"),
            media_type="image/png",
            file_ext="png",
            producer="test.detection_version",
        )
        samples.append(
            ImageSampleImport(
                sample_id=f"sample:{index}",
                artifact=artifact,
                width=64,
                height=48,
                original_name=f"image-{index}.png",
                source_kind=(
                    MediaSourceKind.TIMELINE
                    if evidence is not None
                    else MediaSourceKind.FILE
                ),
                source_ref=(
                    encode_source_evidence_link(
                        evidence.artifact_ref,
                        evidence.content_sha256,
                        f"source-entry:{index}",
                        source_groups[index],
                    )
                    if evidence is not None and source_groups is not None
                    else f"file:test-{index}"
                ),
            )
        )
    store.add_samples(samples, expected_revision=store.revision)
    for index in range(sample_count):
        store.add_object(
            NewDetectionObject(
                object_id=f"object:{index}",
                sample_id=f"sample:{index}",
                class_id=("class:cat" if index < samples_per_class else "class:dog"),
                bounds=GeometryBounds.from_xywh(5 + index, 6, 20, 16),
            ),
            expected_revision=store.revision,
        )
    return store, artifacts


def test_freeze_detection_publishes_deterministic_training_view(tmp_path: Path) -> None:
    store, artifacts = _ready_draft(tmp_path)
    request = DetectionVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="detection-version-test",
        expected_revision=store.revision,
        validation_fraction=0.25,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    first = freeze_detection_version(request)
    second = freeze_detection_version(request)

    assert first.sample_count == 4
    assert first.object_count == 4
    assert first.train_sample_count == 2
    assert first.validation_sample_count == 2
    assert first.test_sample_count == 0
    assert first.test_policy == "not_created_insufficient_evidence"
    assert first.test_view_ref is None
    assert first.test_view_digest is None
    assert first.class_names == ("Cat", "Dog")
    assert artifacts.current_digest(first.version_ref) == first.version_digest
    manifest = json.loads(artifacts.resolve_ref(first.version_ref).read_text("utf-8"))
    assert manifest["task_ref"] == "detection.axis_aligned_boxes.v1"
    assert manifest["materialized_transforms"][0]["artifact_ref"] == (
        first.training_view_ref
    )
    assert (
        artifacts.resolve_ref(first.split_ref).read_bytes()
        == artifacts.resolve_ref(second.split_ref).read_bytes()
    )


def test_freeze_detection_rejects_unannotated_and_sparse_classes(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path)
    store.delete_object("object:3", expected_revision=store.revision)
    request = DetectionVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="detection-version-test",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=7,
    )
    store.close()

    with pytest.raises(DetectionVersionError, match="unannotated"):
        freeze_detection_version(request)


def test_freeze_detection_physically_separates_locked_test_view(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path, samples_per_class=3)
    request = DetectionVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="detection-locked-test",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    frozen = freeze_detection_version(request)

    assert frozen.test_policy == "locked"
    assert frozen.train_sample_count == 2
    assert frozen.validation_sample_count == 2
    assert frozen.test_sample_count == 2
    assert frozen.test_view_ref is not None
    training_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(frozen.training_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    test_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(frozen.test_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    assert {row["split"] for row in training_rows} == {"train", "validation"}
    assert {row["split"] for row in test_rows} == {"test"}
    assert {row["sample_id"] for row in training_rows}.isdisjoint(
        row["sample_id"] for row in test_rows
    )


def test_detection_split_keeps_capture_source_groups_in_one_role(
    tmp_path: Path,
) -> None:
    groups = tuple(f"source-group:{index % 4}" for index in (*range(4), *range(4)))
    store, artifacts = _ready_draft(
        tmp_path,
        samples_per_class=4,
        source_groups=groups,
    )
    request = DetectionVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="detection-source-groups",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=17,
    )
    store.close()

    frozen = freeze_detection_version(request)
    rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(frozen.split_ref)
        .read_text("utf-8")
        .splitlines()
    )
    roles_by_group: dict[str, set[str]] = {}
    for row in rows:
        roles_by_group.setdefault(row["group_id"], set()).add(row["role"])

    assert set(roles_by_group) == set(groups)
    assert all(len(roles) == 1 for roles in roles_by_group.values())
    assert {next(iter(roles)) for roles in roles_by_group.values()} == {
        "train",
        "validation",
        "test",
    }
