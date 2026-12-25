"""Task-specific TorchVision preprocessing shared by training and preview workers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
from typing import Any, Sequence

from project_core import ArtifactStore
from training_experiments.training_inputs import load_verified_training_experiment

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
PREPROCESSING_PREVIEW_RESULT_FORMAT = (
    "screph.image-training-preprocessing-preview-result.v1"
)
MAX_PREPROCESSING_PREVIEW_SAMPLES = 12
MAX_PREPROCESSING_PREVIEW_SCAN_ROWS = 256
_OBJECT_ANNOTATION_KEYS = {
    "detection.axis_aligned_boxes.v1": "objects",
    "segmentation.instance_masks.v1": "instances",
}


@dataclass(frozen=True, slots=True)
class PreprocessingPreviewContext:
    artifacts: ArtifactStore
    experiment: dict[str, object]
    augmentation_recipe: dict[str, object]
    rows: tuple[dict[str, object], ...]


def load_preprocessing_preview_context(
    spec: dict[str, object],
    *,
    expected_task_ref: str,
) -> PreprocessingPreviewContext:
    artifact_root = Path(str(spec["artifact_root"])).resolve(strict=True)
    artifacts = ArtifactStore(artifact_root)
    experiment = load_verified_training_experiment(
        artifacts, str(spec["experiment_spec_ref"]), str(spec["experiment_spec_digest"]),
        expected_task_ref=expected_task_ref,
    )

    training_view = experiment["training_data_view"]
    training_view_ref = str(training_view["materialization_ref"])
    training_view_digest = str(training_view["materialization_digest"])
    if artifacts.current_digest(training_view_ref) != training_view_digest:
        raise RuntimeError("Training view digest changed")

    recipe = experiment["recipe"]
    augmentation_ref = str(recipe["augmentation_recipe_ref"])
    augmentation_digest = str(recipe["augmentation_recipe_digest"])
    if artifacts.current_digest(augmentation_ref) != augmentation_digest:
        raise RuntimeError("Augmentation recipe digest changed")
    augmentation_recipe = json.loads(
        artifacts.resolve_ref(augmentation_ref).read_text(encoding="utf-8")
    )
    if not isinstance(augmentation_recipe, dict):
        raise RuntimeError("Augmentation recipe is not an object")

    max_samples = int(spec["max_samples"])
    candidates: list[dict[str, object]] = []
    with artifacts.resolve_ref(training_view_ref).open(
        "r",
        encoding="utf-8",
    ) as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise RuntimeError(f"Training view row {line_number} is not an object")
            if row.get("split") != "train":
                continue
            candidates.append(row)
            if len(candidates) == MAX_PREPROCESSING_PREVIEW_SCAN_ROWS:
                break
    if not candidates:
        raise RuntimeError("Training view contains no train samples")
    rows = _select_preview_rows(
        candidates,
        max_samples=max_samples,
        task_ref=expected_task_ref,
    )
    return PreprocessingPreviewContext(
        artifacts=artifacts,
        experiment=experiment,
        augmentation_recipe=augmentation_recipe,
        rows=tuple(rows),
    )


def _select_preview_rows(
    candidates: Sequence[dict[str, object]],
    *,
    max_samples: int,
    task_ref: str,
) -> tuple[dict[str, object], ...]:
    if task_ref == "classification.single_label.v1":
        by_class: dict[str, list[dict[str, object]]] = {}
        for row in candidates:
            by_class.setdefault(str(row["class_id"]), []).append(row)
        selected: list[dict[str, object]] = []
        while len(selected) < max_samples:
            previous_count = len(selected)
            for class_id in sorted(by_class):
                rows = by_class[class_id]
                if rows:
                    selected.append(rows.pop(0))
                    if len(selected) == max_samples:
                        break
            if len(selected) == previous_count:
                break
        return tuple(selected)

    try:
        annotation_key = _OBJECT_ANNOTATION_KEYS[task_ref]
    except KeyError as error:
        raise ValueError(f"Unsupported preview task: {task_ref}") from error
    remaining = list(candidates)
    selected = []
    covered_classes: set[str] = set()
    while remaining and len(selected) < max_samples:
        best_index = max(
            range(len(remaining)),
            key=lambda index: len(
                {
                    str(item["class_id"])
                    for item in remaining[index].get(annotation_key, ())
                }
                - covered_classes
            ),
        )
        row = remaining.pop(best_index)
        new_classes = {
            str(item["class_id"]) for item in row.get(annotation_key, ())
        } - covered_classes
        if not new_classes:
            remaining.insert(best_index, row)
            break
        selected.append(row)
        covered_classes.update(new_classes)
    empty_index = next(
        (
            index
            for index, row in enumerate(remaining)
            if not tuple(row.get(annotation_key, ()))
        ),
        None,
    )
    if empty_index is not None and len(selected) < max_samples:
        selected.append(remaining.pop(empty_index))
    selected.extend(remaining[: max_samples - len(selected)])
    return tuple(selected)


def save_preview_png(image, output_dir: Path, filename: str) -> tuple[str, str]:
    target = output_dir / filename
    temporary = output_dir / f"{filename}.tmp"
    image.save(temporary, format="PNG")
    os.replace(temporary, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return str(target.resolve(strict=True)), f"sha256:{digest}"


def build_classification_training_transform(
    transforms,
    image_size: int,
    *,
    augmentation: bool,
):
    normalization = transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD)
    if augmentation:
        return transforms.Compose(
            (
                transforms.RandomResizedCrop(
                    int(image_size),
                    scale=(0.85, 1.0),
                    ratio=(0.9, 1.1),
                ),
                transforms.ColorJitter(brightness=0.08, contrast=0.08),
                transforms.ToTensor(),
                normalization,
            )
        )
    return build_classification_evaluation_transform(transforms, image_size)


def build_classification_evaluation_transform(transforms, image_size: int):
    return transforms.Compose(
        (
            transforms.Resize((int(image_size), int(image_size))),
            transforms.ToTensor(),
            transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
        )
    )


def denormalize_tensor_to_pil(
    tensor,
    *,
    transform_functional,
    mean: Sequence[float] = IMAGENET_MEAN,
    std: Sequence[float] = IMAGENET_STD,
):
    mean_tensor = tensor.new_tensor(tuple(float(value) for value in mean)).view(
        -1,
        1,
        1,
    )
    std_tensor = tensor.new_tensor(tuple(float(value) for value in std)).view(
        -1,
        1,
        1,
    )
    display = tensor.detach().cpu().mul(std_tensor).add(mean_tensor).clamp(0.0, 1.0)
    return transform_functional.to_pil_image(display)


@dataclass(frozen=True, slots=True)
class DetectionAugmentationResult:
    image: Any
    boxes: tuple[tuple[float, float, float, float], ...]
    horizontally_flipped: bool


def build_detection_color_jitter(transforms):
    return transforms.ColorJitter(brightness=0.08, contrast=0.08)


def apply_detection_training_augmentation(
    image,
    boxes: Sequence[Sequence[float]],
    *,
    enabled: bool,
    color_jitter,
    transform_functional,
) -> DetectionAugmentationResult:
    normalized = tuple(tuple(float(value) for value in box) for box in boxes)
    if not enabled:
        return DetectionAugmentationResult(image, normalized, False)

    transformed = color_jitter(image)
    if random.random() >= 0.5:
        return DetectionAugmentationResult(transformed, normalized, False)

    width = float(image.width)
    flipped = tuple(
        (width - box[2], box[1], width - box[0], box[3]) for box in normalized
    )
    return DetectionAugmentationResult(
        transform_functional.hflip(transformed),
        flipped,
        True,
    )


def detection_model_input_preview(
    torch,
    transform_functional,
    model,
    image,
    boxes: Sequence[Sequence[float]],
):
    """Apply the detector's own GeneralizedRCNNTransform and invert it for display."""

    normalized_boxes = tuple(tuple(float(value) for value in box) for box in boxes)
    tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
    target = {
        "boxes": (
            torch.tensor(normalized_boxes, dtype=torch.float32)
            if normalized_boxes
            else torch.zeros((0, 4), dtype=torch.float32)
        ),
        "labels": torch.ones((len(normalized_boxes),), dtype=torch.int64),
    }
    with torch.no_grad():
        image_list, targets = model.transform([tensor], [target])
    model_tensor = image_list.tensors[0]
    display = denormalize_tensor_to_pil(
        model_tensor,
        transform_functional=transform_functional,
        mean=model.transform.image_mean,
        std=model.transform.image_std,
    )
    transformed_boxes = tuple(
        tuple(float(value) for value in box)
        for box in targets[0]["boxes"].detach().cpu().tolist()
    )
    resized_height, resized_width = image_list.image_sizes[0]
    return (
        display,
        transformed_boxes,
        (int(resized_width), int(resized_height)),
        (int(model_tensor.shape[2]), int(model_tensor.shape[1])),
    )


__all__ = [
    "DetectionAugmentationResult",
    "IMAGENET_MEAN",
    "IMAGENET_STD",
    "MAX_PREPROCESSING_PREVIEW_SAMPLES",
    "MAX_PREPROCESSING_PREVIEW_SCAN_ROWS",
    "PREPROCESSING_PREVIEW_RESULT_FORMAT",
    "PreprocessingPreviewContext",
    "apply_detection_training_augmentation",
    "build_classification_evaluation_transform",
    "build_classification_training_transform",
    "build_detection_color_jitter",
    "denormalize_tensor_to_pil",
    "detection_model_input_preview",
    "load_preprocessing_preview_context",
    "save_preview_png",
]
