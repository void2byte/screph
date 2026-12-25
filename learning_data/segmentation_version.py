"""Freeze an instance-segmentation draft into immutable training truth."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from project_core import ArtifactStore, canonical_json_bytes, sha256_bytes

from .contracts import require_valid_dataset_version
from .correction_lineage import CorrectionDraftLineage
from .dataset_version import (
    DATASET_VERSION_SCHEMA_URI,
    load_verified_dataset_version,
    read_verified_jsonl,
    utc_now,
    write_jsonl,
    write_sqlite_draft_snapshot,
)
from .instance_mask import INSTANCE_MASK_FORMAT
from .segmentation_store import (
    INSTANCE_SEGMENTATION_TASK_REF,
    SegmentationDraftStore,
    SegmentationInstance,
    SegmentationReviewState,
    SegmentationSample,
    SegmentationSceneDisposition,
)
from .source_evidence import (
    verified_annotation_provenance_entry,
    verified_source_provenance_entry,
)
from .split_groups import (
    build_split_groups,
    class_group_support,
    expand_group_roles,
    select_holdout_groups,
)


class SegmentationVersionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SegmentationVersionRequest:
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
            raise ValueError(
                "validation_fraction + test_fraction cannot exceed 0.5"
            )
        if isinstance(self.seed, bool) or not 0 <= int(self.seed) <= 2_147_483_647:
            raise ValueError("seed must be in 0..2147483647")


@dataclass(frozen=True, slots=True)
class FrozenSegmentationVersion:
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
    instance_count: int
    train_sample_count: int
    validation_sample_count: int
    test_sample_count: int
    class_ids: tuple[str, ...]
    class_names: tuple[str, ...]


def _all_active_samples(
    store: SegmentationDraftStore,
) -> tuple[SegmentationSample, ...]:
    samples: list[SegmentationSample] = []
    after = -1
    while True:
        page = store.list_samples(after_ordinal=after, limit=500)
        if not page:
            break
        samples.extend(
            sample
            for sample in page
            if not sample.state.excluded
            and sample.state.disposition
            is not SegmentationSceneDisposition.NOT_APPLICABLE
        )
        after = page[-1].ordinal
        if len(page) < 500:
            break
    return tuple(samples)


def _split_samples(
    samples: tuple[SegmentationSample, ...],
    instances_by_sample: dict[str, tuple[SegmentationInstance, ...]],
    *,
    class_ids: tuple[str, ...],
    validation_fraction: float,
    test_fraction: float,
    seed: int,
) -> tuple[dict[str, str], str, dict[str, str]]:
    if len(samples) < 2:
        raise SegmentationVersionError(
            "Training requires at least two fully annotated images"
        )
    classes_by_sample = {
        sample.sample_id: {
            item.class_id for item in instances_by_sample[sample.sample_id]
        }
        for sample in samples
    }
    groups = build_split_groups(
        tuple(sample.sample_id for sample in samples),
        source_refs={sample.sample_id: sample.source_ref for sample in samples},
        classes_by_sample=classes_by_sample,
    )
    support = class_group_support(groups)
    sparse = tuple(class_id for class_id in class_ids if support[class_id] < 2)
    if sparse:
        raise SegmentationVersionError(
            "Every class needs masks in at least two independent source groups: "
            + ", ".join(sparse)
        )

    all_group_ids = {group.group_id for group in groups}
    required_classes = set(class_ids)
    test_group_ids: set[str] = set()
    validation_group_ids: set[str] | None = None
    if len(groups) >= 3 and all(support[class_id] >= 3 for class_id in class_ids):
        remaining_support = dict(support)
        selected_test = select_holdout_groups(
            groups,
            available_group_ids=all_group_ids,
            remaining_support=remaining_support,
            required_classes=required_classes,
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
                required_classes=required_classes,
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
            required_classes=required_classes,
            target_sample_count=max(1, round(len(samples) * validation_fraction)),
            minimum_remaining_support=1,
            minimum_remaining_group_count=1,
            seed=seed,
        )
        if validation_group_ids is None:
            raise SegmentationVersionError(
                "Cannot create train/validation split while keeping correlated "
                "source samples together and retaining every class"
            )

    assignment, _group_roles = expand_group_roles(
        groups,
        validation_group_ids=validation_group_ids,
        test_group_ids=test_group_ids,
    )
    group_by_sample = {
        sample_id: group.group_id
        for group in groups
        for sample_id in group.sample_ids
    }
    return assignment, test_policy, group_by_sample


def _publish_version_diff(
    artifacts: ArtifactStore,
    *,
    prefix: str,
    version_id: str,
    lineage: CorrectionDraftLineage,
    samples: tuple[SegmentationSample, ...],
    instances_by_sample: dict[str, tuple[SegmentationInstance, ...]],
    split: dict[str, str],
):
    parent = load_verified_dataset_version(
        artifacts,
        lineage.parent_version_ref,
        lineage.parent_version_digest,
        expected_task_ref=INSTANCE_SEGMENTATION_TASK_REF,
    )
    parent_samples = {
        str(row["sample_id"]): row
        for row in read_verified_jsonl(
            artifacts,
            str(parent["sample_index_ref"]),
            str(parent["sample_index_digest"]),
        )
    }
    parent_instances = {
        str(row["instance_id"]): row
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
    current_samples = {sample.sample_id: sample for sample in samples}
    current_instances = {
        item.instance_id: item
        for sample in samples
        for item in instances_by_sample[sample.sample_id]
    }
    current_sample_ids = set(current_samples)
    parent_sample_ids = set(parent_samples)
    current_instance_ids = set(current_instances)
    parent_instance_ids = set(parent_instances)
    events: list[dict[str, object]] = []
    for sample_id in sorted(current_sample_ids - parent_sample_ids):
        events.append({"kind": "sample_added", "sample_id": sample_id})
    for sample_id in sorted(parent_sample_ids - current_sample_ids):
        events.append({"kind": "sample_removed", "sample_id": sample_id})
    disposition_changed = 0
    split_changed = 0
    for sample_id in sorted(current_sample_ids & parent_sample_ids):
        before_disposition = str(parent_samples[sample_id]["scene_disposition"])
        after_disposition = current_samples[sample_id].state.disposition.value
        if before_disposition != after_disposition:
            disposition_changed += 1
            events.append(
                {
                    "kind": "scene_disposition_changed",
                    "sample_id": sample_id,
                    "before": before_disposition,
                    "after": after_disposition,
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
    for instance_id in sorted(current_instance_ids - parent_instance_ids):
        item = current_instances[instance_id]
        events.append(
            {
                "kind": "instance_added",
                "sample_id": item.sample_id,
                "instance_id": instance_id,
                "class_id": item.class_id,
                "mask_digest": item.mask_sha256,
            }
        )
    for instance_id in sorted(parent_instance_ids - current_instance_ids):
        item = parent_instances[instance_id]
        events.append(
            {
                "kind": "instance_removed",
                "sample_id": str(item["sample_id"]),
                "instance_id": instance_id,
                "class_id": str(item["class_id"]),
                "mask_digest": str(item["mask_digest"]),
            }
        )
    relabelled = 0
    masks_changed = 0
    for instance_id in sorted(current_instance_ids & parent_instance_ids):
        before = parent_instances[instance_id]
        after = current_instances[instance_id]
        if str(before["class_id"]) != after.class_id:
            relabelled += 1
            events.append(
                {
                    "kind": "instance_class_changed",
                    "sample_id": after.sample_id,
                    "instance_id": instance_id,
                    "before_class_id": str(before["class_id"]),
                    "after_class_id": after.class_id,
                }
            )
        if str(before["mask_digest"]) != after.mask_sha256:
            masks_changed += 1
            events.append(
                {
                    "kind": "instance_mask_changed",
                    "sample_id": after.sample_id,
                    "instance_id": instance_id,
                    "before_mask_digest": str(before["mask_digest"]),
                    "after_mask_digest": after.mask_sha256,
                }
            )
    summary = {
        "samples_added": len(current_sample_ids - parent_sample_ids),
        "samples_removed": len(parent_sample_ids - current_sample_ids),
        "relabelled": relabelled,
        "instances_added": len(current_instance_ids - parent_instance_ids),
        "instances_removed": len(parent_instance_ids - current_instance_ids),
        "masks_changed": masks_changed,
        "scene_disposition_changed": disposition_changed,
        "split_changed": split_changed,
    }
    record = artifacts.write_json(
        f"{prefix}/version-diff.json",
        {
            "format": "screph.dataset-version-diff.v1",
            "task_ref": INSTANCE_SEGMENTATION_TASK_REF,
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
        producer="learning.segmentation_version",
    )
    return record, tuple(sorted(summary.items()))


def freeze_segmentation_version(
    request: SegmentationVersionRequest,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> FrozenSegmentationVersion:
    if not isinstance(request, SegmentationVersionRequest):
        raise TypeError("request must be SegmentationVersionRequest")
    checkpoint = checkpoint or (lambda: None)
    checkpoint()
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))

    with SegmentationDraftStore.open(request.database_path) as store:
        if store.revision != request.expected_revision:
            raise SegmentationVersionError(
                f"Draft revision changed: expected {request.expected_revision}, "
                f"found {store.revision}"
            )
        summary = store.summary()
        lineage = store.correction_lineage()
        classes = store.list_classes()
        samples = _all_active_samples(store)
        if not classes:
            raise SegmentationVersionError("Dataset has no classes")
        incomplete = tuple(
            sample.sample_id
            for sample in samples
            if sample.state.disposition is SegmentationSceneDisposition.UNANNOTATED
        )
        if incomplete:
            raise SegmentationVersionError(
                f"Dataset has {len(incomplete)} unannotated active images"
            )
        instances_by_sample = {
            sample.sample_id: store.list_instances(sample.sample_id)
            for sample in samples
        }
        class_ids = tuple(item.class_id for item in classes)
        class_names = tuple(item.name for item in classes)
        class_index = {class_id: index for index, class_id in enumerate(class_ids)}
        if any(
            item.class_id not in class_index
            for instances in instances_by_sample.values()
            for item in instances
        ):
            raise SegmentationVersionError("An instance references an unknown class")
        split, test_policy, split_group_by_sample = _split_samples(
            samples,
            instances_by_sample,
            class_ids=class_ids,
            validation_fraction=request.validation_fraction,
            test_fraction=request.test_fraction,
            seed=request.seed,
        )
        for sample in samples:
            checkpoint()
            path = artifacts.resolve_ref(sample.artifact_ref)
            if not path.is_file() or path.stat().st_size != sample.size_bytes:
                raise SegmentationVersionError(
                    f"Managed media receipt is stale: {sample.sample_id}"
                )
            if artifacts.current_digest(sample.artifact_ref) != sample.content_sha256:
                raise SegmentationVersionError(
                    f"Managed media digest changed: {sample.sample_id}"
                )
        if store.revision != request.expected_revision:
            raise SegmentationVersionError("Draft changed while version was frozen")

    version_token = uuid4().hex
    version_id = f"dataset-version:{version_token}"
    prefix = f"datasets/{request.dataset_token}/versions/{version_token}"
    created_at = utc_now()
    producer = "learning.segmentation_version"
    draft_snapshot = write_sqlite_draft_snapshot(
        artifacts,
        f"{prefix}/draft-snapshot.sqlite3",
        request.database_path,
        expected_draft_id=summary.draft_id,
        expected_revision=request.expected_revision,
        producer=producer,
    )
    ontology = artifacts.write_json(
        f"{prefix}/ontology.json",
        {
            "format": "screph.segmentation-ontology.v1",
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
        },
        producer=producer,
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
                "scene_disposition": sample.state.disposition.value,
            }
            for sample in samples
        ),
        checkpoint=checkpoint,
        producer=producer,
    )
    mask_records = {}
    for instances in instances_by_sample.values():
        for instance in instances:
            if instance.mask_sha256 in mask_records:
                continue
            record = artifacts.write_bytes(
                f"{prefix}/m/{len(mask_records):06d}.scmask",
                instance.mask.to_bytes(),
                media_type="application/vnd.screph.instance-mask",
                file_ext="scmask",
                producer=producer,
            )
            if record.content_sha256 != instance.mask_sha256:
                raise SegmentationVersionError("Published mask digest changed")
            mask_records[instance.mask_sha256] = record

    def instance_payload(item: SegmentationInstance) -> dict[str, object]:
        record = mask_records[item.mask_sha256]
        return {
            "instance_id": item.instance_id,
            "class_id": item.class_id,
            "class_index": class_index[item.class_id],
            "bbox": item.mask.bounds.to_bbox_payload(),
            "area": item.mask.area,
            "mask_ref": record.artifact_ref,
            "mask_digest": record.content_sha256,
            "mask_format": INSTANCE_MASK_FORMAT,
        }

    test_view = None
    if test_policy == "locked":
        test_view = write_jsonl(
            artifacts,
            f"{prefix}/segmentation-locked-test-view.jsonl",
            (
                {
                    "sample_id": sample.sample_id,
                    "artifact_ref": sample.artifact_ref,
                    "content_sha256": sample.content_sha256,
                    "width": sample.width,
                    "height": sample.height,
                    "group_id": split_group_by_sample[sample.sample_id],
                    "split": "test",
                    "instances": [
                        instance_payload(item)
                        for item in instances_by_sample[sample.sample_id]
                    ],
                }
                for sample in samples
                if split[sample.sample_id] == "test"
            ),
            checkpoint=checkpoint,
            producer=producer,
        )
    annotation_index = write_jsonl(
        artifacts,
        f"{prefix}/annotation-index.jsonl",
        (
            {
                **instance_payload(item),
                "sample_id": sample.sample_id,
                "source_kind": item.source_kind.value,
                "source_ref": item.source_ref,
            }
            for sample in samples
            for item in instances_by_sample[sample.sample_id]
        ),
        checkpoint=checkpoint,
        producer=producer,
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
        producer=producer,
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
        producer=producer,
    )
    training_view = write_jsonl(
        artifacts,
        f"{prefix}/segmentation-training-view.jsonl",
        (
            {
                "sample_id": sample.sample_id,
                "artifact_ref": sample.artifact_ref,
                "content_sha256": sample.content_sha256,
                "width": sample.width,
                "height": sample.height,
                "group_id": split_group_by_sample[sample.sample_id],
                "split": split[sample.sample_id],
                "instances": [
                    instance_payload(item)
                    for item in instances_by_sample[sample.sample_id]
                ],
            }
            for sample in samples
            if split[sample.sample_id] != "test"
        ),
        checkpoint=checkpoint,
        producer=producer,
    )
    approved_count = sum(
        sample.state.review_state is SegmentationReviewState.APPROVED
        for sample in samples
    )
    instance_count = sum(len(items) for items in instances_by_sample.values())
    quality_report = artifacts.write_json(
        f"{prefix}/quality-report.json",
        {
            "format": "screph.segmentation-quality.v1",
            "active_sample_count": len(samples),
            "instance_count": instance_count,
            "foreground_pixel_count": sum(
                item.mask.area
                for instances in instances_by_sample.values()
                for item in instances
            ),
            "split_group_count": len(set(split_group_by_sample.values())),
            "empty_sample_count": sum(
                sample.state.disposition is SegmentationSceneDisposition.EMPTY
                for sample in samples
            ),
            "approved_sample_count": approved_count,
            "needs_review_sample_count": sum(
                sample.state.review_state is SegmentationReviewState.NEEDS_REVIEW
                for sample in samples
            ),
            "class_instance_counts": {
                class_id: sum(
                    item.class_id == class_id
                    for instances in instances_by_sample.values()
                    for item in instances
                )
                for class_id in class_ids
            },
        },
        producer=producer,
    )
    dataset_card = artifacts.write_json(
        f"{prefix}/dataset-card.json",
        {
            "format": "screph.dataset-card.v1",
            "name": summary.name,
            "description": summary.description,
            "task_ref": INSTANCE_SEGMENTATION_TASK_REF,
            "purpose": (
                summary.description
                or "Instance-segmentation training in Screph"
            ),
            "limitations": [
                "Validation metrics apply only to the deterministic held-out split; "
                "samples with the same source group stay in one role."
            ],
        },
        producer=producer,
    )
    provenance_payload = {
        "format": "screph.segmentation-source-provenance.v1",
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
        "annotations": [
            verified_annotation_provenance_entry(
                artifacts,
                annotation_id=item.instance_id,
                source_kind=item.source_kind,
                source_ref=item.source_ref,
            )
            for sample in samples
            for item in instances_by_sample[sample.sample_id]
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
        producer=producer,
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
            {
                "sample_id": sample.sample_id,
                "content_sha256": sample.content_sha256,
                "group_id": split_group_by_sample[sample.sample_id],
                "split": split[sample.sample_id],
                "instances": [
                    [item.instance_id, item.class_id, item.mask_sha256]
                    for item in instances_by_sample[sample.sample_id]
                ],
            }
            for sample in samples
        ],
    }
    input_sha256 = sha256_bytes(canonical_json_bytes(input_payload))
    version_diff = None
    version_diff_summary: tuple[tuple[str, int], ...] = ()
    if lineage is not None:
        version_diff, version_diff_summary = _publish_version_diff(
            artifacts,
            prefix=prefix,
            version_id=version_id,
            lineage=lineage,
            samples=samples,
            instances_by_sample=instances_by_sample,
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
        "task_ref": INSTANCE_SEGMENTATION_TASK_REF,
        "ontology_ref": ontology.artifact_ref,
        "ontology_digest": ontology.content_sha256,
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
                    "transform_ref": "transform:segmentation-training-view-v1",
                    "artifact_ref": training_view.artifact_ref,
                    "content_sha256": training_view.content_sha256,
                },
                *(
                    [
                        {
                            "transform_ref": (
                                "transform:segmentation-locked-test-view-v1"
                            ),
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
            "geometry": "screph.geometry.v1",
            "instance_mask": INSTANCE_MASK_FORMAT,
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
        producer=producer,
    )
    checkpoint()
    return FrozenSegmentationVersion(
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
        test_view_ref=test_view.artifact_ref if test_view is not None else None,
        test_view_digest=(
            test_view.content_sha256 if test_view is not None else None
        ),
        split_ref=split_record.artifact_ref,
        split_digest=split_record.content_sha256,
        test_policy=test_policy,
        sample_count=len(samples),
        instance_count=instance_count,
        train_sample_count=sum(role == "train" for role in split.values()),
        validation_sample_count=sum(
            role == "validation" for role in split.values()
        ),
        test_sample_count=sum(role == "test" for role in split.values()),
        class_ids=class_ids,
        class_names=class_names,
    )


__all__ = [
    "FrozenSegmentationVersion",
    "SegmentationVersionError",
    "SegmentationVersionRequest",
    "freeze_segmentation_version",
]
