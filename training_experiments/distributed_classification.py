"""Ray Train loop for exact multi-process image classification metrics."""

from __future__ import annotations

import json
import os
from pathlib import Path
import random
import sys
from typing import Mapping

from project_core import ArtifactStore
from training_experiments.classification_metrics import macro_f1
from training_experiments.classification_worker import (
    BASE_CHECKPOINT_FORMAT,
    ClassificationWorkerError,
    _build_model,
    _read_spec,
    _read_training_view,
)
from training_experiments.training_inputs import TrainingInputError, load_verified_training_experiment
from training_experiments.training_output_verification import (
    write_training_output_verification,
)
from training_experiments.vision_preprocessing import (
    build_classification_evaluation_transform,
    build_classification_training_transform,
)

MAX_DISTRIBUTED_ERRORS_PER_RANK = 200
MAX_DISTRIBUTED_ERRORS = 500


def ray_classification_train_loop(config: dict[str, object]) -> None:
    """Run on every Ray worker. Rank zero is the only output-file writer."""

    spec_path = Path(str(config["worker_spec_path"])).resolve(strict=True)
    spec = _read_spec(spec_path)
    if spec.get("resume_checkpoint_ref") is not None:
        raise ClassificationWorkerError(
            "Distributed classification does not support checkpoint resume"
        )
    artifacts = ArtifactStore(Path(str(spec["artifact_root"])).resolve(strict=True))
    try:
        experiment = load_verified_training_experiment(
            artifacts, str(spec["experiment_spec_ref"]), str(spec["experiment_spec_digest"]),
            expected_task_ref="classification.single_label.v1",
        )
    except TrainingInputError as error:
        raise ClassificationWorkerError(str(error)) from error

    import ray.train
    import ray.train.torch
    import torch
    import torch.distributed as dist
    import torchvision
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset, DistributedSampler, Subset
    from torchvision import models, transforms

    context = ray.train.get_context()
    rank = int(context.get_world_rank())
    world_size = int(context.get_world_size())
    expected_world_size = int(config["world_size"])
    if world_size != expected_world_size or world_size < 1:
        raise ClassificationWorkerError("Ray world size differs from the job bundle")
    if not dist.is_initialized():
        raise ClassificationWorkerError("Ray did not initialize torch.distributed")

    seed = int(spec["seed"])
    _seed_rank(torch, seed, rank)
    _validate_bindings(spec, experiment)
    recipe = experiment["recipe"]
    augmentation_ref = str(recipe["augmentation_recipe_ref"])
    augmentation_digest = str(recipe["augmentation_recipe_digest"])
    if artifacts.current_digest(augmentation_ref) != augmentation_digest:
        raise ClassificationWorkerError("Augmentation recipe digest changed")
    augmentation_recipe = artifacts.load_json(augmentation_ref)
    if not isinstance(augmentation_recipe, Mapping) or bool(
        augmentation_recipe.get("enabled")
    ) != bool(spec["augmentation"]):
        raise ClassificationWorkerError("Augmentation recipe differs from worker spec")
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
    if len(train_rows) < world_size or not validation_rows:
        raise ClassificationWorkerError(
            "Distributed training needs at least one train sample per worker and validation data"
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

    train_dataset = ManifestDataset(train_rows, train_transform)
    validation_dataset = ManifestDataset(validation_rows, validation_transform)
    train_sampler = DistributedSampler(
        train_dataset,
        num_replicas=world_size,
        rank=rank,
        shuffle=True,
        seed=seed,
        drop_last=False,
    )
    # Rank-striding has no padding: every validation sample is counted exactly once.
    validation_indices = _rank_strided_validation_indices(
        len(validation_dataset), rank=rank, world_size=world_size
    )
    validation_shard = Subset(validation_dataset, validation_indices)
    per_worker_batch = int(spec["batch_size"])
    generator = torch.Generator()
    generator.manual_seed(seed + rank)
    train_loader = DataLoader(
        train_dataset,
        batch_size=min(per_worker_batch, len(train_sampler)),
        sampler=train_sampler,
        num_workers=0,
        drop_last=False,
        generator=generator,
    )
    validation_loader = DataLoader(
        validation_shard,
        batch_size=max(1, min(per_worker_batch, len(validation_shard))),
        shuffle=False,
        num_workers=0,
    )

    device = ray.train.torch.get_device()
    expected_device = "cuda" if bool(config["use_gpu"]) else "cpu"
    if device.type != expected_device or str(spec["device"]) != expected_device:
        raise ClassificationWorkerError(
            "Ray resources differ from the frozen training device policy"
        )
    _validate_frozen_runtime_compatibility(
        artifacts,
        experiment,
        python_version=sys.version.split()[0],
        torch_version=str(torch.__version__),
        torchvision_version=str(torchvision.__version__),
        device=device.type,
    )
    class_names = tuple(str(value) for value in spec["class_names"])
    model, _filename, _digest = _build_model(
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
    model = ray.train.torch.prepare_model(model)
    criterion = torch.nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=float(spec["learning_rate"]))
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")
    epochs = int(spec["epochs"])
    best_score = -1.0
    best_state: dict[str, object] | None = None
    best_metrics: dict[str, object] | None = None
    padded_training_samples = int(train_sampler.total_size - len(train_rows))

    for epoch_index in range(epochs):
        train_sampler.set_epoch(epoch_index)
        model.train()
        local_train_loss_sum = 0.0
        local_train_count = 0
        for images, labels, _sample_ids in train_loader:
            images = images.to(device)
            labels = labels.to(device)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type="cuda", enabled=device.type == "cuda"):
                logits = model(images)
                loss = criterion(logits, labels)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            local_train_loss_sum += float(loss.detach().item()) * labels.size(0)
            local_train_count += labels.size(0)

        model.eval()
        # Exact rank-strided validation may give ranks a different number of
        # batches. Bypass the DDP wrapper for forward-only evaluation so its
        # buffer broadcasts cannot require matching forward-call counts; the
        # model state is already synchronized by DDP training, and metrics are
        # reduced explicitly below.
        evaluation_model = model.module if hasattr(model, "module") else model
        local_validation_loss_sum = 0.0
        local_validation_count = 0
        local_correct = 0
        local_confusion = torch.zeros(
            (len(class_names), len(class_names)), dtype=torch.int64, device=device
        )
        local_errors: list[dict[str, object]] = []
        with torch.inference_mode():
            for images, labels, sample_ids in validation_loader:
                images = images.to(device)
                labels = labels.to(device)
                logits = evaluation_model(images)
                loss = criterion(logits, labels)
                confidences, predictions = logits.softmax(dim=1).max(dim=1)
                local_validation_loss_sum += float(loss.item()) * labels.size(0)
                local_validation_count += labels.size(0)
                local_correct += int((predictions == labels).sum().item())
                for sample_id, truth, prediction, confidence in zip(
                    sample_ids,
                    labels.detach().cpu().tolist(),
                    predictions.detach().cpu().tolist(),
                    confidences.detach().cpu().tolist(),
                    strict=True,
                ):
                    local_confusion[int(truth), int(prediction)] += 1
                    if (
                        int(truth) != int(prediction)
                        and len(local_errors) < MAX_DISTRIBUTED_ERRORS_PER_RANK
                    ):
                        local_errors.append(
                            {
                                "sample_id": str(sample_id),
                                "truth_index": int(truth),
                                "predicted_index": int(prediction),
                                "confidence": float(confidence),
                            }
                        )

        totals = torch.tensor(
            [
                local_train_loss_sum,
                float(local_train_count),
                local_validation_loss_sum,
                float(local_validation_count),
                float(local_correct),
            ],
            dtype=torch.float64,
            device=device,
        )
        dist.all_reduce(totals, op=dist.ReduceOp.SUM)
        dist.all_reduce(local_confusion, op=dist.ReduceOp.SUM)
        gathered_errors: list[object] = [None for _ in range(world_size)]
        dist.all_gather_object(gathered_errors, local_errors)
        train_count = int(totals[1].item())
        validation_count = int(totals[3].item())
        correct = int(totals[4].item())
        if train_count < 1 or validation_count != len(validation_rows):
            raise ClassificationWorkerError(
                "Distributed metric reduction did not cover the exact dataset"
            )
        confusion = local_confusion.detach().cpu().tolist()
        if sum(sum(int(value) for value in row) for row in confusion) != (
            validation_count
        ):
            raise ClassificationWorkerError(
                "Distributed confusion matrix is incomplete"
            )
        errors = sorted(
            (
                dict(item)
                for shard in gathered_errors
                if isinstance(shard, list)
                for item in shard
                if isinstance(item, Mapping)
            ),
            key=lambda item: (-float(item["confidence"]), str(item["sample_id"])),
        )[:MAX_DISTRIBUTED_ERRORS]
        accuracy = correct / validation_count
        macro_f1_value = macro_f1(confusion)
        per_class = _per_class_metrics(confusion, class_names)
        epoch_metrics: dict[str, object] = {
            "task_ref": "classification.single_label.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": str(torchvision.__version__),
            "epoch": epoch_index + 1,
            "training_sample_count": len(train_rows),
            "validation_sample_count": validation_count,
            "train_loss": float(totals[0].item()) / train_count,
            "validation_loss": float(totals[2].item()) / validation_count,
            "accuracy": accuracy,
            "macro_f1": macro_f1_value,
            "confusion_matrix": confusion,
            "class_names": list(class_names),
            "per_class": per_class,
            "errors": errors,
            "errors_truncated": max(0, validation_count - correct - len(errors)),
            "device": device.type,
            "python_version": sys.version.split()[0],
            "ray_version": str(ray.__version__),
            "torch_version": str(torch.__version__),
            "torchvision_version": str(torchvision.__version__),
            "distributed_execution": {
                "executor": "ray",
                "world_size": world_size,
                "batch_size_semantics": "per_worker",
                "per_worker_batch_size": per_worker_batch,
                "effective_global_batch_size": per_worker_batch * world_size,
                "training_sampler": "distributed_padded",
                "training_padding_samples_per_epoch": padded_training_samples,
                "validation_sampler": "rank_strided_exact",
                "output_writer_rank": 0,
                "resume_supported": False,
            },
        }
        if rank == 0 and accuracy > best_score:
            best_score = accuracy
            unwrapped = model.module if hasattr(model, "module") else model
            best_state = {
                key: value.detach().cpu().clone()
                for key, value in unwrapped.state_dict().items()
            }
            best_metrics = epoch_metrics
        dist.barrier()
        ray.train.report(
            {
                "epoch": epoch_index + 1,
                "train_loss": float(epoch_metrics["train_loss"]),
                "validation_loss": float(epoch_metrics["validation_loss"]),
                "accuracy": accuracy,
                "macro_f1": macro_f1_value,
            }
        )
        dist.barrier()

    if rank == 0:
        if best_state is None or best_metrics is None:
            raise ClassificationWorkerError("Distributed training selected no model")
        output_dir = Path(str(spec["output_dir"])).resolve(strict=True)
        _write_terminal_outputs(
            torch,
            spec,
            output_dir,
            best_state,
            best_metrics,
            world_size=world_size,
        )
    dist.barrier()


