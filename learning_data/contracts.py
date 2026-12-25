"""Semantic invariants for immutable dataset and annotation v1 records.

JSON Schema closes the wire shape. These functions enforce relationships that
cannot be expressed clearly in the schema and deliberately return errors rather
than normalising invalid data.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from project_core.serialization import CanonicalJsonError, canonical_json_bytes
from schemas.contract_validation import contract_schema_errors

ANNOTATION_REVISION_SCHEMA_RESOURCE = "screph-dataset-annotation-1.0.0.schema.json"
ANNOTATION_HEAD_SCHEMA_RESOURCE = "screph-dataset-annotation-head-1.0.0.schema.json"
DATASET_CATALOG_SCHEMA_RESOURCE = "screph-dataset-catalog-1.0.0.schema.json"
DATASET_VERSION_SCHEMA_RESOURCE = "screph-dataset-version-1.0.0.schema.json"


class AnnotationContractError(ValueError):
    """A dataset truth object violates its accepted v1 contract."""


def _wire_errors(
    schema_resource: str,
    payload: Mapping[str, Any],
) -> tuple[str, ...]:
    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    try:
        canonical_json_bytes(dict(payload))
    except (CanonicalJsonError, TypeError, ValueError) as exc:
        return (f"$: not Screph Canonical JSON V1: {exc}",)
    return contract_schema_errors(schema_resource, payload)


def _parent_pair_errors(
    *,
    revision: int,
    parent_ref: object,
    parent_digest: object,
    ref_path: str,
    digest_path: str,
) -> list[str]:
    errors: list[str] = []
    ref_is_null = parent_ref is None
    digest_is_null = parent_digest is None
    if ref_is_null != digest_is_null:
        errors.append(
            f"{ref_path}/{digest_path}: parent ref and digest must be both null or both set"
        )
    if revision == 1 and not ref_is_null:
        errors.append(f"{ref_path}: revision 1 must not have a parent")
    if revision > 1 and ref_is_null:
        errors.append(f"{ref_path}: revision >1 requires a parent")
    return errors


def _geometry_bounds_errors(
    geometry: Mapping[str, Any],
    *,
    index: int,
    source_width: int,
    source_height: int,
) -> list[str]:
    errors: list[str] = []
    prefix = f"$.annotations[{index}].geometry"
    bbox = geometry["bbox"]
    x = float(bbox["x"])
    y = float(bbox["y"])
    width = float(bbox["w"])
    height = float(bbox["h"])
    if not all(math.isfinite(value) for value in (x, y, width, height)):
        errors.append(f"{prefix}.bbox: coordinates must be finite")
    elif geometry["type"] in {"rect", "ellipse"} and (width <= 0 or height <= 0):
        errors.append(f"{prefix}.bbox: area geometry must have positive dimensions")
    elif x + width > source_width or y + height > source_height:
        errors.append(f"{prefix}.bbox: geometry exceeds source image bounds")
    for point_index, point in enumerate(geometry.get("points", ())):
        px = float(point[0])
        py = float(point[1])
        if not math.isfinite(px) or not math.isfinite(py):
            errors.append(f"{prefix}.points[{point_index}]: coordinates must be finite")
        elif px > source_width or py > source_height:
            errors.append(
                f"{prefix}.points[{point_index}]: point exceeds source image bounds"
            )
    return errors


def annotation_revision_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Validate a revision, including task/disposition/provenance invariants."""

    wire_errors = _wire_errors(ANNOTATION_REVISION_SCHEMA_RESOURCE, payload)
    if wire_errors:
        return wire_errors

    errors = _parent_pair_errors(
        revision=int(payload["revision"]),
        parent_ref=payload["parent_revision_ref"],
        parent_digest=payload["parent_revision_digest"],
        ref_path="$.parent_revision_ref",
        digest_path="$.parent_revision_digest",
    )
    annotations = tuple(payload["annotations"])
    object_ids = tuple(str(item["object_id"]) for item in annotations)
    if len(object_ids) != len(set(object_ids)):
        errors.append("$.annotations: object_id values must be unique")

    disposition = str(payload["scene_disposition"])
    if disposition == "annotated" and not annotations:
        errors.append("$.annotations: annotated scenes require at least one object")
    if disposition in {"unannotated", "empty", "not_applicable"} and annotations:
        errors.append(f"$.annotations: {disposition} scenes must not contain objects")
    if payload["document_state"] == "approved":
        if disposition == "unannotated":
            errors.append(
                "$.scene_disposition: approved documents cannot be unannotated"
            )
        if not payload["review_actor_refs"]:
            errors.append("$.review_actor_refs: approved documents require a reviewer")
    document_reviewers = tuple(str(item) for item in payload["review_actor_refs"])
    if document_reviewers != tuple(sorted(document_reviewers)):
        errors.append("$.review_actor_refs: entries must be sorted")

    task_ref = str(payload["task_ref"])
    if task_ref == "classification.single_label.v1":
        if len(annotations) > 1:
            errors.append(
                "$.annotations: single-label classification allows one object"
            )
        if any(item["kind"] != "classification" for item in annotations):
            errors.append("$.annotations: classification task forbids geometry objects")
    elif task_ref == "detection.axis_aligned_boxes.v1":
        if any(item["kind"] != "geometry" for item in annotations):
            errors.append("$.annotations: detection task requires geometry objects")
        if any(item.get("geometry", {}).get("type") != "rect" for item in annotations):
            errors.append(
                "$.annotations: axis-aligned detection accepts rect geometry only"
            )

    expected_digest = payload["source_media_sha256"]
    expected_size = payload["source_size_px"]
    for index, item in enumerate(annotations):
        object_reviewers = tuple(str(value) for value in item["reviewer_refs"])
        if object_reviewers != tuple(sorted(object_reviewers)):
            errors.append(
                f"$.annotations[{index}].reviewer_refs: entries must be sorted"
            )
        provenance = item["provenance"]
        human = provenance["source_kind"] == "human"
        if human and provenance["source_ref"] is not None:
            errors.append(
                f"$.annotations[{index}].provenance.source_ref: human input must not claim an external source"
            )
        if not human and provenance["source_ref"] is None:
            errors.append(
                f"$.annotations[{index}].provenance.source_ref: non-human input requires provenance"
            )
        geometry = item.get("geometry")
        if geometry is None:
            continue
        if geometry["space"] != "source_image_px":
            errors.append(
                f"$.annotations[{index}].geometry.space: dataset truth requires source_image_px"
            )
        if geometry["source"]["content_sha256"] != expected_digest:
            errors.append(
                f"$.annotations[{index}].geometry.source.content_sha256: source digest mismatch"
            )
        if geometry["source"]["size_px"] != expected_size:
            errors.append(
                f"$.annotations[{index}].geometry.source.size_px: source size mismatch"
            )
        errors.extend(
            _geometry_bounds_errors(
                geometry,
                index=index,
                source_width=int(expected_size["w"]),
                source_height=int(expected_size["h"]),
            )
        )

    transaction = payload["transaction"]
    human_transaction = transaction["source_kind"] == "human"
    if human_transaction and transaction["source_ref"] is not None:
        errors.append("$.transaction.source_ref: human transaction must be local")
    if not human_transaction and transaction["source_ref"] is None:
        errors.append(
            "$.transaction.source_ref: non-human transaction requires provenance"
        )
    return tuple(errors)


