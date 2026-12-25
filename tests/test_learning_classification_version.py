from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning_data import (
    ClassificationDraftStore,
    ClassificationVersionError,
    ClassificationVersionRequest,
    MediaSourceKind,
    ImageClassDefinition,
    ImageSampleImport,
    encode_source_evidence_link,
    freeze_classification_version,
)
from project_core import ArtifactStore


def _ready_draft(
    tmp_path: Path,
    *,
    samples_per_class: int = 3,
    source_groups: tuple[str, ...] | None = None,
):
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    database = tmp_path / "draft.sqlite3"
    store = ClassificationDraftStore.create(
        database,
        draft_id="dataset:version-test",
        name="Version test",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    evidence = None
    if source_groups is not None:
        if len(source_groups) != samples_per_class * 2:
            raise ValueError("source_groups must match the sample count")
        evidence = artifacts.write_json(
            "datasets/version-test/imports/test-source-evidence.json",
            {"format": "test.source-evidence.v1"},
            producer="test.classification_version",
        )
    samples = []
    for index in range(samples_per_class * 2):
        artifact = artifacts.write_bytes(
            f"datasets/version-test/media/{index}.png",
            f"image-{index}".encode("ascii"),
            media_type="image/png",
            file_ext="png",
            producer="test.classification_version",
        )
        samples.append(
            ImageSampleImport(
                sample_id=f"sample:{index}",
                artifact=artifact,
                width=16,
                height=12,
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
                    else f"file:test:{index}"
                ),
                initial_class_id=(
                    "class:cat" if index < samples_per_class else "class:dog"
                ),
            )
        )
    store.add_samples(samples, expected_revision=store.revision)
    return store, artifacts


def test_freeze_publishes_valid_version_and_deterministic_stratified_view(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path)
    request = ClassificationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="version-test",
        expected_revision=store.revision,
        validation_fraction=0.34,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    first = freeze_classification_version(request)
    second = freeze_classification_version(request)

    assert first.sample_count == 6
    assert first.train_sample_count == 2
    assert first.validation_sample_count == 2
    assert first.test_sample_count == 2
    assert first.test_policy == "locked"
    assert first.test_view_ref is not None
    assert first.test_view_digest is not None
    assert first.class_names == ("Cat", "Dog")
    assert artifacts.current_digest(first.version_ref) == first.version_digest
    manifest = json.loads(artifacts.resolve_ref(first.version_ref).read_text("utf-8"))
    assert manifest["task_ref"] == "classification.single_label.v1"
    transforms = {
        item["transform_ref"]: item for item in manifest["materialized_transforms"]
    }
    assert (
        transforms["transform:classification-training-view-v1"]["artifact_ref"]
        == first.training_view_ref
    )
    assert (
        transforms["transform:classification-locked-test-view-v1"]["artifact_ref"]
        == first.test_view_ref
    )
    training_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(first.training_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    test_rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(first.test_view_ref)
        .read_text("utf-8")
        .splitlines()
    )
    assert {row["split"] for row in training_rows} == {"train", "validation"}
    assert {row["split"] for row in test_rows} == {"test"}
    assert {row["sample_id"] for row in training_rows}.isdisjoint(
        row["sample_id"] for row in test_rows
    )
    first_split = artifacts.resolve_ref(first.split_ref).read_bytes()
    second_split = artifacts.resolve_ref(second.split_ref).read_bytes()
    assert first_split == second_split


def test_freeze_keeps_small_classification_dataset_as_explicit_prototype(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(tmp_path, samples_per_class=2)
    request = ClassificationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="classification-prototype",
        expected_revision=store.revision,
        validation_fraction=0.25,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    frozen = freeze_classification_version(request)

    assert frozen.test_policy == "not_created_insufficient_evidence"
    assert frozen.test_sample_count == 0
    assert frozen.test_view_ref is None
    manifest = artifacts.load_json(frozen.version_ref)
    assert [item["transform_ref"] for item in manifest["materialized_transforms"]] == [
        "transform:classification-training-view-v1"
    ]


def test_freeze_rejects_stale_draft_revision(tmp_path: Path) -> None:
    store, artifacts = _ready_draft(tmp_path)
    stale_revision = store.revision
    store.set_excluded(
        ("sample:0",),
        True,
        expected_revision=store.revision,
    )
    store.close()

    with pytest.raises(ClassificationVersionError, match="Draft revision changed"):
        freeze_classification_version(
            ClassificationVersionRequest(
                database_path=str(tmp_path / "draft.sqlite3"),
                artifact_root=str(artifacts.root_dir),
                dataset_token="version-test",
                expected_revision=stale_revision,
                validation_fraction=0.2,
                test_fraction=0.1,
                seed=42,
            )
        )


def test_freeze_rejects_a_defined_class_without_active_samples(tmp_path: Path) -> None:
    store, artifacts = _ready_draft(tmp_path)
    store.add_classes(
        (ImageClassDefinition("class:empty", "Empty", "#22c55e"),),
        expected_revision=store.revision,
    )
    request = ClassificationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="classification-empty-class",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=42,
    )
    store.close()

    with pytest.raises(
        ClassificationVersionError,
        match="Every class needs at least one active sample: Empty",
    ):
        freeze_classification_version(request)


def test_classification_split_keeps_capture_source_groups_in_one_role(
    tmp_path: Path,
) -> None:
    groups = tuple(f"source-group:{index % 4}" for index in (*range(4), *range(4)))
    store, artifacts = _ready_draft(
        tmp_path,
        samples_per_class=4,
        source_groups=groups,
    )
    request = ClassificationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="classification-source-groups",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=17,
    )
    store.close()

    frozen = freeze_classification_version(request)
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


def test_classification_split_rejects_one_correlated_source_group_per_class(
    tmp_path: Path,
) -> None:
    store, artifacts = _ready_draft(
        tmp_path,
        samples_per_class=3,
        source_groups=("source-group:one",) * 6,
    )
    request = ClassificationVersionRequest(
        database_path=str(store.database_path),
        artifact_root=str(artifacts.root_dir),
        dataset_token="classification-source-groups",
        expected_revision=store.revision,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=17,
    )
    store.close()

    with pytest.raises(ClassificationVersionError, match="independent source groups"):
        freeze_classification_version(request)
