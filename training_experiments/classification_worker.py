"""Isolated TorchVision worker for Screph single-label image classification."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
import os
from pathlib import Path
import random
import sys

from project_core import ArtifactStore
from training_experiments.classification_metrics import macro_f1
from training_experiments.training_inputs import TrainingInputError, load_verified_training_experiment
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from training_experiments.torchvision_weights import (
    CLASSIFICATION_TASK_REF,
    RUNTIME_PROBE_RESULT_FORMAT,
    TorchVisionWeightError,
    load_verified_torchvision_state,
    probe_torchvision_weight,
    supported_weight_architectures,
    torchvision_weight_asset,
)
from training_experiments.vision_preprocessing import (
    IMAGENET_MEAN,
    IMAGENET_STD,
    MAX_PREPROCESSING_PREVIEW_SAMPLES,
    PREPROCESSING_PREVIEW_RESULT_FORMAT,
    build_classification_evaluation_transform,
    build_classification_training_transform,
    denormalize_tensor_to_pil,
    load_preprocessing_preview_context,
    save_preview_png,
)
from training_experiments.worker_protocol import write_worker_event
from screph_process.messages import translate

WORKER_SPEC_FORMAT = "screph.classification-training-worker.v1"
BASE_PREPARATION_SPEC_FORMAT = "screph.classification-base-preparation.v1"
PREPROCESSING_PREVIEW_SPEC_FORMAT = "screph.classification-preprocessing-preview.v1"
RUNTIME_PROBE_SPEC_FORMAT = "screph.classification-runtime-probe.v1"
BASE_CHECKPOINT_FORMAT = "screph.torchvision-classifier-base.v1"
TASK_REF = CLASSIFICATION_TASK_REF
_ARCHITECTURES = frozenset(supported_weight_architectures(TASK_REF))


class ClassificationWorkerError(RuntimeError):
    pass


def _emit(event: str, **payload: object) -> None:
    write_worker_event({"event": event, **payload})


def _await_supervisor_activation(token: str) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise ClassificationWorkerError(
            "Training worker was not activated by its exact supervisor"
        )


def _read_spec(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ClassificationWorkerError("Unsupported classification worker spec")
    payload_format = payload.get("format")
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
    runtime_probe_required = {
        "format",
        "architecture",
    }
    if payload_format == WORKER_SPEC_FORMAT:
        required = training_required
    elif payload_format == BASE_PREPARATION_SPEC_FORMAT:
        required = base_required
    elif payload_format == PREPROCESSING_PREVIEW_SPEC_FORMAT:
        required = preview_required
    elif payload_format == RUNTIME_PROBE_SPEC_FORMAT:
        required = runtime_probe_required
    else:
        raise ClassificationWorkerError("Unsupported classification worker spec")
    if set(payload) != required:
        missing = sorted(required - set(payload))
        extra = sorted(set(payload) - required)
        raise ClassificationWorkerError(
            f"Worker spec fields differ: missing={missing}, extra={extra}"
        )
    if payload_format == RUNTIME_PROBE_SPEC_FORMAT:
        architecture = str(payload["architecture"])
        if architecture not in _ARCHITECTURES:
            raise ClassificationWorkerError(f"Unsupported architecture: {architecture}")
        return payload
    if payload_format == PREPROCESSING_PREVIEW_SPEC_FORMAT:
        architecture = str(payload["architecture"])
        if architecture not in _ARCHITECTURES:
            raise ClassificationWorkerError(f"Unsupported architecture: {architecture}")
        max_samples = int(payload["max_samples"])
        preview_seed = int(payload["preview_seed"])
        if not 1 <= max_samples <= MAX_PREPROCESSING_PREVIEW_SAMPLES:
            raise ClassificationWorkerError(
                "Preprocessing preview sample count is out of range"
            )
        if not 0 <= preview_seed <= 2_147_483_647:
            raise ClassificationWorkerError(
                "Preprocessing preview seed is out of range"
            )
        return payload

    architecture = str(payload["architecture"])
    if architecture not in _ARCHITECTURES:
        raise ClassificationWorkerError(f"Unsupported architecture: {architecture}")
    if payload_format == BASE_PREPARATION_SPEC_FORMAT:
        if int(payload["class_count"]) < 2:
            raise ClassificationWorkerError("At least two classes are required")
        return payload
    class_ids = payload["class_ids"]
    class_names = payload["class_names"]
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or len(class_ids) < 2
        or len(class_ids) != len(class_names)
    ):
        raise ClassificationWorkerError("Class IDs and names are invalid")
    resume_ref = payload["resume_checkpoint_ref"]
    resume_digest = payload["resume_checkpoint_digest"]
    if (resume_ref is None) != (resume_digest is None) or (
        resume_ref is not None
        and (type(resume_ref) is not str or type(resume_digest) is not str)
    ):
        raise ClassificationWorkerError("Resume checkpoint reference is invalid")
    return payload


def _read_training_view(
    artifacts: ArtifactStore,
    artifact_ref: str,
    expected_digest: str,
) -> tuple[dict[str, object], ...]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise ClassificationWorkerError("Training view digest does not match the spec")
    rows: list[dict[str, object]] = []
    with artifacts.resolve_ref(artifact_ref).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ClassificationWorkerError(
                    f"Training view row {line_number} is not an object"
                )
            rows.append(row)
    if not rows:
        raise ClassificationWorkerError("Training view is empty")
    return tuple(rows)


def _resolve_device(torch, requested: str):
    normalized = str(requested)
    if normalized == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if normalized == "cuda" and not torch.cuda.is_available():
        raise ClassificationWorkerError("CUDA was selected but is unavailable")
    if normalized not in {"cpu", "cuda"}:
        raise ClassificationWorkerError(f"Unsupported device: {normalized}")
    return torch.device(normalized)


def _weights_for_architecture(models, architecture: str):
    if architecture == "mobilenet_v3_small":
        return models.MobileNet_V3_Small_Weights.DEFAULT
    if architecture == "resnet18":
        return models.ResNet18_Weights.DEFAULT
    if architecture == "efficientnet_b0":
        return models.EfficientNet_B0_Weights.DEFAULT
    if architecture == "convnext_tiny":
        return models.ConvNeXt_Tiny_Weights.DEFAULT
    if architecture == "efficientnet_v2_s":
        return models.EfficientNet_V2_S_Weights.DEFAULT
    if architecture == "resnet50":
        return models.ResNet50_Weights.IMAGENET1K_V2
    if architecture == "swin_v2_t":
        return models.Swin_V2_T_Weights.DEFAULT
    raise ClassificationWorkerError(f"Unsupported architecture: {architecture}")


def run_runtime_probe(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from torchvision import models

    architecture = str(spec["architecture"])
    weights = _weights_for_architecture(models, architecture)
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
            weights,
            task_ref=TASK_REF,
            architecture=architecture,
        ),
    }
    _emit("completed", kind="runtime_probe", result=result)
    return result


def _build_model(
    torch,
    models,
    architecture: str,
    class_count: int,
    pretrained: bool,
):
    upstream_filename: str | None = None
    upstream_digest: str | None = None
    weights = _weights_for_architecture(models, architecture)
    state: Mapping[str, object] | None = None
    if pretrained:
        asset = torchvision_weight_asset(TASK_REF, architecture)
        try:
            state, upstream_filename, upstream_digest = load_verified_torchvision_state(
                torch, weights, asset
            )
        except TorchVisionWeightError as error:
            raise ClassificationWorkerError(str(error)) from error
    if architecture == "mobilenet_v3_small":
        model = models.mobilenet_v3_small(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.classifier[3] = torch.nn.Linear(
            model.classifier[3].in_features,
            class_count,
        )
        return model, upstream_filename, upstream_digest
    if architecture == "resnet18":
        model = models.resnet18(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.fc = torch.nn.Linear(model.fc.in_features, class_count)
        return model, upstream_filename, upstream_digest
    if architecture == "efficientnet_b0":
        model = models.efficientnet_b0(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.classifier[1] = torch.nn.Linear(
            model.classifier[1].in_features,
            class_count,
        )
        return model, upstream_filename, upstream_digest
    if architecture == "convnext_tiny":
        model = models.convnext_tiny(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.classifier[2] = torch.nn.Linear(
            model.classifier[2].in_features,
            class_count,
        )
        return model, upstream_filename, upstream_digest
    if architecture == "efficientnet_v2_s":
        model = models.efficientnet_v2_s(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.classifier[1] = torch.nn.Linear(
            model.classifier[1].in_features,
            class_count,
        )
        return model, upstream_filename, upstream_digest
    if architecture == "resnet50":
        model = models.resnet50(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.fc = torch.nn.Linear(model.fc.in_features, class_count)
        return model, upstream_filename, upstream_digest
    if architecture == "swin_v2_t":
        model = models.swin_v2_t(weights=None)
        if state is not None:
            model.load_state_dict(state)
        model.head = torch.nn.Linear(model.head.in_features, class_count)
        return model, upstream_filename, upstream_digest
    raise ClassificationWorkerError(f"Unsupported architecture: {architecture}")


def _seed_runtime(torch, seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def run_base_preparation(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from torchvision import models

    seed = int(spec["seed"])
    _seed_runtime(torch, seed)
    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    architecture = str(spec["architecture"])
    class_count = int(spec["class_count"])
    pretrained = bool(spec["pretrained"])
    resolved_device = _resolve_device(torch, str(spec["requested_device"])).type
    _emit(
        "phase",
        phase="preparing_base_model",
        message=translate("LearningMessages", "Готовим точное начальное состояние модели…"),
    )
    model, upstream_filename, upstream_digest = _build_model(
        torch,
        models,
        architecture,
        class_count,
        pretrained,
    )
    checkpoint_path = output_dir / "base-model.pt"
    temporary = output_dir / "base-model.pt.tmp"
    torch.save(
        {
            "format": BASE_CHECKPOINT_FORMAT,
            "architecture": architecture,
            "class_count": class_count,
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


def run_preprocessing_preview(
    spec: dict[str, object],
) -> dict[str, object]:
    context = load_preprocessing_preview_context(
        spec,
        expected_task_ref=TASK_REF,
    )

    import torch
    import torchvision
    from PIL import Image
    from torchvision import transforms
    from torchvision.transforms import functional as transform_functional

    experiment = context.experiment
    recipe = experiment["recipe"]
    image_size = int(recipe["image_size_px"])
    augmentation = bool(context.augmentation_recipe.get("enabled"))
    preview_seed = int(spec["preview_seed"])
    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    source_transform = build_classification_evaluation_transform(
        transforms,
        image_size,
    )
    training_transform = build_classification_training_transform(
        transforms,
        image_size,
        augmentation=augmentation,
    )

    items: list[dict[str, object]] = []
    for index, row in enumerate(context.rows):
        path = context.artifacts.resolve_ref(str(row["artifact_ref"]))
        with Image.open(path) as opened:
            image = opened.convert("RGB")
        source_tensor = source_transform(image)
        _seed_runtime(torch, preview_seed + index)
        transformed_tensor = training_transform(image)
        source_path, source_digest = save_preview_png(
            denormalize_tensor_to_pil(
                source_tensor,
                transform_functional=transform_functional,
            ),
            output_dir,
            f"preprocessing-source-{index:02d}.png",
        )
        transformed_path, transformed_digest = save_preview_png(
            denormalize_tensor_to_pil(
                transformed_tensor,
                transform_functional=transform_functional,
            ),
            output_dir,
            f"preprocessing-transformed-{index:02d}.png",
        )
        items.append(
            {
                "sample_id": str(row["sample_id"]),
                "class_id": str(row["class_id"]),
                "source_image_path": source_path,
                "source_image_digest": source_digest,
                "transformed_image_path": transformed_path,
                "transformed_image_digest": transformed_digest,
                "display_size": [image_size, image_size],
                "source_boxes": [],
                "transformed_boxes": [],
                "horizontally_flipped": False,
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
            "mean": list(IMAGENET_MEAN),
            "std": list(IMAGENET_STD),
            "display": "exact_tensor_after_inverse_normalization",
        },
        "items": items,
    }
    _emit("completed", kind="preprocessing_preview", result=result)
    return result


def run_training(spec: Mapping[str, object]) -> dict[str, object]:
    artifact_root = Path(str(spec["artifact_root"])).resolve(strict=True)
    artifacts = ArtifactStore(artifact_root)
    experiment_ref = str(spec["experiment_spec_ref"])
    experiment_digest = str(spec["experiment_spec_digest"])
    try:
        experiment = load_verified_training_experiment(
            artifacts, experiment_ref, experiment_digest,
            expected_task_ref=TASK_REF,
        )
    except TrainingInputError as error:
        raise ClassificationWorkerError(str(error)) from error

    import torch
    import torchvision
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset
    from torchvision import models, transforms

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
            raise ClassificationWorkerError(
                f"Worker field {field_name} differs from ExperimentSpec"
            )
    augmentation_ref = str(recipe["augmentation_recipe_ref"])
    augmentation_digest = str(recipe["augmentation_recipe_digest"])
    if artifacts.current_digest(augmentation_ref) != augmentation_digest:
        raise ClassificationWorkerError("Augmentation recipe digest changed")
    augmentation_payload = json.loads(
        artifacts.resolve_ref(augmentation_ref).read_text("utf-8")
    )
    if not isinstance(augmentation_payload, dict) or bool(
        augmentation_payload.get("enabled")
    ) != bool(spec["augmentation"]):
        raise ClassificationWorkerError(
            "Worker augmentation differs from ExperimentSpec recipe"
        )
    if artifacts.current_digest(str(spec["dataset_version_ref"])) != str(
        spec["dataset_version_digest"]
    ):
        raise ClassificationWorkerError("DatasetVersion digest changed")
    rows = _read_training_view(
        artifacts,
        str(spec["training_view_ref"]),
        str(spec["training_view_digest"]),
    )
    train_rows = tuple(row for row in rows if row.get("split") == "train")
    validation_rows = tuple(row for row in rows if row.get("split") == "validation")
    if not train_rows or not validation_rows:
        raise ClassificationWorkerError("Both train and validation rows are required")
    if len(train_rows) < 2:
        raise ClassificationWorkerError(
            "At least 2 training samples are required "
            f"(BatchNorm is undefined for a single sample); got {len(train_rows)}"
        )

    image_size = int(spec["image_size"])
    train_transform = build_classification_training_transform(
        transforms,
        image_size,
        augmentation=bool(spec["augmentation"]),
    )
    validation_transform = build_classification_evaluation_transform(
        transforms,
        image_size,
    )

    class ManifestDataset(Dataset):
        def __init__(self, entries, transform) -> None:
            self.entries = entries
            self.transform = transform

        def __len__(self) -> int:
            return len(self.entries)

        def __getitem__(self, index: int):
            row = self.entries[index]
            path = artifacts.resolve_ref(str(row["artifact_ref"]))
            with Image.open(path) as opened:
                image = opened.convert("RGB")
            return (
                self.transform(image),
                int(row["class_index"]),
                str(row["sample_id"]),
            )

    requested_batch = int(spec["batch_size"])
    effective_batch = min(requested_batch, len(train_rows))
    generator = torch.Generator()
    generator.manual_seed(seed)
    train_loader = DataLoader(
        ManifestDataset(train_rows, train_transform),
        batch_size=effective_batch,
        shuffle=True,
        num_workers=0,
        drop_last=False,
        generator=generator,
    )
    validation_loader = DataLoader(
        ManifestDataset(validation_rows, validation_transform),
        batch_size=min(requested_batch, len(validation_rows)),
        shuffle=False,
        num_workers=0,
    )

    device = _resolve_device(torch, str(spec["device"]))
    class_names = tuple(str(value) for value in spec["class_names"])
    model, _upstream_filename, _upstream_digest = _build_model(
        torch,
        models,
        str(spec["architecture"]),
        len(class_names),
        False,
    )
    base_ref = str(spec["base_model_ref"])
    base_digest = str(spec["base_model_digest"])
    if artifacts.current_digest(base_ref) != base_digest:
        raise ClassificationWorkerError("Base model digest changed")
    base_payload = torch.load(
        artifacts.resolve_ref(base_ref),
        map_location="cpu",
        weights_only=True,
    )
    if (
        not isinstance(base_payload, dict)
        or base_payload.get("format") != BASE_CHECKPOINT_FORMAT
        or str(base_payload.get("architecture")) != str(spec["architecture"])
        or int(base_payload.get("class_count") or 0) != len(class_names)
        or int(base_payload.get("seed", -1)) != seed
    ):
        raise ClassificationWorkerError("Base model checkpoint does not match the run")
    model.load_state_dict(base_payload["state_dict"])
    model = model.to(device)
    criterion = torch.nn.CrossEntropyLoss()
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
    train_totals = {"loss_sum": 0.0, "count": 0}

    def train_step(_engine, batch):
        images, labels, _sample_ids = batch
        images = images.to(device)
        labels = labels.to(device)
        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(
            device_type="cuda",
            enabled=device.type == "cuda",
        ):
            logits = model(images)
            loss = criterion(logits, labels)
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()
        train_totals["loss_sum"] += float(loss.detach().item()) * labels.size(0)
        train_totals["count"] += labels.size(0)
        return float(loss.detach().item())

    trainer = Engine(train_step)

    @trainer.on(Events.EPOCH_STARTED)
    def start_training_epoch(_engine) -> None:
        model.train()
        train_totals["loss_sum"] = 0.0
        train_totals["count"] = 0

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
            image_size=image_size,
            seed=seed,
            total_epochs=epochs,
        ),
        max_output_bytes=int(spec["max_output_bytes"]),
    )

    @trainer.on(Events.EPOCH_COMPLETED)
    def evaluate_epoch(engine) -> None:
        model.eval()
        validation_loss_sum = 0.0
        validation_count = 0
        correct = 0
        confusion = [[0 for _ in class_names] for _ in class_names]
        errors: list[dict[str, object]] = []
        with torch.inference_mode():
            for images, labels, sample_ids in validation_loader:
                images = images.to(device)
                labels = labels.to(device)
                logits = model(images)
                loss = criterion(logits, labels)
                confidences, predictions = logits.softmax(dim=1).max(dim=1)
                validation_loss_sum += float(loss.item()) * labels.size(0)
                validation_count += labels.size(0)
                correct += int((predictions == labels).sum().item())
                for sample_id, truth, prediction, confidence in zip(
                    sample_ids,
                    labels.detach().cpu().tolist(),
                    predictions.detach().cpu().tolist(),
                    confidences.detach().cpu().tolist(),
                    strict=True,
                ):
                    confusion[int(truth)][int(prediction)] += 1
                    if int(truth) != int(prediction):
                        errors.append(
                            {
                                "sample_id": str(sample_id),
                                "truth_index": int(truth),
                                "predicted_index": int(prediction),
                                "confidence": float(confidence),
                            }
                        )

        accuracy = correct / validation_count
        macro_f1_value = macro_f1(confusion)
        per_class: list[dict[str, object]] = []
        for index, class_name in enumerate(class_names):
            true_positive = confusion[index][index]
            false_positive = sum(row[index] for row in confusion) - true_positive
            false_negative = sum(confusion[index]) - true_positive
            precision_denominator = true_positive + false_positive
            recall_denominator = true_positive + false_negative
            precision = (
                0.0
                if precision_denominator == 0
                else true_positive / precision_denominator
            )
            recall = (
                0.0 if recall_denominator == 0 else true_positive / recall_denominator
            )
            f1_denominator = precision + recall
            per_class.append(
                {
                    "class_index": index,
                    "class_name": class_name,
                    "precision": precision,
                    "recall": recall,
                    "f1": (
                        0.0
                        if f1_denominator == 0
                        else 2 * precision * recall / f1_denominator
                    ),
                    "support": recall_denominator,
                }
            )
        metrics = {
            "task_ref": TASK_REF,
            "epoch": int(engine.state.epoch),
            "training_sample_count": train_totals["count"],
            "validation_sample_count": validation_count,
            "train_loss": train_totals["loss_sum"] / max(1, train_totals["count"]),
            "validation_loss": validation_loss_sum / validation_count,
            "accuracy": accuracy,
            "macro_f1": macro_f1_value,
            "confusion_matrix": confusion,
            "class_names": list(class_names),
            "per_class": per_class,
            "errors": errors,
            "device": device.type,
            "python_version": sys.version.split()[0],
            "torch_version": str(torch.__version__),
            "torchvision_version": str(torchvision.__version__),
            "backend_ref": "backend:torchvision",
            "backend_version": str(torchvision.__version__),
        }
        engine.state.metrics = metrics
        checkpoint_manager.consider_best(
            score=accuracy,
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
            validation_loss=metrics["validation_loss"],
            accuracy=metrics["accuracy"],
            macro_f1=metrics["macro_f1"],
        )

    checkpoint_manager.attach(on_checkpoint_saved=checkpoint_saved)
    resume_ref = spec.get("resume_checkpoint_ref")
    resume_digest = spec.get("resume_checkpoint_digest")
    try:
        if resume_ref is not None:
            if artifacts.current_digest(str(resume_ref)) != str(resume_digest):
                raise ClassificationWorkerError("Resume checkpoint digest changed")
            checkpoint_manager.restore(artifacts.resolve_ref(str(resume_ref)))

        _emit(
            "phase",
            phase="training",
            message=(
                translate(
                    "LearningMessages",
                    "Продолжаем обучение с эпохи {start_epoch} на {type}",
                ).format(start_epoch=checkpoint_manager.start_epoch, type=device.type.upper())
                if checkpoint_manager.completed_epoch
                else translate(
                    "LearningMessages",
                    "Обучение на {type}",
                ).format(type=device.type.upper())
            ),
            device=device.type,
        )
        if checkpoint_manager.completed_epoch < epochs:
            trainer.run(train_loader, max_epochs=epochs)
        best_state = checkpoint_manager.best_state_dict
        best_metrics = checkpoint_manager.best_metrics
    except IgniteTrainingError as error:
        raise ClassificationWorkerError(str(error)) from error

    output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
    checkpoint_path = output_dir / "best-model.pt"
    temporary_checkpoint = output_dir / "best-model.pt.tmp"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": str(torchvision.__version__),
            "architecture": str(spec["architecture"]),
            "class_ids": list(spec["class_ids"]),
            "class_names": list(class_names),
            "image_size": image_size,
            "experiment_spec_ref": experiment_ref,
            "experiment_spec_digest": experiment_digest,
            "base_model_ref": base_ref,
            "base_model_digest": base_digest,
            "selected_epoch": int(best_metrics["epoch"]),
            "selection_metric": "accuracy",
            "normalization": {
                "mean": [0.485, 0.456, 0.406],
                "std": [0.229, 0.224, 0.225],
            },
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
    output_size = (
        checkpoint_path.stat().st_size
        + metrics_path.stat().st_size
        + verification_path.stat().st_size
    )
    if output_size > int(spec["max_output_bytes"]):
        raise ClassificationWorkerError(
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
                raise ClassificationWorkerError(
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
    "BASE_CHECKPOINT_FORMAT",
    "BASE_PREPARATION_SPEC_FORMAT",
    "ClassificationWorkerError",
    "PREPROCESSING_PREVIEW_SPEC_FORMAT",
    "RUNTIME_PROBE_RESULT_FORMAT",
    "RUNTIME_PROBE_SPEC_FORMAT",
    "TASK_REF",
    "WORKER_SPEC_FORMAT",
    "main",
    "run_base_preparation",
    "run_preprocessing_preview",
    "run_runtime_probe",
    "run_training",
]
