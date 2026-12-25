"""Isolated TorchVision Mask R-CNN worker for instance segmentation."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
import os
from pathlib import Path
import random
import sys

from learning_data import (
    BinaryInstanceMask,
    INSTANCE_MASK_FORMAT,
    encode_instance_mask_transport,
)
from project_core import ArtifactStore
from training_experiments.training_inputs import TrainingInputError, load_verified_training_experiment
from training_experiments.segmentation_metrics import (
    evaluate_instance_segmentation,
)
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from training_experiments.torchvision_weights import (
    INSTANCE_SEGMENTATION_TASK_REF,
    RUNTIME_PROBE_RESULT_FORMAT,
    TorchVisionWeightError,
    load_verified_torchvision_state,
    probe_torchvision_weight,
    torchvision_weight_asset,
)
from training_experiments.vision_preprocessing import (
    MAX_PREPROCESSING_PREVIEW_SAMPLES,
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
    apply_detection_training_augmentation,
    build_detection_color_jitter,
    denormalize_tensor_to_pil,
    load_preprocessing_preview_context,
    save_preview_png,
)
from training_experiments.worker_protocol import write_worker_event
from screph_process.messages import translate

WORKER_SPEC_FORMAT = "screph.segmentation-training-worker.v1"
BASE_PREPARATION_SPEC_FORMAT = "screph.segmentation-base-preparation.v1"
PREPROCESSING_PREVIEW_SPEC_FORMAT = "screph.segmentation-preprocessing-preview.v1"
RUNTIME_PROBE_SPEC_FORMAT = "screph.segmentation-runtime-probe.v1"
BASE_CHECKPOINT_FORMAT = "screph.torchvision-instance-segmenter-base.v1"
ARCHITECTURE = "maskrcnn_resnet50_fpn"
ARCHITECTURES = frozenset({ARCHITECTURE, "maskrcnn_resnet50_fpn_v2"})
TASK_REF = INSTANCE_SEGMENTATION_TASK_REF


class SegmentationWorkerError(RuntimeError):
    pass


def _emit(event: str, **payload: object) -> None:
    write_worker_event({"event": event, **payload})


def _await_supervisor_activation(token: str) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise SegmentationWorkerError(
            "Training worker was not activated by its exact supervisor"
        )


def _read_spec(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SegmentationWorkerError("Unsupported segmentation worker spec")
    training_required = {
        "format",
        "run_id",
        "attempt_id",
        "artifact_root",
        "experiment_spec_ref",
        "experiment_spec_digest",
        "dataset_version_ref",
        "dataset_version_digest",
        "training_view_ref",
        "training_view_digest",
        "base_model_ref",
        "base_model_digest",
        "output_dir",
        "architecture",
        "epochs",
        "batch_size",
        "learning_rate",
        "image_size",
        "seed",
        "device",
        "augmentation",
        "max_output_bytes",
        "class_ids",
        "class_names",
        "resume_checkpoint_ref",
        "resume_checkpoint_digest",
    }
    base_required = {
        "format",
        "output_dir",
        "architecture",
        "pretrained",
        "class_count",
        "image_size",
        "seed",
        "requested_device",
    }
    preview_required = {
        "format",
        "artifact_root",
        "experiment_spec_ref",
        "experiment_spec_digest",
        "architecture",
        "output_dir",
        "preview_seed",
        "max_samples",
    }
    runtime_probe_required = {"format", "architecture"}
    payload_format = payload.get("format")
    if payload_format == WORKER_SPEC_FORMAT:
        required = training_required
    elif payload_format == BASE_PREPARATION_SPEC_FORMAT:
        required = base_required
    elif payload_format == PREPROCESSING_PREVIEW_SPEC_FORMAT:
        required = preview_required
    elif payload_format == RUNTIME_PROBE_SPEC_FORMAT:
        required = runtime_probe_required
    else:
        raise SegmentationWorkerError("Unsupported segmentation worker spec")
    if set(payload) != required:
        missing = sorted(required - set(payload))
        extra = sorted(set(payload) - required)
        raise SegmentationWorkerError(
            f"Worker spec fields differ: missing={missing}, extra={extra}"
        )
    if str(payload["architecture"]) not in ARCHITECTURES:
        raise SegmentationWorkerError(
            f"Unsupported segmentation architecture: {payload.get('architecture')}"
        )
    if payload_format == RUNTIME_PROBE_SPEC_FORMAT:
        return payload
    if payload_format == PREPROCESSING_PREVIEW_SPEC_FORMAT:
        max_samples = int(payload["max_samples"])
        preview_seed = int(payload["preview_seed"])
        if not 1 <= max_samples <= MAX_PREPROCESSING_PREVIEW_SAMPLES:
            raise SegmentationWorkerError(
                "Preprocessing preview sample count is out of range"
            )
        if not 0 <= preview_seed <= 2_147_483_647:
            raise SegmentationWorkerError("Preprocessing preview seed is out of range")
        return payload
    if not 64 <= int(payload["image_size"]) <= 1024:
        raise SegmentationWorkerError("image_size must be in 64..1024")
    if payload_format == BASE_PREPARATION_SPEC_FORMAT:
        if int(payload["class_count"]) < 1:
            raise SegmentationWorkerError("At least one mask class is required")
        return payload
    class_ids = payload["class_ids"]
    class_names = payload["class_names"]
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
    ):
        raise SegmentationWorkerError("Class IDs and names are invalid")
    resume_ref = payload["resume_checkpoint_ref"]
    resume_digest = payload["resume_checkpoint_digest"]
    if (resume_ref is None) != (resume_digest is None) or (
        resume_ref is not None
        and (type(resume_ref) is not str or type(resume_digest) is not str)
    ):
        raise SegmentationWorkerError("Resume checkpoint reference is invalid")
    return payload


def _resolve_device(torch, requested: str):
    normalized = str(requested)
    if normalized == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if normalized == "cuda" and not torch.cuda.is_available():
        raise SegmentationWorkerError("CUDA was selected but is unavailable")
    if normalized not in {"cpu", "cuda"}:
        raise SegmentationWorkerError(f"Unsupported device: {normalized}")
    return torch.device(normalized)


def _seed_runtime(torch, seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def _segmentation_weights(detection, architecture: str):
    if architecture == ARCHITECTURE:
        return detection.MaskRCNN_ResNet50_FPN_Weights.DEFAULT
    if architecture == "maskrcnn_resnet50_fpn_v2":
        return detection.MaskRCNN_ResNet50_FPN_V2_Weights.DEFAULT
    raise SegmentationWorkerError(
        f"Unsupported segmentation architecture: {architecture}"
    )


def run_runtime_probe(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from torchvision import models

    architecture = str(spec["architecture"])
    cuda_available = bool(torch.cuda.is_available())
    result = {
        "format": RUNTIME_PROBE_RESULT_FORMAT,
        "task_ref": TASK_REF,
        "architecture": architecture,
        "python_version": sys.version.split()[0],
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
        "backend_ref": "backend:torchvision",
        "backend_version": str(torchvision.__version__),
        "cuda_available": cuda_available,
        "cuda_device_name": (
            str(torch.cuda.get_device_name(0)) if cuda_available else None
        ),
        "pretrained_weights": probe_torchvision_weight(
            torch,
            _segmentation_weights(models.detection, architecture),
            task_ref=TASK_REF,
            architecture=architecture,
        ),
    }
    _emit("completed", kind="runtime_probe", result=result)
    return result


def _build_model(
    torch,
    detection,
    box_predictor_type,
    mask_predictor_type,
    *,
    architecture: str,
    class_count: int,
    pretrained: bool,
    image_size: int,
):
    weights = _segmentation_weights(detection, architecture)
    factory = (
        detection.maskrcnn_resnet50_fpn
        if architecture == ARCHITECTURE
        else detection.maskrcnn_resnet50_fpn_v2
    )
    model = factory(
        weights=None,
        weights_backbone=None,
        min_size=int(image_size),
        max_size=int(image_size),
    )
    upstream_filename = None
    upstream_digest = None
    if pretrained:
        asset = torchvision_weight_asset(TASK_REF, architecture)
        try:
            state, upstream_filename, upstream_digest = load_verified_torchvision_state(
                torch, weights, asset
            )
        except TorchVisionWeightError as error:
            raise SegmentationWorkerError(str(error)) from error
        model.load_state_dict(state)
    box_features = model.roi_heads.box_predictor.cls_score.in_features
    model.roi_heads.box_predictor = box_predictor_type(
        box_features,
        class_count + 1,
    )
    mask_features = model.roi_heads.mask_predictor.conv5_mask.in_channels
    model.roi_heads.mask_predictor = mask_predictor_type(
        mask_features,
        256,
        class_count + 1,
    )
    return model, upstream_filename, upstream_digest


def run_base_preparation(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from torchvision import models
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor
    from torchvision.models.detection.mask_rcnn import MaskRCNNPredictor

    seed = int(spec["seed"])
    _seed_runtime(torch, seed)
    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    class_count = int(spec["class_count"])
    pretrained = bool(spec["pretrained"])
    architecture = str(spec["architecture"])
    image_size = int(spec["image_size"])
    resolved_device = _resolve_device(torch, str(spec["requested_device"])).type
    _emit(
        "phase",
        phase="preparing_base_model",
        message=translate("LearningMessages", "Готовим точное начальное состояние Mask R-CNN…"),
    )
    model, upstream_filename, upstream_digest = _build_model(
        torch,
        models.detection,
        FastRCNNPredictor,
        MaskRCNNPredictor,
        architecture=architecture,
        class_count=class_count,
        pretrained=pretrained,
        image_size=image_size,
    )
    checkpoint_path = output_dir / "base-model.pt"
    temporary = output_dir / "base-model.pt.tmp"
    torch.save(
        {
            "format": BASE_CHECKPOINT_FORMAT,
            "architecture": architecture,
            "class_count": class_count,
            "image_size": image_size,
            "seed": seed,
            "pretrained": pretrained,
            "upstream_weights_digest": upstream_digest,
            "state_dict": model.state_dict(),
        },
        temporary,
    )
    os.replace(temporary, checkpoint_path)
    result = {
        "checkpoint_path": str(checkpoint_path),
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
        "backend_ref": "backend:torchvision",
        "backend_version": str(torchvision.__version__),
        "python_version": sys.version.split()[0],
        "resolved_device": resolved_device,
        "upstream_weights_digest": upstream_digest,
        "upstream_weights_filename": upstream_filename,
    }
    _emit("completed", kind="base_preparation", progress=1.0, **result)
    return result


def _preview_box_payloads(instances, boxes) -> list[dict[str, object]]:
    return [
        {
            "instance_id": str(item["instance_id"]),
            "class_id": str(item["class_id"]),
            "bbox": {
                "x": float(box[0]),
                "y": float(box[1]),
                "w": float(box[2] - box[0]),
                "h": float(box[3] - box[1]),
            },
        }
        for item, box in zip(instances, boxes, strict=True)
    ]


def _segmentation_model_input_preview(
    torch,
    transform_functional,
    model,
    image,
    boxes,
    masks,
):
    tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
    normalized_boxes = tuple(tuple(float(value) for value in box) for box in boxes)
    target = {
        "boxes": (
            torch.tensor(normalized_boxes, dtype=torch.float32)
            if normalized_boxes
            else torch.zeros((0, 4), dtype=torch.float32)
        ),
        "labels": torch.ones((len(normalized_boxes),), dtype=torch.int64),
        "masks": masks.to(torch.uint8),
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
    transformed_masks = targets[0]["masks"].detach().cpu()
    resized_height, resized_width = image_list.image_sizes[0]
    return (
        display,
        transformed_boxes,
        transformed_masks,
        (int(resized_width), int(resized_height)),
        (int(model_tensor.shape[2]), int(model_tensor.shape[1])),
    )


def _preview_mask_payloads(torch, instances, masks) -> list[dict[str, object]]:
    payloads = []
    for item, mask in zip(instances, masks, strict=True):
        transported = _cropped_mask_transport_payload(torch, mask, threshold=0.5)
        if transported is None:
            raise SegmentationWorkerError("Preview transform erased an instance mask")
        payloads.append(
            {
                "instance_id": str(item["instance_id"]),
                "class_id": str(item["class_id"]),
                "mask": transported,
            }
        )
    return payloads


def run_preprocessing_preview(spec: dict[str, object]) -> dict[str, object]:
    context = load_preprocessing_preview_context(
        spec,
        expected_task_ref=TASK_REF,
    )

    import torch
    import torchvision
    from PIL import Image
    from torchvision import models, transforms
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor
    from torchvision.models.detection.mask_rcnn import MaskRCNNPredictor
    from torchvision.transforms import functional as transform_functional

    experiment = context.experiment
    image_size = int(experiment["recipe"]["image_size_px"])
    augmentation = bool(context.augmentation_recipe.get("enabled"))
    preview_seed = int(spec["preview_seed"])
    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    model, _upstream_filename, _upstream_digest = _build_model(
        torch,
        models.detection,
        FastRCNNPredictor,
        MaskRCNNPredictor,
        architecture=str(spec["architecture"]),
        class_count=1,
        pretrained=False,
        image_size=image_size,
    )
    color_jitter = build_detection_color_jitter(transforms)
    items: list[dict[str, object]] = []
    for index, row in enumerate(context.rows):
        path = context.artifacts.resolve_ref(str(row["artifact_ref"]))
        with Image.open(path) as opened:
            image = opened.convert("RGB")
        if image.size != (int(row["width"]), int(row["height"])):
            raise SegmentationWorkerError(
                f"Decoded image dimensions changed: {row['sample_id']}"
            )
        instances = tuple(row.get("instances", ()))
        boxes = tuple(
            (
                float(item["bbox"]["x"]),
                float(item["bbox"]["y"]),
                float(item["bbox"]["x"] + item["bbox"]["w"]),
                float(item["bbox"]["y"] + item["bbox"]["h"]),
            )
            for item in instances
        )
        source_mask_tensor = (
            torch.stack(
                tuple(
                    _load_mask_tensor(
                        torch,
                        context.artifacts,
                        item,
                        int(row["width"]),
                        int(row["height"]),
                    )
                    for item in instances
                )
            )
            if instances
            else torch.zeros(
                (0, int(row["height"]), int(row["width"])),
                dtype=torch.uint8,
            )
        )
        (
            source_image,
            source_boxes,
            source_masks,
            source_resized,
            source_display,
        ) = _segmentation_model_input_preview(
            torch,
            transform_functional,
            model,
            image,
            boxes,
            source_mask_tensor,
        )
        _seed_runtime(torch, preview_seed + index)
        augmented = apply_detection_training_augmentation(
            image,
            boxes,
            enabled=augmentation,
            color_jitter=color_jitter,
            transform_functional=transform_functional,
        )
        augmented_masks = (
            torch.flip(source_mask_tensor, dims=(-1,))
            if augmented.horizontally_flipped
            else source_mask_tensor
        )
        (
            transformed_image,
            transformed_boxes,
            transformed_masks,
            transformed_resized,
            transformed_display,
        ) = _segmentation_model_input_preview(
            torch,
            transform_functional,
            model,
            augmented.image,
            augmented.boxes,
            augmented_masks,
        )
        if source_display != transformed_display:
            raise SegmentationWorkerError(
                "Mask R-CNN preview variants produced incompatible Canvas geometry"
            )
        source_path, source_digest = save_preview_png(
            source_image,
            output_dir,
            f"preprocessing-source-{index:02d}.png",
        )
        transformed_path, transformed_digest = save_preview_png(
            transformed_image,
            output_dir,
            f"preprocessing-transformed-{index:02d}.png",
        )
        items.append(
            {
                "sample_id": str(row["sample_id"]),
                "source_image_path": source_path,
                "source_image_digest": source_digest,
                "transformed_image_path": transformed_path,
                "transformed_image_digest": transformed_digest,
                "display_size": list(source_display),
                "source_resized_size": list(source_resized),
                "transformed_resized_size": list(transformed_resized),
                "source_boxes": _preview_box_payloads(instances, source_boxes),
                "source_masks": _preview_mask_payloads(
                    torch,
                    instances,
                    source_masks,
                ),
                "transformed_boxes": _preview_box_payloads(
                    instances,
                    transformed_boxes,
                ),
                "transformed_masks": _preview_mask_payloads(
                    torch,
                    instances,
                    transformed_masks,
                ),
                "horizontally_flipped": augmented.horizontally_flipped,
            }
        )
    result = {
        "format": PREPROCESSING_PREVIEW_RESULT_FORMAT,
        "purpose": "reproducible_training_input_example",
        "task_ref": TASK_REF,
        "experiment_spec_ref": str(spec["experiment_spec_ref"]),
        "experiment_spec_digest": str(spec["experiment_spec_digest"]),
        "dataset_version_ref": str(experiment["dataset_version_ref"]),
        "dataset_version_digest": str(experiment["dataset_version_digest"]),
        "preview_seed": preview_seed,
        "backend_version": str(torchvision.__version__),
        "augmentation_enabled": augmentation,
        "operations": list(context.augmentation_recipe.get("operations", ())),
        "normalization": {
            "mean": list(model.transform.image_mean),
            "std": list(model.transform.image_std),
            "display": "exact_tensor_after_inverse_normalization",
        },
        "items": items,
    }
    _emit("completed", kind="preprocessing_preview", result=result)
    return result


def _read_training_view(
    artifacts: ArtifactStore,
    artifact_ref: str,
    expected_digest: str,
) -> tuple[dict[str, object], ...]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise SegmentationWorkerError("Training view digest does not match the spec")
    rows: list[dict[str, object]] = []
    with artifacts.resolve_ref(artifact_ref).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise SegmentationWorkerError(
                    f"Training view row {line_number} is not an object"
                )
            rows.append(row)
    if not rows:
        raise SegmentationWorkerError("Training view is empty")
    return tuple(rows)


def _load_mask_tensor(torch, artifacts: ArtifactStore, item, width: int, height: int):
    if str(item.get("mask_format")) != INSTANCE_MASK_FORMAT:
        raise SegmentationWorkerError("Training view uses an unsupported mask format")
    mask_ref = str(item["mask_ref"])
    mask_digest = str(item["mask_digest"])
    if artifacts.current_digest(mask_ref) != mask_digest:
        raise SegmentationWorkerError("Instance-mask digest changed")
    mask = BinaryInstanceMask.from_bytes(artifacts.resolve_ref(mask_ref).read_bytes())
    if mask.width != width or mask.height != height:
        raise SegmentationWorkerError("Instance-mask dimensions changed")
    packed = torch.tensor(list(mask.packed_bits), dtype=torch.uint8)
    shifts = torch.arange(8, dtype=torch.uint8)
    pixels = ((packed[:, None] >> shifts) & 1).reshape(-1)[: width * height]
    return pixels.reshape(height, width)


def _pack_mask_tensor(torch, mask, *, threshold: float) -> bytes:
    flat = (mask.detach().cpu().reshape(-1) >= threshold).to(torch.uint8)
    remainder = int(flat.numel()) % 8
    if remainder:
        flat = torch.cat(
            (flat, torch.zeros(8 - remainder, dtype=torch.uint8)),
            dim=0,
        )
    weights = torch.tensor(
        (1, 2, 4, 8, 16, 32, 64, 128),
        dtype=torch.int16,
    )
    packed = (flat.reshape(-1, 8).to(torch.int16) * weights).sum(dim=1)
    return bytes(int(value) for value in packed.tolist())


def _cropped_mask_transport_payload(
    torch,
    mask,
    *,
    threshold: float,
) -> dict[str, object] | None:
    binary = (
        mask.detach().cpu().reshape(int(mask.shape[-2]), int(mask.shape[-1]))
        >= threshold
    )
    foreground = binary.nonzero(as_tuple=False)
    if foreground.numel() == 0:
        return None
    y0 = int(foreground[:, 0].min().item())
    y1 = int(foreground[:, 0].max().item()) + 1
    x0 = int(foreground[:, 1].min().item())
    x1 = int(foreground[:, 1].max().item()) + 1
    crop = binary[y0:y1, x0:x1]
    canonical = BinaryInstanceMask(
        width=x1 - x0,
        height=y1 - y0,
        packed_bits=_pack_mask_tensor(torch, crop, threshold=0.5),
    )
    return encode_instance_mask_transport(canonical, origin_x=x0, origin_y=y0)


def run_training(spec: Mapping[str, object]) -> dict[str, object]:
    artifacts = ArtifactStore(Path(str(spec["artifact_root"])).resolve(strict=True))
    experiment_ref = str(spec["experiment_spec_ref"])
    experiment_digest = str(spec["experiment_spec_digest"])
    try:
        experiment = load_verified_training_experiment(
            artifacts, experiment_ref, experiment_digest,
            expected_task_ref=TASK_REF,
        )
    except TrainingInputError as error:
        raise SegmentationWorkerError(str(error)) from error
    if experiment["task_ref"] != TASK_REF:
        raise SegmentationWorkerError("ExperimentSpec task is not segmentation")

    import torch
    import torchvision
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset
    from torchvision import models, transforms
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor
    from torchvision.models.detection.mask_rcnn import MaskRCNNPredictor
    from torchvision.transforms import functional as transform_functional

    seed = int(spec["seed"])
    _seed_runtime(torch, seed)
    training_data_view = experiment["training_data_view"]
    recipe = experiment["recipe"]
    base_model = experiment["base_model"]
    expected_bindings = (
        ("run_id", spec["run_id"], experiment["run_id"]),
        (
            "dataset_version_ref",
            spec["dataset_version_ref"],
            experiment["dataset_version_ref"],
        ),
        (
            "dataset_version_digest",
            spec["dataset_version_digest"],
            experiment["dataset_version_digest"],
        ),
        (
            "training_view_ref",
            spec["training_view_ref"],
            training_data_view["materialization_ref"],
        ),
        (
            "training_view_digest",
            spec["training_view_digest"],
            training_data_view["materialization_digest"],
        ),
        ("base_model_ref", spec["base_model_ref"], base_model["artifact_ref"]),
        (
            "base_model_digest",
            spec["base_model_digest"],
            base_model["content_sha256"],
        ),
        ("epochs", int(spec["epochs"]), int(recipe["epochs"])),
        (
            "batch_size",
            int(spec["batch_size"]),
            int(recipe["batch_policy"]["batch_size"]),
        ),
        (
            "learning_rate",
            float(spec["learning_rate"]),
            float(recipe["initial_learning_rate"]),
        ),
        ("image_size", int(spec["image_size"]), int(recipe["image_size_px"])),
        ("seed", seed, int(experiment["seed"])),
        (
            "device",
            str(spec["device"]),
            str(experiment["resource_limits"]["device_policy"]),
        ),
        (
            "max_output_bytes",
            int(spec["max_output_bytes"]),
            int(experiment["resource_limits"]["max_disk_bytes"]),
        ),
    )
    for field_name, supplied, frozen_value in expected_bindings:
        if supplied != frozen_value:
            raise SegmentationWorkerError(
                f"Worker field {field_name} differs from ExperimentSpec"
            )
    augmentation_ref = str(recipe["augmentation_recipe_ref"])
    augmentation_digest = str(recipe["augmentation_recipe_digest"])
    if artifacts.current_digest(augmentation_ref) != augmentation_digest:
        raise SegmentationWorkerError("Augmentation recipe digest changed")
    augmentation_payload = json.loads(
        artifacts.resolve_ref(augmentation_ref).read_text("utf-8")
    )
    if not isinstance(augmentation_payload, dict) or bool(
        augmentation_payload.get("enabled")
    ) != bool(spec["augmentation"]):
        raise SegmentationWorkerError("Worker augmentation differs from ExperimentSpec")
    rows = _read_training_view(
        artifacts,
        str(spec["training_view_ref"]),
        str(spec["training_view_digest"]),
    )
    train_rows = tuple(row for row in rows if row.get("split") == "train")
    validation_rows = tuple(row for row in rows if row.get("split") == "validation")
    if not train_rows or not validation_rows:
        raise SegmentationWorkerError("Both train and validation rows are required")
    augmentation = bool(spec["augmentation"])
    color_jitter = build_detection_color_jitter(transforms)

    class ManifestSegmentationDataset(Dataset):
        def __init__(self, entries, *, training: bool) -> None:
            self.entries = entries
            self.training = training

        def __len__(self) -> int:
            return len(self.entries)

        def __getitem__(self, index: int):
            row = self.entries[index]
            width = int(row["width"])
            height = int(row["height"])
            path = artifacts.resolve_ref(str(row["artifact_ref"]))
            with Image.open(path) as opened:
                image = opened.convert("RGB")
            if image.size != (width, height):
                raise SegmentationWorkerError(
                    f"Decoded image dimensions changed: {row['sample_id']}"
                )
            boxes = []
            labels = []
            masks = []
            for item in row.get("instances", ()):
                bbox = item["bbox"]
                x = float(bbox["x"])
                y = float(bbox["y"])
                box_width = float(bbox["w"])
                box_height = float(bbox["h"])
                boxes.append([x, y, x + box_width, y + box_height])
                labels.append(int(item["class_index"]) + 1)
                masks.append(_load_mask_tensor(torch, artifacts, item, width, height))
            mask_tensor = (
                torch.stack(masks).to(torch.uint8)
                if masks
                else torch.zeros((0, height, width), dtype=torch.uint8)
            )
            if self.training and augmentation:
                transformed = apply_detection_training_augmentation(
                    image,
                    boxes,
                    enabled=True,
                    color_jitter=color_jitter,
                    transform_functional=transform_functional,
                )
                image = transformed.image
                boxes = [list(box) for box in transformed.boxes]
                if transformed.horizontally_flipped:
                    mask_tensor = torch.flip(mask_tensor, dims=(-1,))
            tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
            target = {
                "boxes": (
                    torch.tensor(boxes, dtype=torch.float32)
                    if boxes
                    else torch.zeros((0, 4), dtype=torch.float32)
                ),
                "labels": torch.tensor(labels, dtype=torch.int64),
                "masks": mask_tensor,
            }
            return tensor, target, str(row["sample_id"])

    def collate(batch):
        images, targets, sample_ids = zip(*batch)
        return list(images), list(targets), list(sample_ids)

    generator = torch.Generator()
    generator.manual_seed(seed)
    train_loader = DataLoader(
        ManifestSegmentationDataset(train_rows, training=True),
        batch_size=min(int(spec["batch_size"]), len(train_rows)),
        shuffle=True,
        num_workers=0,
        collate_fn=collate,
        generator=generator,
    )
    validation_loader = DataLoader(
        ManifestSegmentationDataset(validation_rows, training=False),
        batch_size=min(int(spec["batch_size"]), len(validation_rows)),
        shuffle=False,
        num_workers=0,
        collate_fn=collate,
    )
    device = _resolve_device(torch, str(spec["device"]))
    class_names = tuple(str(value) for value in spec["class_names"])
    model, _upstream_filename, _upstream_digest = _build_model(
        torch,
        models.detection,
        FastRCNNPredictor,
        MaskRCNNPredictor,
        architecture=str(spec["architecture"]),
        class_count=len(class_names),
        pretrained=False,
        image_size=int(spec["image_size"]),
    )
    base_ref = str(spec["base_model_ref"])
    base_digest = str(spec["base_model_digest"])
    if artifacts.current_digest(base_ref) != base_digest:
        raise SegmentationWorkerError("Base model digest changed")
    base_payload = torch.load(
        artifacts.resolve_ref(base_ref),
        map_location="cpu",
        weights_only=True,
    )
    if (
        not isinstance(base_payload, dict)
        or base_payload.get("format") != BASE_CHECKPOINT_FORMAT
        or base_payload.get("architecture") != str(spec["architecture"])
        or int(base_payload.get("class_count") or 0) != len(class_names)
        or int(base_payload.get("image_size") or 0) != int(spec["image_size"])
        or int(base_payload.get("seed", -1)) != seed
    ):
        raise SegmentationWorkerError(
            "Base Mask R-CNN checkpoint does not match the run"
        )
    model.load_state_dict(base_payload["state_dict"])
    model = model.to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=float(spec["learning_rate"]),
    )
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")
    from training_experiments.ignite_training import (
        Engine,
        EpochCheckpointManager,
        Events,
        IgniteTrainingError,
        TrainingCheckpointIdentity,
    )

    epochs = int(spec["epochs"])
    train_totals = {"loss_sum": 0.0, "batch_count": 0}

    def train_step(_engine, batch):
        images, targets, _sample_ids = batch
        images = [image.to(device) for image in images]
        targets = [
            {key: value.to(device) for key, value in target.items()}
            for target in targets
        ]
        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device_type="cuda", enabled=device.type == "cuda"):
            losses = model(images, targets)
            loss = sum(losses.values())
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()
        train_totals["loss_sum"] += float(loss.detach().item())
        train_totals["batch_count"] += 1
        return float(loss.detach().item())

    trainer = Engine(train_step)

    @trainer.on(Events.EPOCH_STARTED)
    def start_training_epoch(_engine) -> None:
        model.train()
        train_totals["loss_sum"] = 0.0
        train_totals["batch_count"] = 0

    checkpoint_manager = EpochCheckpointManager(
        trainer=trainer,
        model=model,
        optimizer=optimizer,
        scaler=scaler,
        torch_module=torch,
        data_generator=generator,
        device_type=device.type,
        output_dir=str(spec["output_dir"]),
        attempt_id=str(spec["attempt_id"]),
        identity=TrainingCheckpointIdentity(
            task_ref=TASK_REF,
            run_id=str(spec["run_id"]),
            experiment_spec_ref=experiment_ref,
            experiment_spec_digest=experiment_digest,
            architecture=str(spec["architecture"]),
            class_ids=tuple(str(value) for value in spec["class_ids"]),
            image_size=int(spec["image_size"]),
            seed=seed,
            total_epochs=epochs,
        ),
        max_output_bytes=int(spec["max_output_bytes"]),
    )

    @trainer.on(Events.EPOCH_COMPLETED)
    def evaluate_epoch(engine) -> None:
        model.eval()
        predictions = {}
        truths = {}
        with torch.inference_mode():
            for images, targets, sample_ids in validation_loader:
                outputs = model([image.to(device) for image in images])
                for sample_id, target, output in zip(
                    sample_ids,
                    targets,
                    outputs,
                    strict=True,
                ):
                    predictions[sample_id] = {
                        "masks": [
                            _pack_mask_tensor(torch, mask[0], threshold=0.5)
                            for mask in output["masks"]
                        ],
                        "labels": output["labels"].detach().cpu().tolist(),
                        "scores": output["scores"].detach().cpu().tolist(),
                    }
                    truths[sample_id] = {
                        "masks": [
                            _pack_mask_tensor(torch, mask, threshold=0.5)
                            for mask in target["masks"]
                        ],
                        "labels": target["labels"].tolist(),
                    }
        evaluated = evaluate_instance_segmentation(
            predictions,
            truths,
            class_names,
        )
        metrics = {
            "task_ref": TASK_REF,
            "epoch": int(engine.state.epoch),
            "training_sample_count": len(train_rows),
            "validation_sample_count": len(validation_rows),
            "train_loss": train_totals["loss_sum"]
            / max(1, train_totals["batch_count"]),
            **evaluated,
            "class_names": list(class_names),
            "device": device.type,
            "python_version": sys.version.split()[0],
            "torch_version": str(torch.__version__),
            "torchvision_version": str(torchvision.__version__),
            "backend_ref": "backend:torchvision",
            "backend_version": str(torchvision.__version__),
        }
        engine.state.metrics = metrics
        checkpoint_manager.consider_best(
            score=float(metrics["mask_map50"]),
            model=model,
            metrics=metrics,
        )

    def checkpoint_saved(epoch: int) -> None:
        metrics = trainer.state.metrics
        _emit(
            "epoch",
            epoch=epoch,
            epochs=epochs,
            progress=epoch / epochs,
            train_loss=metrics["train_loss"],
            mask_map50=metrics["mask_map50"],
            mask_map50_95=metrics["mask_map50_95"],
            mask_precision=metrics["mask_precision"],
            mask_recall=metrics["mask_recall"],
        )

    checkpoint_manager.attach(on_checkpoint_saved=checkpoint_saved)
    resume_ref = spec.get("resume_checkpoint_ref")
    resume_digest = spec.get("resume_checkpoint_digest")
    try:
        if resume_ref is not None:
            if artifacts.current_digest(str(resume_ref)) != str(resume_digest):
                raise SegmentationWorkerError("Resume checkpoint digest changed")
            checkpoint_manager.restore(artifacts.resolve_ref(str(resume_ref)))
        _emit(
            "phase",
            phase="training",
            message=(
                translate(
                    "LearningMessages",
                    "Продолжаем обучение Mask R-CNN с эпохи {start_epoch} на {type}",
                ).format(start_epoch=checkpoint_manager.start_epoch, type=device.type.upper())
                if checkpoint_manager.completed_epoch
                else translate(
                    "LearningMessages",
                    "Обучение Mask R-CNN на {type}",
                ).format(type=device.type.upper())
            ),
            device=device.type,
        )
        if checkpoint_manager.completed_epoch < epochs:
            trainer.run(train_loader, max_epochs=epochs)
        best_state = checkpoint_manager.best_state_dict
        best_metrics = checkpoint_manager.best_metrics
    except IgniteTrainingError as error:
        raise SegmentationWorkerError(str(error)) from error

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    checkpoint_path = output_dir / "best-model.pt"
    temporary_checkpoint = output_dir / "best-model.pt.tmp"
    torch.save(
        {
            "format": "screph.torchvision-instance-segmenter.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": str(torchvision.__version__),
            "architecture": str(spec["architecture"]),
            "class_ids": list(spec["class_ids"]),
            "class_names": list(class_names),
            "image_size": int(spec["image_size"]),
            "experiment_spec_ref": experiment_ref,
            "experiment_spec_digest": experiment_digest,
            "base_model_ref": base_ref,
            "base_model_digest": base_digest,
            "selected_epoch": int(best_metrics["epoch"]),
            "selection_metric": "mask_map50",
            "state_dict": best_state,
        },
        temporary_checkpoint,
    )
    os.replace(temporary_checkpoint, checkpoint_path)
    metrics_path = output_dir / "metrics.json"
    temporary_metrics = output_dir / "metrics.json.tmp"
    temporary_metrics.write_text(
        json.dumps(
            best_metrics,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    os.replace(temporary_metrics, metrics_path)
    verification_path = write_training_output_verification(
        torch_module=torch,
        spec=spec,
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=TASK_REF,
        backend_ref="backend:torchvision",
        backend_version=str(torchvision.__version__),
        expected_state_dict=best_state,
        training_sample_count=len(train_rows),
        validation_sample_count=len(validation_rows),
    )
    if (
        checkpoint_path.stat().st_size
        + metrics_path.stat().st_size
        + verification_path.stat().st_size
        > int(spec["max_output_bytes"])
    ):
        raise SegmentationWorkerError(
            "Training outputs exceed the ExperimentSpec disk limit"
        )
    _emit(
        "completed",
        progress=1.0,
        checkpoint_path=str(checkpoint_path),
        metrics_path=str(metrics_path),
        verification_path=str(verification_path),
        metrics=best_metrics,
    )
    return best_metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--activation-token")
    args = parser.parse_args(argv)
    try:
        if args.activation_token:
            _await_supervisor_activation(args.activation_token)
        spec = _read_spec(args.spec.resolve(strict=True))
        if spec["format"] == BASE_PREPARATION_SPEC_FORMAT:
            run_base_preparation(spec)
        elif spec["format"] == PREPROCESSING_PREVIEW_SPEC_FORMAT:
            run_preprocessing_preview(spec)
        elif spec["format"] == RUNTIME_PROBE_SPEC_FORMAT:
            run_runtime_probe(spec)
        else:
            if not args.activation_token:
                raise SegmentationWorkerError(
                    "Training worker requires supervisor activation"
                )
            run_training(spec)
    except Exception as error:
        _emit(
            "error",
            error_type=type(error).__name__,
            message=str(error) or type(error).__name__,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ARCHITECTURE",
    "ARCHITECTURES",
    "BASE_CHECKPOINT_FORMAT",
    "BASE_PREPARATION_SPEC_FORMAT",
    "PREPROCESSING_PREVIEW_SPEC_FORMAT",
    "RUNTIME_PROBE_RESULT_FORMAT",
    "RUNTIME_PROBE_SPEC_FORMAT",
    "SegmentationWorkerError",
    "WORKER_SPEC_FORMAT",
    "main",
    "run_base_preparation",
    "run_preprocessing_preview",
    "run_runtime_probe",
    "run_training",
]