def annotation_head_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    wire_errors = _wire_errors(ANNOTATION_HEAD_SCHEMA_RESOURCE, payload)
    if wire_errors:
        return wire_errors
    errors: list[str] = []
    revision = int(payload["head_revision"])
    previous = payload["previous_head_digest"]
    if revision == 1 and previous is not None:
        errors.append("$.previous_head_digest: head revision 1 must not have a parent")
    if revision > 1 and previous is None:
        errors.append("$.previous_head_digest: head revision >1 requires a parent")
    return tuple(errors)


def dataset_catalog_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    wire_errors = _wire_errors(DATASET_CATALOG_SCHEMA_RESOURCE, payload)
    if wire_errors:
        return wire_errors
    errors = _parent_pair_errors(
        revision=int(payload["revision"]),
        parent_ref=payload["parent_catalog_ref"],
        parent_digest=payload["parent_catalog_digest"],
        ref_path="$.parent_catalog_ref",
        digest_path="$.parent_catalog_digest",
    )
    datasets = tuple(payload["datasets"])
    dataset_ids = tuple(str(item["dataset_id"]) for item in datasets)
    if len(dataset_ids) != len(set(dataset_ids)):
        errors.append("$.datasets: dataset_id values must be unique")
    if dataset_ids != tuple(sorted(dataset_ids)):
        errors.append("$.datasets: registrations must be sorted by dataset_id")
    for index, item in enumerate(datasets):
        ref_is_null = item["latest_version_ref"] is None
        digest_is_null = item["latest_version_digest"] is None
        if ref_is_null != digest_is_null:
            errors.append(
                f"$.datasets[{index}]: latest version ref and digest must be both null or both set"
            )
    return tuple(errors)