def _validate_bindings(
    spec: Mapping[str, object], experiment: Mapping[str, object]
) -> None:
    training_data_view = experiment["training_data_view"]
    recipe = experiment["recipe"]
    base_model = experiment["base_model"]
    expected = (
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
        ("base_model_digest", spec["base_model_digest"], base_model["content_sha256"]),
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
        ("seed", int(spec["seed"]), int(experiment["seed"])),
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
    for field, supplied, frozen in expected:
        if supplied != frozen:
            raise ClassificationWorkerError(
                f"Distributed worker field {field} differs from ExperimentSpec"
            )


def _per_class_metrics(
    confusion: list[list[int]], class_names: tuple[str, ...]
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for index, class_name in enumerate(class_names):
        true_positive = int(confusion[index][index])
        false_positive = sum(int(row[index]) for row in confusion) - true_positive
        false_negative = sum(int(value) for value in confusion[index]) - true_positive
        precision_denominator = true_positive + false_positive
        recall_denominator = true_positive + false_negative
        precision = (
            0.0 if precision_denominator == 0 else true_positive / precision_denominator
        )
        recall = 0.0 if recall_denominator == 0 else true_positive / recall_denominator
        result.append(
            {
                "class_index": index,
                "class_name": class_name,
                "precision": precision,
                "recall": recall,
                "f1": (
                    0.0
                    if precision + recall == 0
                    else 2 * precision * recall / (precision + recall)
                ),
                "support": recall_denominator,
            }
        )
    return result


def _write_terminal_outputs(
    torch,
    spec: Mapping[str, object],
    output_dir: Path,
    best_state: Mapping[str, object],
    best_metrics: Mapping[str, object],
    *,
    world_size: int,
) -> None:
    distributed_execution = best_metrics.get("distributed_execution")
    if not isinstance(distributed_execution, Mapping):
        raise ClassificationWorkerError(
            "Distributed metrics are missing execution semantics"
        )
    if (
        distributed_execution.get("world_size") != world_size
        or distributed_execution.get("output_writer_rank") != 0
        or distributed_execution.get("resume_supported") is not False
    ):
        raise ClassificationWorkerError(
            "Distributed checkpoint semantics differ from the worker group"
        )
    checkpoint_execution = dict(distributed_execution)
    checkpoint_execution.update(
        {
            "python_version": str(best_metrics["python_version"]),
            "ray_version": str(best_metrics["ray_version"]),
            "torch_version": str(best_metrics["torch_version"]),
            "torchvision_version": str(best_metrics["torchvision_version"]),
        }
    )
    checkpoint_path = output_dir / "best-model.pt"
    temporary_checkpoint = output_dir / "best-model.pt.tmp"
    torch.save(
        {
            "format": "screph.torchvision-classifier.v1",
            "backend_ref": "backend:torchvision",
            "backend_version": str(best_metrics["torchvision_version"]),
            "architecture": str(spec["architecture"]),
            "class_ids": list(spec["class_ids"]),
            "class_names": list(spec["class_names"]),
            "image_size": int(spec["image_size"]),
            "experiment_spec_ref": str(spec["experiment_spec_ref"]),
            "experiment_spec_digest": str(spec["experiment_spec_digest"]),
            "base_model_ref": str(spec["base_model_ref"]),
            "base_model_digest": str(spec["base_model_digest"]),
            "selected_epoch": int(best_metrics["epoch"]),
            "selection_metric": "accuracy",
            "normalization": {
                "mean": [0.485, 0.456, 0.406],
                "std": [0.229, 0.224, 0.225],
            },
            "distributed_execution": checkpoint_execution,
            "state_dict": dict(best_state),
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
        task_ref="classification.single_label.v1",
        backend_ref="backend:torchvision",
        backend_version=str(best_metrics["torchvision_version"]),
        expected_state_dict=best_state,
        training_sample_count=int(best_metrics["training_sample_count"]),
        validation_sample_count=int(best_metrics["validation_sample_count"]),
    )
    if (
        checkpoint_path.stat().st_size
        + metrics_path.stat().st_size
        + verification_path.stat().st_size
        > int(spec["max_output_bytes"])
    ):
        raise ClassificationWorkerError(
            "Distributed outputs exceed the ExperimentSpec disk limit"
        )


def _seed_rank(torch, seed: int, rank: int) -> None:
    random.seed(seed + rank)
    torch.manual_seed(seed + rank)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed + rank)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def _rank_strided_validation_indices(
    sample_count: int,
    *,
    rank: int,
    world_size: int,
) -> tuple[int, ...]:
    if type(sample_count) is not int or sample_count < 0:
        raise ValueError("sample_count must be a non-negative int")
    if type(world_size) is not int or world_size < 1:
        raise ValueError("world_size must be a positive int")
    if type(rank) is not int or not 0 <= rank < world_size:
        raise ValueError("rank must belong to the worker group")
    return tuple(range(rank, sample_count, world_size))


def _validate_frozen_runtime_compatibility(
    artifacts: ArtifactStore,
    experiment: Mapping[str, object],
    *,
    python_version: str,
    torch_version: str,
    torchvision_version: str,
    device: str,
) -> None:
    backend = experiment.get("backend")
    if not isinstance(backend, Mapping):
        raise ClassificationWorkerError("ExperimentSpec backend is missing")
    runtime_ref = str(backend.get("runtime_profile_artifact_ref") or "")
    runtime_digest = str(backend.get("runtime_profile_digest") or "")
    if artifacts.current_digest(runtime_ref) != runtime_digest:
        raise ClassificationWorkerError("Frozen runtime profile digest changed")
    profile = artifacts.load_json(runtime_ref)
    if (
        not isinstance(profile, Mapping)
        or profile.get("format") != "screph.ml-runtime-profile.v1"
        or _python_abi_version(str(profile.get("python_version") or ""))
        != _python_abi_version(python_version)
        or _release_version(str(profile.get("torch_version") or ""))
        != _release_version(torch_version)
        or _release_version(str(profile.get("torchvision_version") or ""))
        != _release_version(torchvision_version)
        or _release_version(str(backend.get("backend_version") or ""))
        != _release_version(torchvision_version)
        or str(profile.get("device") or "") != device
    ):
        raise ClassificationWorkerError(
            "Ray worker runtime is incompatible with the frozen ExperimentSpec"
        )


def _release_version(value: str) -> str:
    return str(value).split("+", 1)[0]


def _python_abi_version(value: str) -> tuple[str, str]:
    parts = str(value).split(".")
    return tuple(parts[:2]) if len(parts) >= 2 else ("", "")


__all__ = [
    "MAX_DISTRIBUTED_ERRORS",
    "MAX_DISTRIBUTED_ERRORS_PER_RANK",
    "ray_classification_train_loop",
]
