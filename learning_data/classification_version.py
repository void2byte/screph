"""Freeze a classification draft into one immutable, training-ready version."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from project_core import (
    ArtifactStore,
    canonical_json_bytes,
    sha256_bytes,
)

from .classification_store import (
    MAX_PAGE_SIZE,
    ClassificationDraftStore,
    ClassificationSample,
    ReviewState,
)
from .correction_lineage import CorrectionDraftLineage
from .image_draft import CLASSIFICATION_TASK_REF
from .source_evidence import verified_source_provenance_entry
from .split_groups import (
    build_split_groups,
    class_group_support,
    expand_group_roles,
    select_holdout_groups,
)
from .contracts import require_valid_dataset_version
from .dataset_version import (
    DATASET_VERSION_SCHEMA_URI,
    load_verified_dataset_version,
    read_verified_jsonl,
    utc_now,
    write_jsonl,
    write_sqlite_draft_snapshot,
)


class ClassificationVersionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ClassificationVersionRequest:
    database_path: str
    artifact_root: str
    dataset_token: str
    expected_revision: int
    validation_fraction: float
    test_fraction: float
    seed: int
    created_by_actor_ref: str = "actor:human:local"

    def __post_init__(self) -> None:
        if not self.database_path:
            raise ValueError("database_path is required")
        if not self.artifact_root:
            raise ValueError("artifact_root is required")
        if not self.dataset_token or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
            for character in self.dataset_token
        ):
            raise ValueError("dataset_token must be a portable artifact segment")
        if (
            isinstance(self.expected_revision, bool)
            or not isinstance(self.expected_revision, int)
            or self.expected_revision < 1
        ):
            raise ValueError("expected_revision must be positive")
        if not 0.1 <= float(self.validation_fraction) <= 0.5:
            raise ValueError("validation_fraction must be in 0.1..0.5")
        if not 0.05 <= float(self.test_fraction) <= 0.3:
            raise ValueError("test_fraction must be in 0.05..0.3")
        if float(self.validation_fraction) + float(self.test_fraction) > 0.5:
            raise ValueError("validation_fraction + test_fraction cannot exceed 0.5")
        if isinstance(self.seed, bool) or not 0 <= int(self.seed) <= 2_147_483_647:
            raise ValueError("seed must be in 0..2147483647")


@dataclass(frozen=True, slots=True)
class FrozenClassificationVersion:
    version_id: str
    version_ref: str
    version_digest: str
    parent_version_ref: str | None
    version_diff_ref: str | None
    version_diff_digest: str | None
    version_diff_summary: tuple[tuple[str, int], ...]
    training_view_ref: str
    training_view_digest: str
    test_view_ref: str | None
    test_view_digest: str | None
    split_ref: str
    split_digest: str
    test_policy: str
    sample_count: int
    train_sample_count: int
    validation_sample_count: int
    test_sample_count: int
    class_ids: tuple[str, ...]
    class_names: tuple[str, ...]


def _all_samples(store: ClassificationDraftStore) -> tuple[ClassificationSample, ...]:
    samples: list[ClassificationSample] = []
    after = -1
    while True:
        page = store.list_samples(
            after_ordinal=after,
            limit=MAX_PAGE_SIZE,
            excluded=False,
        )
        if not page:
            break
        samples.extend(page)
        after = page[-1].ordinal
        if len(page) < MAX_PAGE_SIZE:
            break
    return tuple(samples)


def _split_by_class(
    samples: tuple[ClassificationSample, ...],
    *,
    validation_fraction: float,
    test_fraction: float,
    seed: int,
) -> tuple[dict[str, str], str, dict[str, str]]:
    classes_by_sample: dict[str, set[str]] = {}
    for sample in samples:
        label_id = sample.state.label_id
        if label_id is None:
            raise ClassificationVersionError(
                f"Active sample has no class: {sample.sample_id}"
            )
        classes_by_sample[sample.sample_id] = {label_id}
    class_ids = set().union(*classes_by_sample.values())
    if len(class_ids) < 2:
        raise ClassificationVersionError(
            "Training requires at least two populated classes"
        )
    groups = build_split_groups(
        tuple(sample.sample_id for sample in samples),
        source_refs={sample.sample_id: sample.source_ref for sample in samples},
        classes_by_sample=classes_by_sample,
    )
    support = class_group_support(groups)
    sparse = tuple(sorted(class_id for class_id in class_ids if support[class_id] < 2))
    if sparse:
        raise ClassificationVersionError(
            "Every class needs samples from at least two independent source "
            "groups: " + ", ".join(sparse)
        )

    all_group_ids = {group.group_id for group in groups}
    test_group_ids: set[str] = set()
    validation_group_ids: set[str] | None = None
    if len(groups) >= 3 and all(support[class_id] >= 3 for class_id in class_ids):
        remaining_support = dict(support)
        selected_test = select_holdout_groups(
            groups,
            available_group_ids=all_group_ids,
            remaining_support=remaining_support,
            required_classes=class_ids,
            target_sample_count=max(1, round(len(samples) * test_fraction)),
            minimum_remaining_support=2,
            minimum_remaining_group_count=2,
            seed=seed,
        )
        if selected_test is not None:
            selected_validation = select_holdout_groups(
                groups,
                available_group_ids=all_group_ids - selected_test,
                remaining_support=remaining_support,
                required_classes=class_ids,
                target_sample_count=max(
                    1,
                    round(len(samples) * validation_fraction),
                ),
                minimum_remaining_support=1,
                minimum_remaining_group_count=1,
                seed=seed + 1,
            )
            if selected_validation is not None:
                test_group_ids = selected_test
                validation_group_ids = selected_validation

    test_policy = "locked"
    if validation_group_ids is None:
        test_policy = "not_created_insufficient_evidence"
        validation_group_ids = select_holdout_groups(
            groups,
            available_group_ids=all_group_ids,
            remaining_support=dict(support),
            required_classes=class_ids,
            target_sample_count=max(1, round(len(samples) * validation_fraction)),
            minimum_remaining_support=1,
            minimum_remaining_group_count=1,
            seed=seed,
        )
        if validation_group_ids is None:
            raise ClassificationVersionError(
                "Cannot create train/validation split while keeping correlated "
                "source samples together and retaining every class"
            )
    assignment, _group_roles = expand_group_roles(
        groups,
        validation_group_ids=validation_group_ids,
        test_group_ids=test_group_ids,
    )
    group_by_sample = {
        sample_id: group.group_id for group in groups for sample_id in group.sample_ids
    }
    return assignment, test_policy, group_by_sample


def _publish_classification_version_diff(
    artifacts: ArtifactStore,
    *,
    prefix: str,
    version_id: str,
    lineage: CorrectionDraftLineage,
    samples: tuple[ClassificationSample, ...],
    split: dict[str, str],
):
    parent = load_verified_dataset_version(
        artifacts,
        lineage.parent_version_ref,
        lineage.parent_version_digest,
        expected_task_ref=CLASSIFICATION_TASK_REF,
    )
    parent_samples = {
        str(row["sample_id"]): row
        for row in read_verified_jsonl(
            artifacts,
            str(parent["sample_index_ref"]),
            str(parent["sample_index_digest"]),
        )
    }
    parent_annotations = {
        str(row["sample_id"]): row
        for row in read_verified_jsonl(
            artifacts,
            str(parent["annotation_index_ref"]),
            str(parent["annotation_index_digest"]),
        )
    }
    parent_split = {
        str(row["sample_id"]): str(row["role"])
        for row in read_verified_jsonl(
            artifacts,
            str(parent["split_ref"]),
            str(parent["split_digest"]),
        )
    }
    current = {sample.sample_id: sample for sample in samples}
    current_ids = set(current)
    parent_ids = set(parent_samples)
    events: list[dict[str, object]] = []
    for sample_id in sorted(current_ids - parent_ids):
        events.append({"kind": "sample_added", "sample_id": sample_id})
    for sample_id in sorted(parent_ids - current_ids):
        events.append({"kind": "sample_removed", "sample_id": sample_id})
    relabelled = 0
    split_changed = 0
    for sample_id in sorted(current_ids & parent_ids):
        before_class_id = str(parent_annotations[sample_id]["class_id"])
        after_class_id = str(current[sample_id].state.label_id)
        if before_class_id != after_class_id:
            relabelled += 1
            events.append(
                {
                    "kind": "label_changed",
                    "sample_id": sample_id,
                    "before_class_id": before_class_id,
                    "after_class_id": after_class_id,
                }
            )
        before_split = parent_split[sample_id]
        after_split = split[sample_id]
        if before_split != after_split:
            split_changed += 1
            events.append(
                {
                    "kind": "split_changed",
                    "sample_id": sample_id,
                    "before": before_split,
                    "after": after_split,
                }
            )
    summary = {
        "samples_added": len(current_ids - parent_ids),
        "samples_removed": len(parent_ids - current_ids),
        "relabelled": relabelled,
        "objects_added": 0,
        "objects_removed": 0,
        "geometry_changed": 0,
        "split_changed": split_changed,
    }
    record = artifacts.write_json(
        f"{prefix}/version-diff.json",
        {
            "format": "screph.dataset-version-diff.v1",
            "task_ref": CLASSIFICATION_TASK_REF,
            "version_id": version_id,
            "parent_version_ref": lineage.parent_version_ref,
            "parent_version_digest": lineage.parent_version_digest,
            "evaluation_run_id": lineage.evaluation_run_id,
            "evaluation_metrics_ref": lineage.evaluation_metrics_ref,
            "evaluation_metrics_digest": lineage.evaluation_metrics_digest,
            "correction_sample_ids": list(lineage.correction_sample_ids),
            "summary": summary,
            "events": events,
        },
        producer="learning.classification_version",
    )
    return record, tuple(sorted(summary.items()))


def freeze_classification_version(
    request: ClassificationVersionRequest,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> FrozenClassificationVersion:
    if not isinstance(request, ClassificationVersionRequest):
        raise TypeError("request must be ClassificationVersionRequest")
    checkpoint = checkpoint or (lambda: None)
    checkpoint()
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))

    with ClassificationDraftStore.open(request.database_path) as store:
        if store.revision != request.expected_revision:
            raise ClassificationVersionError(
                f"Draft revision changed: expected {request.expected_revision}, "
                f"found {store.revision}"
            )
        summary = store.summary()
        lineage = store.correction_lineage()
        classes = store.list_classes()
        samples = _all_samples(store)
        if not samples:
            raise ClassificationVersionError("Dataset has no active samples")
        class_ids = tuple(item.class_id for item in classes)
        class_names = tuple(item.name for item in classes)
        class_index = {class_id: index for index, class_id in enumerate(class_ids)}
        if any(sample.state.label_id not in class_index for sample in samples):
            raise ClassificationVersionError(
                "Every active sample must reference an existing class"
            )
        populated_class_ids = {
            str(sample.state.label_id)
            for sample in samples
            if sample.state.label_id is not None
        }
        empty_classes = tuple(
            item.name for item in classes if item.class_id not in populated_class_ids
        )
        if empty_classes:
            raise ClassificationVersionError(
                "Every class needs at least one active sample: "
                + ", ".join(empty_classes)
            )
        split, test_policy, split_group_by_sample = _split_by_class(
            samples,
            validation_fraction=request.validation_fraction,
            test_fraction=request.test_fraction,
            seed=request.seed,
        )
        for sample in samples:
            checkpoint()
            path = artifacts.resolve_ref(sample.artifact_ref)
            if not path.is_file() or path.stat().st_size != sample.size_bytes:
                raise ClassificationVersionError(
                    f"Managed media receipt is stale: {sample.sample_id}"
                )
            if artifacts.current_digest(sample.artifact_ref) != sample.content_sha256:
                raise ClassificationVersionError(
                    f"Managed media digest changed: {sample.sample_id}"
                )
        if store.revision != request.expected_revision:
            raise ClassificationVersionError("Draft changed while version was frozen")

    version_token = uuid4().hex
    version_id = f"dataset-version:{version_token}"
    prefix = f"datasets/{request.dataset_token}/versions/{version_token}"
    created_at = utc_now()
    draft_snapshot = write_sqlite_draft_snapshot(
        artifacts,
        f"{prefix}/draft-snapshot.sqlite3",
        request.database_path,
        expected_draft_id=summary.draft_id,
        expected_revision=request.expected_revision,
        producer="learning.classification_version",
    )

    ontology = {
        "format": "screph.classification-ontology.v1",
        "dataset_id": summary.draft_id,
        "classes": [
            {
                "class_id": item.class_id,
                "name": item.name,
                "color": item.color,
                "index": class_index[item.class_id],
            }
            for item in classes
        ],
    }
    ontology_record = artifacts.write_json(
        f"{prefix}/ontology.json",
        ontology,
        producer="learning.classification_version",
    )
    sample_index = write_jsonl(
        artifacts,
        f"{prefix}/sample-index.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "ordinal": sample.ordinal,
                "width": sample.width,
                "height": sample.height,
                "original_name": sample.original_name,
            }
            for sample in samples
        ),
        checkpoint=checkpoint,
        producer="learning.classification_version",
    )
    annotation_index = write_jsonl(
        artifacts,
        f"{prefix}/annotation-index.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "class_id": sample.state.label_id,
                "review_state": sample.state.review_state.value,
            }
            for sample in samples
        ),
        checkpoint=checkpoint,
        producer="learning.classification_version",
    )
    media_manifest = write_jsonl(
        artifacts,
        f"{prefix}/media-manifest.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "artifact_ref": sample.artifact_ref,
                "content_sha256": sample.content_sha256,
                "size_bytes": sample.size_bytes,
                "media_type": sample.media_type,
                "file_ext": sample.file_ext,
            }
            for sample in samples
        ),
        checkpoint=checkpoint,
        producer="learning.classification_version",
    )
    split_record = write_jsonl(
        artifacts,
        f"{prefix}/split.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "group_id": split_group_by_sample[sample.sample_id],
                "role": split[sample.sample_id],
            }
            for sample in samples
        ),
        checkpoint=checkpoint,
        producer="learning.classification_version",
    )
    training_view = write_jsonl(
        artifacts,
        f"{prefix}/classification-training-view.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "artifact_ref": sample.artifact_ref,
                "content_sha256": sample.content_sha256,
                "class_id": sample.state.label_id,
                "class_index": class_index[sample.state.label_id],
                "group_id": split_group_by_sample[sample.sample_id],
                "split": split[sample.sample_id],
            }
            for sample in samples
            if split[sample.sample_id] != "test"
        ),
        checkpoint=checkpoint,
        producer="learning.classification_version",
    )
    test_view = None
    if test_policy == "locked":
        test_view = write_jsonl(
            artifacts,
            f"{prefix}/classification-locked-test-view.jsonl",
            (
                {
                    "sample_id": sample.sample_id,
                    "artifact_ref": sample.artifact_ref,
                    "content_sha256": sample.content_sha256,
                    "class_id": sample.state.label_id,
                    "class_index": class_index[sample.state.label_id],
                    "group_id": split_group_by_sample[sample.sample_id],
                    "split": "test",
                }
                for sample in samples
                if split[sample.sample_id] == "test"
            ),
            checkpoint=checkpoint,
            producer="learning.classification_version",
        )
    approved_count = sum(
        sample.state.review_state is ReviewState.APPROVED for sample in samples
    )
    quality_report = artifacts.write_json(
        f"{prefix}/quality-report.json",
        {
            "format": "screph.classification-quality.v1",
            "active_sample_count": len(samples),
            "approved_sample_count": approved_count,
            "needs_review_sample_count": sum(
                sample.state.review_state is ReviewState.NEEDS_REVIEW
                for sample in samples
            ),
            "unapproved_sample_count": len(samples) - approved_count,
            "split_group_count": len(set(split_group_by_sample.values())),
            "class_counts": {
                item.class_id: sum(
                    sample.state.label_id == item.class_id for sample in samples
                )
                for item in classes
            },
        },
        producer="learning.classification_version",
    )
    dataset_card = artifacts.write_json(
        f"{prefix}/dataset-card.json",
        {
            "format": "screph.dataset-card.v1",
            "name": summary.name,
            "description": summary.description,
            "task_ref": CLASSIFICATION_TASK_REF,
            "purpose": (
                summary.description
                or "Image classification training in Screph"
            ),
            "limitations": [
                "Validation metrics apply only to the deterministic held-out split; "
                "samples with the same explicit source group stay in one role."
            ],
        },
        producer="learning.classification_version",
    )
    provenance_payload = {
        "format": "screph.classification-source-provenance.v1",
        "draft_id": summary.draft_id,
        "draft_revision": request.expected_revision,
        "dataset_description": summary.description,
        "sources": [
            verified_source_provenance_entry(
                artifacts,
                sample_id=sample.sample_id,
                source_kind=sample.source_kind,
                source_ref=sample.source_ref,
                width=sample.width,
                height=sample.height,
            )
            for sample in samples
        ],
    }
    if lineage is not None:
        provenance_payload["correction"] = {
            "parent_version_ref": lineage.parent_version_ref,
            "parent_version_digest": lineage.parent_version_digest,
            "evaluation_run_id": lineage.evaluation_run_id,
            "evaluation_metrics_ref": lineage.evaluation_metrics_ref,
            "evaluation_metrics_digest": lineage.evaluation_metrics_digest,
            "sample_ids": list(lineage.correction_sample_ids),
        }
    provenance = artifacts.write_json(
        f"{prefix}/source-provenance.json",
        provenance_payload,
        producer="learning.classification_version",
    )
    input_payload = {
        "draft_id": summary.draft_id,
        "draft_revision": request.expected_revision,
        "parent_version_ref": (
            lineage.parent_version_ref if lineage is not None else None
        ),
        "seed": request.seed,
        "validation_fraction": float(request.validation_fraction),
        "test_fraction": float(request.test_fraction),
        "classes": list(class_ids),
        "samples": [
            [
                sample.sample_id,
                sample.content_sha256,
                sample.state.label_id,
                split_group_by_sample[sample.sample_id],
                split[sample.sample_id],
            ]
            for sample in samples
        ],
    }
    input_sha256 = sha256_bytes(canonical_json_bytes(input_payload))
    version_diff = None
    version_diff_summary: tuple[tuple[str, int], ...] = ()
    if lineage is not None:
        version_diff, version_diff_summary = _publish_classification_version_diff(
            artifacts,
            prefix=prefix,
            version_id=version_id,
            lineage=lineage,
            samples=samples,
            split=split,
        )
    manifest = {
        "$schema": DATASET_VERSION_SCHEMA_URI,
        "json_role": "dataset_version",
        "schema_version": "1.0.0",
        "canonical_profile": "screph.canonical-json.v1",
        "version_id": version_id,
        "draft_snapshot_ref": draft_snapshot.artifact_ref,
        "draft_snapshot_digest": draft_snapshot.content_sha256,
        "dataset_id": summary.draft_id,
        "task_ref": CLASSIFICATION_TASK_REF,
        "ontology_ref": ontology_record.artifact_ref,
        "ontology_digest": ontology_record.content_sha256,
        "sample_index_ref": sample_index.artifact_ref,
        "sample_index_digest": sample_index.content_sha256,
        "annotation_index_ref": annotation_index.artifact_ref,
        "annotation_index_digest": annotation_index.content_sha256,
        "media_manifest_ref": media_manifest.artifact_ref,
        "media_manifest_digest": media_manifest.content_sha256,
        "split_ref": split_record.artifact_ref,
        "split_digest": split_record.content_sha256,
        "dataset_card_ref": dataset_card.artifact_ref,
        "dataset_card_digest": dataset_card.content_sha256,
        "quality_report_ref": quality_report.artifact_ref,
        "quality_report_digest": quality_report.content_sha256,
        "acknowledged_warning_refs": [],
        "source_provenance_ref": provenance.artifact_ref,
        "source_provenance_digest": provenance.content_sha256,
        "materialized_transforms": sorted(
            [
                {
                    "transform_ref": "transform:classification-training-view-v1",
                    "artifact_ref": training_view.artifact_ref,
                    "content_sha256": training_view.content_sha256,
                },
                *(
                    [
                        {
                            "transform_ref": "transform:classification-locked-test-view-v1",
                            "artifact_ref": test_view.artifact_ref,
                            "content_sha256": test_view.content_sha256,
                        }
                    ]
                    if test_view is not None
                    else []
                ),
            ],
            key=lambda item: item["transform_ref"],
        ),
        "media_ownership": "dataset_owned",
        "sample_count": len(samples),
        "approved_sample_count": approved_count,
        "test_policy": test_policy,
        "input_sha256": input_sha256,
        "contract_versions": {
            "dataset_version": "1.0.0",
            "annotation_revision": "1.0.0",
        },
        "created_by_actor_ref": request.created_by_actor_ref,
        "created_at": created_at,
    }
    if lineage is not None and version_diff is not None:
        manifest.update(
            {
                "parent_version_ref": lineage.parent_version_ref,
                "parent_version_digest": lineage.parent_version_digest,
                "version_diff_ref": version_diff.artifact_ref,
                "version_diff_digest": version_diff.content_sha256,
            }
        )
    require_valid_dataset_version(manifest)
    version_record = artifacts.write_json(
        f"{prefix}/manifest.json",
        manifest,
        producer="learning.classification_version",
    )
    checkpoint()
    return FrozenClassificationVersion(
        version_id=version_id,
        version_ref=version_record.artifact_ref,
        version_digest=version_record.content_sha256,
        parent_version_ref=(
            lineage.parent_version_ref if lineage is not None else None
        ),
        version_diff_ref=(
            version_diff.artifact_ref if version_diff is not None else None
        ),
        version_diff_digest=(
            version_diff.content_sha256 if version_diff is not None else None
        ),
        version_diff_summary=version_diff_summary,
        training_view_ref=training_view.artifact_ref,
        training_view_digest=training_view.content_sha256,
        test_view_ref=(test_view.artifact_ref if test_view is not None else None),
        test_view_digest=(test_view.content_sha256 if test_view is not None else None),
        split_ref=split_record.artifact_ref,
        split_digest=split_record.content_sha256,
        test_policy=test_policy,
        sample_count=len(samples),
        train_sample_count=sum(role == "train" for role in split.values()),
        validation_sample_count=sum(role == "validation" for role in split.values()),
        test_sample_count=sum(role == "test" for role in split.values()),
        class_ids=class_ids,
        class_names=class_names,
    )


__all__ = [
    "CLASSIFICATION_TASK_REF",
    "ClassificationVersionError",
    "ClassificationVersionRequest",
    "FrozenClassificationVersion",
    "freeze_classification_version",
]