def dataset_version_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    wire_errors = _wire_errors(DATASET_VERSION_SCHEMA_RESOURCE, payload)
    if wire_errors:
        return wire_errors
    errors: list[str] = []
    if int(payload["approved_sample_count"]) > int(payload["sample_count"]):
        errors.append("$.approved_sample_count: cannot exceed sample_count")
    transforms = tuple(payload["materialized_transforms"])
    transform_refs = tuple(str(item["transform_ref"]) for item in transforms)
    if len(transform_refs) != len(set(transform_refs)):
        errors.append("$.materialized_transforms: transform_ref values must be unique")
    if transform_refs != tuple(sorted(transform_refs)):
        errors.append(
            "$.materialized_transforms: entries must be sorted by transform_ref"
        )
    warning_refs = tuple(str(item) for item in payload["acknowledged_warning_refs"])
    if warning_refs != tuple(sorted(warning_refs)):
        errors.append("$.acknowledged_warning_refs: entries must be sorted")
    parent_ref = payload.get("parent_version_ref")
    parent_digest = payload.get("parent_version_digest")
    diff_ref = payload.get("version_diff_ref")
    diff_digest = payload.get("version_diff_digest")
    if (parent_ref is None) != (parent_digest is None):
        errors.append(
            "$.parent_version_ref/$.parent_version_digest: values must be both absent or both set"
        )
    if (diff_ref is None) != (diff_digest is None):
        errors.append(
            "$.version_diff_ref/$.version_diff_digest: values must be both absent or both set"
        )
    if (parent_ref is None) != (diff_ref is None):
        errors.append(
            "$.parent_version_ref/$.version_diff_ref: correction lineage requires both parent and diff"
        )
    return tuple(errors)


def _require_valid(
    payload: Mapping[str, Any],
    validator: Callable[[Mapping[str, Any]], Sequence[str]],
    noun: str,
) -> None:
    errors = validator(payload)
    if errors:
        raise AnnotationContractError(f"Invalid {noun}: " + "; ".join(errors))


def require_valid_annotation_revision(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, annotation_revision_errors, "annotation revision")


def require_valid_annotation_head(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, annotation_head_errors, "annotation head")


def require_valid_dataset_catalog(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, dataset_catalog_errors, "dataset catalog")


def require_valid_dataset_version(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, dataset_version_errors, "dataset version")


__all__ = [
    "ANNOTATION_HEAD_SCHEMA_RESOURCE",
    "ANNOTATION_REVISION_SCHEMA_RESOURCE",
    "DATASET_CATALOG_SCHEMA_RESOURCE",
    "DATASET_VERSION_SCHEMA_RESOURCE",
    "AnnotationContractError",
    "annotation_head_errors",
    "annotation_revision_errors",
    "dataset_catalog_errors",
    "dataset_version_errors",
    "require_valid_annotation_head",
    "require_valid_annotation_revision",
    "require_valid_dataset_catalog",
    "require_valid_dataset_version",
]
