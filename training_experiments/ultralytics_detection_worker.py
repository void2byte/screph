"""Isolated offline Ultralytics worker for qualified object detectors."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile

from project_core import ArtifactStore
from training_experiments.training_inputs import TrainingInputError, load_verified_training_experiment
from training_experiments.detection_metrics import evaluate_detection
from training_experiments.model_catalog import (
    DETECTION_TASK_REF,
    ULTRALYTICS_BACKEND_REF,
    validate_training_model_image_size,
)
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from training_experiments.torchvision_weights import RUNTIME_PROBE_RESULT_FORMAT
from training_experiments.training_model_assets import (
    TrainingModelAssetError,
    load_verified_ultralytics_checkpoint_path,
    probe_training_model_asset,
    training_model_asset,
    training_model_checkpoint_path,
)
from training_experiments.ultralytics_training import (
    UltralyticsTrainingError,
    import_ultralytics,
    load_provider_model,
    plain_model_yaml,
    resolve_device,
    seed_runtime,
)
from training_experiments.vision_preprocessing import (
    MAX_PREPROCESSING_PREVIEW_SAMPLES,
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
    load_preprocessing_preview_context,
    save_preview_png,
)
from training_experiments.worker_protocol import write_worker_event
from training_experiments.ultralytics_detection_materialization import (
    materialize_ultralytics_detection_dataset,
)
from screph_process.messages import translate

WORKER_SPEC_FORMAT = "screph.ultralytics-detection-training-worker.v1"
BASE_PREPARATION_SPEC_FORMAT = "screph.ultralytics-detection-base-preparation.v1"
PREPROCESSING_PREVIEW_SPEC_FORMAT = (
    "screph.ultralytics-detection-preprocessing-preview.v1"
)
RUNTIME_PROBE_SPEC_FORMAT = "screph.ultralytics-detection-runtime-probe.v1"
BASE_CHECKPOINT_FORMAT = "ultralytics.verified-release-checkpoint.v1"
CANDIDATE_CHECKPOINT_FORMAT = "screph.ultralytics-detector.v1"
TASK_REF = DETECTION_TASK_REF
ARCHITECTURES = frozenset({"yolo11n", "yolo11s", "yolo11m", "rtdetr-l"})
# GUI imports these contracts under pythonw, where stdout can be None.
# Retain the original output for callbacks that redirect library logs to stderr;
# require its binary transport only when this worker actually emits an event.
_PROTOCOL_OUTPUT = sys.stdout


class UltralyticsDetectionWorkerError(RuntimeError):
    pass


def _emit(event: str, **payload: object) -> None:
    if _PROTOCOL_OUTPUT is None:
        raise UltralyticsDetectionWorkerError("Worker protocol requires a stdout pipe")
    write_worker_event({"event": event, **payload}, stream=_PROTOCOL_OUTPUT.buffer)


def _await_supervisor_activation(token: str) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise UltralyticsDetectionWorkerError(
            "Training worker was not activated by its exact supervisor"
        )


def _read_spec(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise UltralyticsDetectionWorkerError("Unsupported Ultralytics worker spec")
    common_architecture = {"format", "architecture"}
    required_by_format = {
        RUNTIME_PROBE_SPEC_FORMAT: common_architecture,
        BASE_PREPARATION_SPEC_FORMAT: {
            "format",
            "output_dir",
            "architecture",
            "pretrained",
            "class_count",
            "image_size",
            "seed",
            "requested_device",
        },
        PREPROCESSING_PREVIEW_SPEC_FORMAT: {
            "format",
            "artifact_root",
            "experiment_spec_ref",
            "experiment_spec_digest",
            "architecture",
            "output_dir",
            "preview_seed",
            "max_samples",
        },
        WORKER_SPEC_FORMAT: {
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
        },
    }
    payload_format = payload.get("format")
    required = required_by_format.get(payload_format)
    if required is None:
        raise UltralyticsDetectionWorkerError(
            "Unsupported Ultralytics worker spec format"
        )
    if set(payload) != required:
        raise UltralyticsDetectionWorkerError(
            "Ultralytics worker spec fields differ: "
            f"missing={sorted(required - set(payload))}, "
            f"extra={sorted(set(payload) - required)}"
        )
    architecture = str(payload.get("architecture") or "")
    if architecture not in ARCHITECTURES:
        raise UltralyticsDetectionWorkerError(
            f"Unsupported Ultralytics detection architecture: {architecture}"
        )
    if payload_format == RUNTIME_PROBE_SPEC_FORMAT:
        return payload
    if payload_format == PREPROCESSING_PREVIEW_SPEC_FORMAT:
        if not 1 <= int(payload["max_samples"]) <= MAX_PREPROCESSING_PREVIEW_SAMPLES:
            raise UltralyticsDetectionWorkerError(
                "Preview sample count is out of range"
            )
        return payload
    try:
        validate_training_model_image_size(
            TASK_REF,
            architecture,
            int(payload["image_size"]),
        )
    except ValueError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    if payload_format == BASE_PREPARATION_SPEC_FORMAT:
        if payload["pretrained"] is not True:
            raise UltralyticsDetectionWorkerError(
                "Qualified Ultralytics training starts from verified pretrained weights"
            )
        if int(payload["class_count"]) < 1:
            raise UltralyticsDetectionWorkerError("At least one class is required")
        return payload
    class_ids = payload["class_ids"]
    class_names = payload["class_names"]
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
    ):
        raise UltralyticsDetectionWorkerError("Ultralytics class mapping is invalid")
    if payload["resume_checkpoint_ref"] is not None:
        raise UltralyticsDetectionWorkerError(
            "Ultralytics resume is not qualified in the initial local training flow"
        )
    return payload


def run_runtime_probe(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision

    architecture = str(spec["architecture"])
    configured_root = str(os.environ.get("YOLO_CONFIG_DIR") or "").strip()
    probe_dir = (
        Path(configured_root).expanduser().resolve(strict=False)
        if configured_root
        else Path(tempfile.gettempdir()).resolve(strict=True)
        / "screph-ultralytics-probe"
    )
    ultralytics, _YOLO, _RTDETR = import_ultralytics(probe_dir)
    asset = training_model_asset(TASK_REF, architecture)
    weights = probe_training_model_asset(
        asset,
        training_model_checkpoint_path(asset, torch.hub.get_dir()),
    )
    cuda_available = bool(torch.cuda.is_available())
    result = {
        "format": RUNTIME_PROBE_RESULT_FORMAT,
        "task_ref": TASK_REF,
        "architecture": architecture,
        "backend_ref": ULTRALYTICS_BACKEND_REF,
        "backend_version": str(ultralytics.__version__),
        "python_version": sys.version.split()[0],
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
        "cuda_available": cuda_available,
        "cuda_device_name": (
            str(torch.cuda.get_device_name(0)) if cuda_available else None
        ),
        "pretrained_weights": weights,
    }
    _emit("completed", kind="runtime_probe", result=result)
    return result


def run_base_preparation(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    ultralytics, YOLO, RTDETR = import_ultralytics(output_dir)
    seed = int(spec["seed"])
    seed_runtime(torch, seed)
    architecture = str(spec["architecture"])
    try:
        device = resolve_device(torch, str(spec["requested_device"]))
    except UltralyticsTrainingError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    _emit(
        "phase",
        phase="preparing_base_model",
        message=translate("LearningMessages", "Проверяем и фиксируем официальные веса Ultralytics…"),
    )
    try:
        source, upstream_filename, upstream_digest = (
            load_verified_ultralytics_checkpoint_path(
                ultralytics_module=ultralytics,
                task_ref=TASK_REF,
                architecture=architecture,
                torch_hub_dir=torch.hub.get_dir(),
            )
        )
    except TrainingModelAssetError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    try:
        load_provider_model(
            YOLO,
            RTDETR,
            source,
            architecture=architecture,
            task="detect",
        )
    except UltralyticsTrainingError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    checkpoint_path = output_dir / "base-model.pt"
    shutil.copyfile(source, checkpoint_path)
    result = {
        "checkpoint_path": str(checkpoint_path),
        "base_checkpoint_format": BASE_CHECKPOINT_FORMAT,
        "backend_ref": ULTRALYTICS_BACKEND_REF,
        "backend_version": str(ultralytics.__version__),
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
        "python_version": sys.version.split()[0],
        "resolved_device": "cuda" if device != "cpu" else "cpu",
        "upstream_weights_digest": upstream_digest,
        "upstream_weights_filename": upstream_filename,
    }
    _emit("completed", kind="base_preparation", progress=1.0, **result)
    return result


def _letterbox_preview(image, *, image_size: int):
    import numpy
    from PIL import Image

    source = numpy.asarray(image.convert("RGB"))
    height, width = source.shape[:2]
    gain = min(image_size / height, image_size / width)
    resized_width = round(width * gain)
    resized_height = round(height * gain)
    resized = Image.fromarray(source).resize(
        (resized_width, resized_height),
        Image.Resampling.BILINEAR,
    )
    left = round((image_size - resized_width) / 2 - 0.1)
    top = round((image_size - resized_height) / 2 - 0.1)
    canvas = Image.new("RGB", (image_size, image_size), (114, 114, 114))
    canvas.paste(resized, (left, top))
    return canvas, gain, left, top


def _model_input_preview(image, *, architecture: str, image_size: int):
    from PIL import Image

    if architecture == "rtdetr-l":
        width, height = image.size
        return (
            image.resize((image_size, image_size), Image.Resampling.BILINEAR),
            image_size / width,
            image_size / height,
            0,
            0,
        )
    canvas, gain, left, top = _letterbox_preview(image, image_size=image_size)
    return canvas, gain, gain, left, top


def _preview_boxes(
    row,
    *,
    gain_x: float,
    gain_y: float,
    left: int,
    top: int,
    mirrored: bool,
):
    width = float(row["width"])
    payloads = []
    for item in row.get("objects", ()):
        bbox = item["bbox"]
        x = float(bbox["x"])
        if mirrored:
            x = width - x - float(bbox["w"])
        payloads.append(
            {
                "object_id": str(item["object_id"]),
                "class_id": str(item["class_id"]),
                "bbox": {
                    "x": x * gain_x + left,
                    "y": float(bbox["y"]) * gain_y + top,
                    "w": float(bbox["w"]) * gain_x,
                    "h": float(bbox["h"]) * gain_y,
                },
            }
        )
    return payloads


def run_preprocessing_preview(spec: Mapping[str, object]) -> dict[str, object]:
    context = load_preprocessing_preview_context(spec, expected_task_ref=TASK_REF)

    from PIL import Image, ImageEnhance, ImageOps

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    ultralytics, _YOLO, _RTDETR = import_ultralytics(output_dir)
    experiment = context.experiment
    if experiment["backend"]["backend_ref"] != ULTRALYTICS_BACKEND_REF:
        raise UltralyticsDetectionWorkerError("Experiment backend is not Ultralytics")
    image_size = int(experiment["recipe"]["image_size_px"])
    architecture = str(spec["architecture"])
    augmentation = bool(context.augmentation_recipe.get("enabled"))
    seed = int(spec["preview_seed"])
    items = []
    for index, row in enumerate(context.rows):
        source_path = context.artifacts.resolve_ref(str(row["artifact_ref"]))
        with Image.open(source_path) as opened:
            image = opened.convert("RGB")
        if image.size != (int(row["width"]), int(row["height"])):
            raise UltralyticsDetectionWorkerError(
                "Frozen preview image dimensions changed"
            )
        source_image, gain_x, gain_y, left, top = _model_input_preview(
            image, architecture=architecture, image_size=image_size
        )
        rng = random.Random(seed + index)
        mirrored = bool(augmentation and rng.random() < 0.5)
        transformed = ImageOps.mirror(image) if mirrored else image.copy()
        if augmentation:
            transformed = ImageEnhance.Brightness(transformed).enhance(
                0.92 + rng.random() * 0.16
            )
            transformed = ImageEnhance.Contrast(transformed).enhance(
                0.92 + rng.random() * 0.16
            )
        (
            transformed_image,
            transformed_gain_x,
            transformed_gain_y,
            transformed_left,
            transformed_top,
        ) = _model_input_preview(
            transformed,
            architecture=architecture,
            image_size=image_size,
        )
        saved_source, source_digest = save_preview_png(
            source_image, output_dir, f"preprocessing-source-{index:02d}.png"
        )
        saved_transformed, transformed_digest = save_preview_png(
            transformed_image,
            output_dir,
            f"preprocessing-transformed-{index:02d}.png",
        )
        items.append(
            {
                "sample_id": str(row["sample_id"]),
                "source_image_path": saved_source,
                "source_image_digest": source_digest,
                "transformed_image_path": saved_transformed,
                "transformed_image_digest": transformed_digest,
                "display_size": [image_size, image_size],
                "source_resized_size": [image_size, image_size],
                "transformed_resized_size": [image_size, image_size],
                "source_boxes": _preview_boxes(
                    row,
                    gain_x=gain_x,
                    gain_y=gain_y,
                    left=left,
                    top=top,
                    mirrored=False,
                ),
                "transformed_boxes": _preview_boxes(
                    row,
                    gain_x=transformed_gain_x,
                    gain_y=transformed_gain_y,
                    left=transformed_left,
                    top=transformed_top,
                    mirrored=mirrored,
                ),
                "horizontally_flipped": mirrored,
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
        "preview_seed": seed,
        "backend_version": str(ultralytics.__version__),
        "augmentation_enabled": augmentation,
        "operations": list(context.augmentation_recipe.get("operations", ())),
        "normalization": {
            "scale": "uint8_rgb_to_float32_0_1",
            "resize_policy": (
                "stretch_to_square" if architecture == "rtdetr-l" else "letterbox"
            ),
            "letterbox_color": (
                None if architecture == "rtdetr-l" else [114, 114, 114]
            ),
        },
        "items": items,
    }
    _emit("completed", kind="preprocessing_preview", result=result)
    return result


def _validate_experiment(spec: Mapping[str, object], artifacts: ArtifactStore):
    try:
        experiment = load_verified_training_experiment(
            artifacts, str(spec["experiment_spec_ref"]), str(spec["experiment_spec_digest"]),
            expected_task_ref=TASK_REF,
        )
    except TrainingInputError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    if experiment["task_ref"] != TASK_REF:
        raise UltralyticsDetectionWorkerError("Experiment task is not object detection")
    if experiment["backend"]["backend_ref"] != ULTRALYTICS_BACKEND_REF:
        raise UltralyticsDetectionWorkerError("Experiment backend is not Ultralytics")
    training_view = experiment["training_data_view"]
    base_model = experiment["base_model"]
    recipe = experiment["recipe"]
    bindings = (
        (spec["run_id"], experiment["run_id"]),
        (spec["dataset_version_ref"], experiment["dataset_version_ref"]),
        (spec["dataset_version_digest"], experiment["dataset_version_digest"]),
        (spec["training_view_ref"], training_view["materialization_ref"]),
        (spec["training_view_digest"], training_view["materialization_digest"]),
        (spec["base_model_ref"], base_model["artifact_ref"]),
        (spec["base_model_digest"], base_model["content_sha256"]),
        (int(spec["epochs"]), int(recipe["epochs"])),
        (int(spec["batch_size"]), int(recipe["batch_policy"]["batch_size"])),
        (float(spec["learning_rate"]), float(recipe["initial_learning_rate"])),
        (int(spec["image_size"]), int(recipe["image_size_px"])),
        (int(spec["seed"]), int(experiment["seed"])),
        (str(spec["device"]), str(experiment["resource_limits"]["device_policy"])),
        (
            int(spec["max_output_bytes"]),
            int(experiment["resource_limits"]["max_disk_bytes"]),
        ),
    )
    if any(supplied != frozen for supplied, frozen in bindings):
        raise UltralyticsDetectionWorkerError(
            "Ultralytics worker differs from ExperimentSpec"
        )
    return experiment


def _evaluate_model(
    model,
    *,
    architecture: str,
    rows: tuple[dict[str, object], ...],
    artifacts: ArtifactStore,
    class_names: tuple[str, ...],
    image_size: int,
    device,
):
    import numpy
    import torch
    from PIL import Image
    from ultralytics.utils import ops

    predictions = {}
    truths = {}
    model.eval()
    with torch.inference_mode():
        for row in rows:
            if row.get("split") != "validation":
                continue
            path = artifacts.resolve_ref(str(row["artifact_ref"]))
            with Image.open(path) as opened:
                image = opened.convert("RGB")
            prepared, _gain_x, _gain_y, _left, _top = _model_input_preview(
                image,
                architecture=architecture,
                image_size=image_size,
            )
            array = numpy.asarray(prepared).copy()
            tensor = (
                torch.from_numpy(array)
                .permute(2, 0, 1)
                .unsqueeze(0)
                .to(device=device, dtype=torch.float32)
                .div(255.0)
            )
            raw = model(tensor)
            prediction = raw[0] if isinstance(raw, (tuple, list)) else raw
            if architecture == "rtdetr-l":
                batch_prediction = prediction[0]
                bboxes, class_scores = batch_prediction.split(
                    (4, batch_prediction.shape[-1] - 4),
                    dim=-1,
                )
                boxes = ops.xywh2xyxy(bboxes)
                scores, labels = class_scores.max(-1)
                keep = scores > 0.001
                detections = torch.cat(
                    (
                        boxes[keep],
                        scores[keep, None],
                        labels[keep, None].to(boxes.dtype),
                    ),
                    dim=-1,
                )
                detections = detections[detections[:, 4].argsort(descending=True)][:300]
                detections[:, [0, 2]] *= image.width
                detections[:, [1, 3]] *= image.height
            else:
                detections = ops.non_max_suppression(
                    prediction,
                    conf_thres=0.001,
                    iou_thres=0.7,
                    max_det=300,
                    nc=len(class_names),
                )[0]
                if len(detections):
                    detections[:, :4] = ops.scale_boxes(
                        tensor.shape[2:], detections[:, :4], image.size[::-1]
                    )
            sample_id = str(row["sample_id"])
            predictions[sample_id] = {
                "boxes": detections[:, :4].detach().cpu().tolist(),
                "scores": detections[:, 4].detach().cpu().tolist(),
                "labels": (detections[:, 5].to(torch.int64) + 1)
                .detach()
                .cpu()
                .tolist(),
            }
            boxes = []
            labels = []
            for item in row.get("objects", ()):
                bbox = item["bbox"]
                x = float(bbox["x"])
                y = float(bbox["y"])
                boxes.append([x, y, x + float(bbox["w"]), y + float(bbox["h"])])
                labels.append(int(item["class_index"]) + 1)
            truths[sample_id] = {"boxes": boxes, "labels": labels}
    if not truths:
        raise UltralyticsDetectionWorkerError("Frozen validation split is empty")
    return evaluate_detection(predictions, truths, class_names)


def run_training(spec: Mapping[str, object]) -> dict[str, object]:
    artifacts = ArtifactStore(Path(str(spec["artifact_root"])).resolve(strict=True))
    _validate_experiment(spec, artifacts)

    import torch

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    ultralytics, YOLO, RTDETR = import_ultralytics(output_dir)
    seed = int(spec["seed"])
    seed_runtime(torch, seed)
    class_names = tuple(str(value) for value in spec["class_names"])
    materialized = materialize_ultralytics_detection_dataset(
        artifact_root=spec["artifact_root"],
        training_view_ref=str(spec["training_view_ref"]),
        training_view_digest=str(spec["training_view_digest"]),
        class_names=class_names,
        output_dir=output_dir,
    )
    base_ref = str(spec["base_model_ref"])
    base_digest = str(spec["base_model_digest"])
    if artifacts.current_digest(base_ref) != base_digest:
        raise UltralyticsDetectionWorkerError("Ultralytics base-model digest changed")
    base_path = artifacts.resolve_ref(base_ref)
    asset = training_model_asset(TASK_REF, str(spec["architecture"]))
    base_probe = probe_training_model_asset(asset, base_path)
    if base_probe["status"] != "valid":
        raise UltralyticsDetectionWorkerError(
            "Ultralytics base model is not the verified release"
        )
    try:
        device = resolve_device(torch, str(spec["device"]))
        trainer_model = load_provider_model(
            YOLO,
            RTDETR,
            base_path,
            architecture=str(spec["architecture"]),
            task="detect",
        )
    except UltralyticsTrainingError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error

    epochs = int(spec["epochs"])
    reported_epochs: set[int] = set()
    last_train_loss = 0.0

    def report_epoch(trainer) -> None:
        nonlocal last_train_loss
        epoch = int(trainer.epoch) + 1
        if epoch in reported_epochs:
            return
        reported_epochs.add(epoch)
        metrics = getattr(trainer, "metrics", {}) or {}
        loss = getattr(trainer, "loss", None)
        train_loss = (
            float(loss.detach().mean().cpu().item())
            if hasattr(loss, "detach")
            else float(loss or 0.0)
        )
        last_train_loss = train_loss
        _emit(
            "epoch",
            epoch=epoch,
            epochs=epochs,
            progress=epoch / epochs,
            train_loss=train_loss,
            map50=float(metrics.get("metrics/mAP50(B)", 0.0) or 0.0),
            map50_95=float(metrics.get("metrics/mAP50-95(B)", 0.0) or 0.0),
            precision=float(metrics.get("metrics/precision(B)", 0.0) or 0.0),
            recall=float(metrics.get("metrics/recall(B)", 0.0) or 0.0),
        )

    trainer_model.add_callback("on_fit_epoch_end", report_epoch)
    augmentation = bool(spec["augmentation"])
    _emit(
        "phase",
        phase="training",
        message=translate(
            "LearningMessages",
            "Дообучаем {architecture} на {device}…",
        ).format(architecture=spec['architecture'], device=device.upper()),
        device="cuda" if device != "cpu" else "cpu",
    )
    run_name = "qualified-run"
    with redirect_stdout(sys.stderr):
        trainer_model.train(
            data=str(materialized.dataset_path),
            epochs=epochs,
            batch=min(int(spec["batch_size"]), materialized.train_count),
            imgsz=int(spec["image_size"]),
            device=device,
            workers=0,
            project=str(output_dir / "ultralytics-runs"),
            name=run_name,
            exist_ok=False,
            pretrained=True,
            optimizer="AdamW",
            lr0=float(spec["learning_rate"]),
            patience=0,
            seed=seed,
            deterministic=True,
            amp=device != "cpu",
            val=True,
            plots=False,
            save=True,
            save_period=-1,
            cache=False,
            verbose=False,
            rect=False,
            multi_scale=False,
            fraction=1.0,
            hsv_h=0.0,
            hsv_s=0.08 if augmentation else 0.0,
            hsv_v=0.08 if augmentation else 0.0,
            degrees=0.0,
            translate=0.0,
            scale=0.0,
            shear=0.0,
            perspective=0.0,
            flipud=0.0,
            fliplr=0.5 if augmentation else 0.0,
            bgr=0.0,
            mosaic=0.0,
            mixup=0.0,
            copy_paste=0.0,
            auto_augment=None,
            erasing=0.0,
        )
    upstream_best = output_dir / "ultralytics-runs" / run_name / "weights" / "best.pt"
    if not upstream_best.is_file():
        raise UltralyticsDetectionWorkerError("Ultralytics did not produce best.pt")
    _emit(
        "phase",
        phase="evaluating",
        message=translate("LearningMessages", "Независимо проверяем лучшую эпоху метриками Screph…"),
    )
    try:
        trained = load_provider_model(
            YOLO,
            RTDETR,
            upstream_best,
            architecture=str(spec["architecture"]),
            task="detect",
        )
    except UltralyticsTrainingError as error:
        raise UltralyticsDetectionWorkerError(str(error)) from error
    model = trained.model.to(torch.device("cuda:0" if device != "cpu" else "cpu"))
    rows = tuple(
        json.loads(line)
        for line in artifacts.resolve_ref(str(spec["training_view_ref"]))
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    )
    evaluated = _evaluate_model(
        model,
        architecture=str(spec["architecture"]),
        rows=rows,
        artifacts=artifacts,
        class_names=class_names,
        image_size=int(spec["image_size"]),
        device=next(model.parameters()).device,
    )
    metrics = {
        "task_ref": TASK_REF,
        "backend_ref": ULTRALYTICS_BACKEND_REF,
        "backend_version": str(ultralytics.__version__),
        "epoch": epochs,
        "training_sample_count": materialized.train_count,
        "validation_sample_count": materialized.validation_count,
        "train_loss": last_train_loss,
        **evaluated,
        "class_names": list(class_names),
        "device": "cuda" if device != "cpu" else "cpu",
        "python_version": sys.version.split()[0],
        "torch_version": str(torch.__version__),
        "selection": "ultralytics_best_fitness_then_screph_validation",
    }
    checkpoint_path = output_dir / "best-model.pt"
    temporary_checkpoint = output_dir / "best-model.pt.tmp"
    selected_state = {
        key: value.detach().cpu() for key, value in model.state_dict().items()
    }
    torch.save(
        {
            "format": CANDIDATE_CHECKPOINT_FORMAT,
            "backend_ref": ULTRALYTICS_BACKEND_REF,
            "backend_version": str(ultralytics.__version__),
            "architecture": str(spec["architecture"]),
            "class_ids": list(spec["class_ids"]),
            "class_names": list(class_names),
            "image_size": int(spec["image_size"]),
            "experiment_spec_ref": str(spec["experiment_spec_ref"]),
            "experiment_spec_digest": str(spec["experiment_spec_digest"]),
            "base_model_ref": base_ref,
            "base_model_digest": base_digest,
            "selected_epoch": epochs,
            "selection_metric": "screph_validation_map50",
            "model_yaml": plain_model_yaml(model.yaml),
            "state_dict": selected_state,
        },
        temporary_checkpoint,
    )
    os.replace(temporary_checkpoint, checkpoint_path)
    metrics_path = output_dir / "metrics.json"
    temporary_metrics = output_dir / "metrics.json.tmp"
    temporary_metrics.write_text(
        json.dumps(metrics, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary_metrics, metrics_path)
    verification_path = write_training_output_verification(
        torch_module=torch,
        spec=spec,
        checkpoint_path=checkpoint_path,
        metrics_path=metrics_path,
        task_ref=TASK_REF,
        backend_ref=ULTRALYTICS_BACKEND_REF,
        backend_version=str(ultralytics.__version__),
        expected_state_dict=selected_state,
        training_sample_count=materialized.train_count,
        validation_sample_count=materialized.validation_count,
    )
    if (
        checkpoint_path.stat().st_size
        + metrics_path.stat().st_size
        + verification_path.stat().st_size
        > int(spec["max_output_bytes"])
    ):
        raise UltralyticsDetectionWorkerError(
            "Ultralytics outputs exceed the run disk limit"
        )
    _emit(
        "completed",
        progress=1.0,
        checkpoint_path=str(checkpoint_path),
        metrics_path=str(metrics_path),
        verification_path=str(verification_path),
        metrics=metrics,
    )
    return metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--activation-token")
    args = parser.parse_args(argv)
    try:
        if args.activation_token:
            _await_supervisor_activation(args.activation_token)
        spec = _read_spec(args.spec.resolve(strict=True))
        if spec["format"] == RUNTIME_PROBE_SPEC_FORMAT:
            run_runtime_probe(spec)
        elif spec["format"] == BASE_PREPARATION_SPEC_FORMAT:
            run_base_preparation(spec)
        elif spec["format"] == PREPROCESSING_PREVIEW_SPEC_FORMAT:
            run_preprocessing_preview(spec)
        else:
            run_training(spec)
    except Exception as error:
        _emit("error", message=str(error) or type(error).__name__)
        print(str(error) or type(error).__name__, file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ARCHITECTURES",
    "BASE_CHECKPOINT_FORMAT",
    "BASE_PREPARATION_SPEC_FORMAT",
    "CANDIDATE_CHECKPOINT_FORMAT",
    "PREPROCESSING_PREVIEW_SPEC_FORMAT",
    "RUNTIME_PROBE_SPEC_FORMAT",
    "WORKER_SPEC_FORMAT",
    "UltralyticsDetectionWorkerError",
    "run_base_preparation",
    "run_preprocessing_preview",
    "run_runtime_probe",
    "run_training",
]
