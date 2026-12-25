"""Pure dataset-evidence aggregation for training recipe advice.

The input contract deliberately contains no artifact loader and accepts only
already selected ``train``/``validation`` rows.  A locked-test row is rejected
before any statistic is computed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import math

from .contracts import (
    QuantileSummary,
    TrainingClassCount,
    TrainingDatasetIdentity,
    TrainingDatasetProfile,
)
from ..model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)

TRAIN_SPLIT = "train"
VALIDATION_SPLIT = "validation"
_ALLOWED_SPLITS = {TRAIN_SPLIT, VALIDATION_SPLIT}


class TrainingDatasetProfileError(ValueError):
    """Raised when profile evidence is incomplete, unsafe, or inconsistent."""


def build_training_dataset_profile(
    *,
    task_ref: str,
    identity: TrainingDatasetIdentity,
    class_ids: tuple[str, ...],
    rows: Sequence[Mapping[str, object]],
) -> TrainingDatasetProfile:
    """Aggregate one exact non-test view into a canonical profile.

    ``rows`` is a narrow adapter DTO, not the persisted training-view schema.
    This keeps the profiler independent from ``learning_data`` and forces the
    future owner adapter to remove artifact paths and locked-test content.
    """

    if not isinstance(identity, TrainingDatasetIdentity):
        raise TypeError("identity must be TrainingDatasetIdentity")
    if type(class_ids) is not tuple or not class_ids:
        raise TrainingDatasetProfileError("class_ids must be a non-empty tuple")
    if any(type(value) is not str or not value for value in class_ids):
        raise TrainingDatasetProfileError("class_ids must contain non-empty strings")
    if len(class_ids) != len(set(class_ids)):
        raise TrainingDatasetProfileError("class_ids must be unique")
    if task_ref not in {
        CLASSIFICATION_TASK_REF,
        DETECTION_TASK_REF,
        INSTANCE_SEGMENTATION_TASK_REF,
    }:
        raise TrainingDatasetProfileError(f"Unsupported training task: {task_ref!r}")
    if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
        raise TypeError("rows must be a sequence of mappings")
    if not rows:
        raise TrainingDatasetProfileError("Dataset profile rows cannot be empty")

    train_counts = {class_id: 0 for class_id in class_ids}
    validation_counts = {class_id: 0 for class_id in class_ids}
    sample_ids: set[str] = set()
    group_roles: dict[str, str] = {}
    train_groups: set[str] = set()
    validation_groups: set[str] = set()
    split_counts = {TRAIN_SPLIT: 0, VALIDATION_SPLIT: 0}
    widths: list[float] = []
    heights: list[float] = []
    image_aspects: list[float] = []
    bbox_area_ratios: list[float] = []
    bbox_aspects: list[float] = []
    mask_area_ratios: list[float] = []
    approximation_flags: set[str] = set()
    object_count = 0
    instance_count = 0
    empty_sample_count = 0

    for raw_row in rows:
        row = _require_mapping(raw_row, "profile row")
        sample_id, group_id, split, width, height = _common_row_fields(
            row,
            task_ref=task_ref,
        )
        if sample_id in sample_ids:
            raise TrainingDatasetProfileError(
                f"Duplicate dataset profile sample_id: {sample_id!r}"
            )
        sample_ids.add(sample_id)
        existing_role = group_roles.setdefault(group_id, split)
        if existing_role != split:
            raise TrainingDatasetProfileError(
                f"Split group {group_id!r} appears in multiple roles"
            )
        (train_groups if split == TRAIN_SPLIT else validation_groups).add(group_id)
        split_counts[split] += 1
        widths.append(float(width))
        heights.append(float(height))
        image_aspects.append(_rounded(width / height))

        counts = train_counts if split == TRAIN_SPLIT else validation_counts
        if task_ref == CLASSIFICATION_TASK_REF:
            class_id = _required_text(row["class_id"], "class_id")
            _require_known_class(class_id, class_ids)
            counts[class_id] += 1
            continue

        if task_ref == DETECTION_TASK_REF:
            objects = _required_array(row["objects"], "objects")
            if not objects:
                empty_sample_count += 1
            for raw_object in objects:
                item = _require_mapping(raw_object, "detection object")
                _require_exact_fields(
                    item,
                    {"class_id", "bbox"},
                    "detection object",
                )
                class_id = _required_text(item["class_id"], "class_id")
                _require_known_class(class_id, class_ids)
                bbox_width, bbox_height = _validated_bbox(
                    item["bbox"], image_width=width, image_height=height
                )
                counts[class_id] += 1
                object_count += 1
                bbox_area_ratios.append(
                    _rounded((bbox_width * bbox_height) / (width * height))
                )
                bbox_aspects.append(_rounded(bbox_width / bbox_height))
            continue

        instances = _required_array(row["instances"], "instances")
        if not instances:
            empty_sample_count += 1
        for raw_instance in instances:
            item = _require_mapping(raw_instance, "segmentation instance")
            _require_exact_fields(
                item,
                {"class_id", "area", "bbox", "approximation_flags"},
                "segmentation instance",
            )
            class_id = _required_text(item["class_id"], "class_id")
            _require_known_class(class_id, class_ids)
            area = _required_int(item["area"], "area", minimum=1)
            if area > width * height:
                raise TrainingDatasetProfileError(
                    "Segmentation instance area exceeds image area"
                )
            bbox_width, bbox_height = _validated_bbox(
                item["bbox"], image_width=width, image_height=height
            )
            flags = tuple(
                _required_text(value, "approximation_flags[]")
                for value in _required_array(
                    item["approximation_flags"], "approximation_flags"
                )
            )
            if len(flags) != len(set(flags)):
                raise TrainingDatasetProfileError(
                    "Segmentation approximation flags must be unique"
                )
            approximation_flags.update(flags)
            counts[class_id] += 1
            instance_count += 1
            mask_area_ratios.append(_rounded(area / (width * height)))
            bbox_aspects.append(_rounded(bbox_width / bbox_height))

    class_counts = tuple(
        TrainingClassCount(
            class_id=class_id,
            train_count=train_counts[class_id],
            validation_count=validation_counts[class_id],
        )
        for class_id in class_ids
    )
    imbalance = _class_imbalance_ratio(train_counts.values())
    warnings = _profile_warnings(
        class_counts=class_counts,
        train_sample_count=split_counts[TRAIN_SPLIT],
        validation_sample_count=split_counts[VALIDATION_SPLIT],
        empty_sample_count=empty_sample_count,
        annotation_area_ratios=(
            bbox_area_ratios if task_ref == DETECTION_TASK_REF else mask_area_ratios
        ),
        approximation_flags=approximation_flags,
        class_imbalance_ratio=imbalance,
    )
    return TrainingDatasetProfile(
        task_ref=task_ref,
        identity=identity,
        train_sample_count=split_counts[TRAIN_SPLIT],
        validation_sample_count=split_counts[VALIDATION_SPLIT],
        train_group_count=len(train_groups),
        validation_group_count=len(validation_groups),
        class_counts=class_counts,
        class_imbalance_ratio=imbalance,
        image_width_px=_quantiles(widths),
        image_height_px=_quantiles(heights),
        image_aspect_ratio=_quantiles(image_aspects),
        object_count=object_count,
        instance_count=instance_count,
        empty_sample_count=empty_sample_count,
        bbox_area_ratio=(_quantiles(bbox_area_ratios) if bbox_area_ratios else None),
        bbox_aspect_ratio=(_quantiles(bbox_aspects) if bbox_aspects else None),
        mask_area_ratio=(_quantiles(mask_area_ratios) if mask_area_ratios else None),
        approximation_flags=tuple(sorted(approximation_flags)),
        warnings=tuple(sorted(warnings)),
    )


def _common_row_fields(
    row: Mapping[str, object],
    *,
    task_ref: str,
) -> tuple[str, str, str, int, int]:
    expected = {"sample_id", "group_id", "split", "width", "height"}
    if task_ref == CLASSIFICATION_TASK_REF:
        expected.add("class_id")
    elif task_ref == DETECTION_TASK_REF:
        expected.add("objects")
    else:
        expected.add("instances")
    _require_exact_fields(row, expected, "profile row")
    sample_id = _required_text(row["sample_id"], "sample_id")
    group_id = _required_text(row["group_id"], "group_id")
    split = _required_text(row["split"], "split")
    if split == "test":
        raise TrainingDatasetProfileError(
            "Locked-test rows are forbidden in a training dataset profile"
        )
    if split not in _ALLOWED_SPLITS:
        raise TrainingDatasetProfileError(
            f"Unsupported dataset profile split: {split!r}"
        )
    width = _required_int(row["width"], "width", minimum=1)
    height = _required_int(row["height"], "height", minimum=1)
    return sample_id, group_id, split, width, height


def _profile_warnings(
    *,
    class_counts: tuple[TrainingClassCount, ...],
    train_sample_count: int,
    validation_sample_count: int,
    empty_sample_count: int,
    annotation_area_ratios: list[float],
    approximation_flags: set[str],
    class_imbalance_ratio: float | None,
) -> set[str]:
    warnings: set[str] = set()
    class_count = len(class_counts)
    if train_sample_count < max(20, class_count * 5):
        warnings.add("dataset_profile.small_training_set")
    if validation_sample_count < max(2, class_count):
        warnings.add("dataset_profile.small_validation_set")
    if any(item.train_count == 0 for item in class_counts):
        warnings.add("dataset_profile.class_missing_from_training")
    elif any(item.train_count < 5 for item in class_counts):
        warnings.add("dataset_profile.rare_training_class")
    if any(item.validation_count == 0 for item in class_counts):
        warnings.add("dataset_profile.class_missing_from_validation")
    if class_imbalance_ratio is not None and class_imbalance_ratio >= 4.0:
        warnings.add("dataset_profile.class_imbalance")
    total_samples = train_sample_count + validation_sample_count
    if total_samples and empty_sample_count / total_samples >= 0.5:
        warnings.add("dataset_profile.many_empty_samples")
    if annotation_area_ratios and _quantile_value(annotation_area_ratios, 0.25) < 0.01:
        warnings.add("dataset_profile.many_small_annotations")
    if approximation_flags:
        warnings.add("dataset_profile.approximate_mask_evidence")
    return warnings


def _class_imbalance_ratio(values: Iterable[int]) -> float | None:
    positive = sorted(value for value in values if value > 0)
    if len(positive) < 2:
        return None
    return _rounded(positive[-1] / positive[0])


def _quantiles(values: Sequence[float]) -> QuantileSummary:
    if not values:
        raise TrainingDatasetProfileError("Cannot summarize empty evidence")
    return QuantileSummary(
        minimum=_rounded(min(values)),
        p25=_rounded(_quantile_value(values, 0.25)),
        median=_rounded(_quantile_value(values, 0.5)),
        p75=_rounded(_quantile_value(values, 0.75)),
        maximum=_rounded(max(values)),
    )


def _quantile_value(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _validated_bbox(
    value: object,
    *,
    image_width: int,
    image_height: int,
) -> tuple[float, float]:
    bbox = _require_mapping(value, "bbox")
    _require_exact_fields(bbox, {"x", "y", "w", "h"}, "bbox")
    x = _required_number(bbox["x"], "bbox.x")
    y = _required_number(bbox["y"], "bbox.y")
    width = _required_number(bbox["w"], "bbox.w")
    height = _required_number(bbox["h"], "bbox.h")
    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise TrainingDatasetProfileError("bbox must have positive in-bounds geometry")
    if x + width > image_width + 1e-9 or y + height > image_height + 1e-9:
        raise TrainingDatasetProfileError("bbox exceeds image bounds")
    return width, height


def _require_known_class(class_id: str, class_ids: tuple[str, ...]) -> None:
    if class_id not in class_ids:
        raise TrainingDatasetProfileError(
            f"Unknown class_id in dataset profile: {class_id!r}"
        )


def _require_mapping(value: object, field_name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or any(type(key) is not str for key in value):
        raise TrainingDatasetProfileError(f"{field_name} must be an object")
    return value


def _require_exact_fields(
    value: Mapping[str, object], expected: set[str], field_name: str
) -> None:
    if set(value) != expected:
        raise TrainingDatasetProfileError(f"{field_name} fields differ")


def _required_array(
    value: object, field_name: str
) -> list[object] | tuple[object, ...]:
    if type(value) not in {list, tuple}:
        raise TrainingDatasetProfileError(f"{field_name} must be an array")
    return value


def _required_text(value: object, field_name: str) -> str:
    if type(value) is not str or not value:
        raise TrainingDatasetProfileError(f"{field_name} must be non-empty str")
    return value


def _required_int(value: object, field_name: str, *, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise TrainingDatasetProfileError(f"{field_name} must be int >= {minimum}")
    return value


def _required_number(value: object, field_name: str) -> float:
    if type(value) not in {int, float} or not math.isfinite(float(value)):
        raise TrainingDatasetProfileError(f"{field_name} must be finite number")
    return float(value)


def _rounded(value: float) -> float:
    return round(float(value), 12)


__all__ = [
    "TRAIN_SPLIT",
    "VALIDATION_SPLIT",
    "TrainingDatasetProfileError",
    "build_training_dataset_profile",
]
