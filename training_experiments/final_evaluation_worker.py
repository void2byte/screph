"""One-shot ML worker for an explicit locked-test EvaluationRun."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
from pathlib import Path
import sys

from learning_data import BinaryInstanceMask, INSTANCE_MASK_FORMAT
from project_core import ArtifactStore

from .candidate_runtime import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    SEGMENTATION_TASK_REF,
    build_candidate_model,
    load_candidate_runtime,
)
from .final_evaluation import FINAL_EVALUATION_SPEC_FORMAT
from .worker_protocol import write_worker_event


FINAL_EVALUATION_WORKER_SPEC_FORMAT = (
    "screph.image-final-evaluation-worker-spec.v1"
)
FINAL_EVALUATION_WORKER_RESULT_FORMAT = (
    "screph.image-final-evaluation-worker-result.v1"
)


class FinalEvaluationWorkerError(RuntimeError):
    pass


def _read_mapping(path: Path, label: str) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise FinalEvaluationWorkerError(f"Cannot read {label}: {path}") from error
    if not isinstance(payload, dict):
        raise FinalEvaluationWorkerError(f"{label} must be an object")
    return payload


def _read_worker_spec(path: Path) -> dict[str, object]:
    spec = _read_mapping(path, "final-evaluation worker spec")
    required = {
        "format",
        "artifact_root",
        "evaluation_spec_ref",
        "evaluation_spec_digest",
    }
    if set(spec) != required or spec.get("format") != (
        FINAL_EVALUATION_WORKER_SPEC_FORMAT
    ):
        raise FinalEvaluationWorkerError("Unsupported final-evaluation worker spec")
    return spec


def _load_evaluation_spec(
    artifacts: ArtifactStore,
    worker_spec: Mapping[str, object],
) -> dict[str, object]:
    artifact_ref = str(worker_spec["evaluation_spec_ref"])
    expected_digest = str(worker_spec["evaluation_spec_digest"])
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise FinalEvaluationWorkerError("EvaluationRun spec digest changed")
    spec = artifacts.load_json(artifact_ref)
    if (
        not isinstance(spec, dict)
        or spec.get("format") != FINAL_EVALUATION_SPEC_FORMAT
        or spec.get("purpose") != "final_test"
    ):
        raise FinalEvaluationWorkerError("EvaluationRun spec is invalid")
    for ref_field, digest_field, label in (
        ("candidate_manifest_ref", "candidate_manifest_digest", "candidate"),
        ("dataset_version_ref", "dataset_version_digest", "DatasetVersion"),
        ("split_assignment_ref", "split_assignment_digest", "split assignment"),
        ("test_view_ref", "test_view_digest", "locked test view"),
        ("exposure_ref", "exposure_digest", "test exposure"),
    ):
        if artifacts.current_digest(str(spec.get(ref_field) or "")) != str(
            spec.get(digest_field) or ""
        ):
            raise FinalEvaluationWorkerError(f"{label} digest changed")
    return spec


def _read_test_view(
    artifacts: ArtifactStore,
    spec: Mapping[str, object],
) -> tuple[dict[str, object], ...]:
    rows: list[dict[str, object]] = []
    path = artifacts.resolve_ref(str(spec["test_view_ref"]))
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("split") != "test":
                raise FinalEvaluationWorkerError(
                    f"Locked test row {line_number} is invalid"
                )
            media_ref = str(row.get("artifact_ref") or "")
            media_digest = str(row.get("content_sha256") or "")
            if artifacts.current_digest(media_ref) != media_digest:
                raise FinalEvaluationWorkerError(
                    f"Locked test media changed: {row.get('sample_id')}"
                )
            rows.append(row)
    if len(rows) != int(spec["test_sample_count"]):
        raise FinalEvaluationWorkerError("Locked test sample count changed")
    sample_ids = tuple(str(row.get("sample_id") or "") for row in rows)
    if any(not sample_id for sample_id in sample_ids) or len(sample_ids) != len(
        set(sample_ids)
    ):
        raise FinalEvaluationWorkerError("Locked test sample IDs are invalid")
    return tuple(rows)


def _resolve_device(torch, requested: str):
    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if requested == "cuda" and not torch.cuda.is_available():
        raise FinalEvaluationWorkerError("CUDA was selected but is unavailable")
    if requested not in {"cpu", "cuda"}:
        raise FinalEvaluationWorkerError("Evaluation device is unsupported")
    return torch.device(requested)


def _classification_evaluation(
    *,
    artifacts: ArtifactStore,
    rows: tuple[dict[str, object], ...],
    bundle,
    model,
    device,
    torch,
    transforms,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset

    normalization = bundle.checkpoint.get("normalization")
    if not isinstance(normalization, Mapping):
        raise FinalEvaluationWorkerError("Classifier normalization is missing")
    transform = transforms.Compose(
        (
            transforms.Resize((bundle.image_size, bundle.image_size)),
            transforms.ToTensor(),
            transforms.Normalize(
                mean=tuple(float(value) for value in normalization["mean"]),
                std=tuple(float(value) for value in normalization["std"]),
            ),
        )
    )

    class TestDataset(Dataset):
        def __len__(self) -> int:
            return len(rows)

        def __getitem__(self, index: int):
            row = rows[index]
            class_index = int(row["class_index"])
            if (
                not 0 <= class_index < len(bundle.class_ids)
                or row.get("class_id") != bundle.class_ids[class_index]
            ):
                raise FinalEvaluationWorkerError(
                    f"Locked test class mapping changed: {row['sample_id']}"
                )
            with Image.open(artifacts.resolve_ref(str(row["artifact_ref"]))) as opened:
                image = opened.convert("RGB")
            return transform(image), class_index, str(row["sample_id"])

    recipe = bundle.candidate["recipe"]
    batch_size = min(int(recipe["batch_size"]), len(rows))
    loader = DataLoader(
        TestDataset(),
        batch_size=batch_size,
        shuffle=False,
        num_workers=0,
    )
    confusion = [
        [0 for _ in bundle.class_names]
        for _ in bundle.class_names
    ]
    errors: list[dict[str, object]] = []
    correct = 0
    with torch.inference_mode():
        for images, labels, sample_ids in loader:
            logits = model(images.to(device))
            confidences, predictions = logits.softmax(dim=1).max(dim=1)
            correct += int((predictions.cpu() == labels).sum().item())
            for sample_id, truth, prediction, confidence in zip(
                sample_ids,
                labels.tolist(),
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
    from training_experiments.classification_metrics import macro_f1

    per_class: list[dict[str, object]] = []
    for index, class_name in enumerate(bundle.class_names):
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
    return (
        {
            "accuracy": correct / len(rows),
            "macro_f1": macro_f1(confusion),
            "confusion_matrix": confusion,
            "class_names": list(bundle.class_names),
            "per_class": per_class,
        },
        errors,
    )


def _detection_evaluation(
    *,
    artifacts: ArtifactStore,
    rows: tuple[dict[str, object], ...],
    bundle,
    model,
    device,
    torch,
    transform_functional,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset

    class TestDataset(Dataset):
        def __len__(self) -> int:
            return len(rows)

        def __getitem__(self, index: int):
            row = rows[index]
            with Image.open(artifacts.resolve_ref(str(row["artifact_ref"]))) as opened:
                image = opened.convert("RGB")
            if image.size != (int(row["width"]), int(row["height"])):
                raise FinalEvaluationWorkerError(
                    f"Locked test image dimensions changed: {row['sample_id']}"
                )
            boxes = []
            labels = []
            for item in row.get("objects", ()):
                class_index = int(item["class_index"])
                if (
                    not 0 <= class_index < len(bundle.class_ids)
                    or item.get("class_id") != bundle.class_ids[class_index]
                ):
                    raise FinalEvaluationWorkerError(
                        f"Locked test class mapping changed: {row['sample_id']}"
                    )
                bbox = item["bbox"]
                x = float(bbox["x"])
                y = float(bbox["y"])
                width = float(bbox["w"])
                height = float(bbox["h"])
                boxes.append([x, y, x + width, y + height])
                labels.append(class_index + 1)
            tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
            return (
                tensor,
                {
                    "boxes": boxes,
                    "labels": labels,
                },
                str(row["sample_id"]),
            )

    def collate(batch):
        images, targets, sample_ids = zip(*batch)
        return list(images), list(targets), list(sample_ids)

    recipe = bundle.candidate["recipe"]
    loader = DataLoader(
        TestDataset(),
        batch_size=min(int(recipe["batch_size"]), len(rows)),
        shuffle=False,
        num_workers=0,
        collate_fn=collate,
    )
    predictions: dict[str, dict[str, object]] = {}
    truths: dict[str, dict[str, object]] = {}
    with torch.inference_mode():
        for images, targets, sample_ids in loader:
            outputs = model([image.to(device) for image in images])
            for sample_id, target, output in zip(
                sample_ids,
                targets,
                outputs,
                strict=True,
            ):
                predictions[sample_id] = {
                    "boxes": output["boxes"].detach().cpu().tolist(),
                    "labels": output["labels"].detach().cpu().tolist(),
                    "scores": output["scores"].detach().cpu().tolist(),
                }
                truths[sample_id] = target
    from training_experiments.detection_metrics import evaluate_detection

    evaluated = evaluate_detection(predictions, truths, bundle.class_names)
    errors = evaluated.pop("errors")
    return evaluated, errors


def _segmentation_evaluation(
    *,
    artifacts: ArtifactStore,
    rows: tuple[dict[str, object], ...],
    bundle,
    model,
    device,
    torch,
    transform_functional,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    from PIL import Image
    from torch.utils.data import DataLoader, Dataset

    class TestDataset(Dataset):
        def __len__(self) -> int:
            return len(rows)

        def __getitem__(self, index: int):
            row = rows[index]
            width = int(row["width"])
            height = int(row["height"])
            with Image.open(artifacts.resolve_ref(str(row["artifact_ref"]))) as opened:
                image = opened.convert("RGB")
            if image.size != (width, height):
                raise FinalEvaluationWorkerError(
                    f"Locked test image dimensions changed: {row['sample_id']}"
                )
            masks: list[bytes] = []
            labels: list[int] = []
            for item in row.get("instances", ()):
                class_index = int(item["class_index"])
                if (
                    not 0 <= class_index < len(bundle.class_ids)
                    or item.get("class_id") != bundle.class_ids[class_index]
                ):
                    raise FinalEvaluationWorkerError(
                        f"Locked test class mapping changed: {row['sample_id']}"
                    )
                if item.get("mask_format") != INSTANCE_MASK_FORMAT:
                    raise FinalEvaluationWorkerError(
                        f"Locked test mask format changed: {row['sample_id']}"
                    )
                mask_ref = str(item["mask_ref"])
                mask_digest = str(item["mask_digest"])
                if artifacts.current_digest(mask_ref) != mask_digest:
                    raise FinalEvaluationWorkerError(
                        f"Locked test mask changed: {row['sample_id']}"
                    )
                mask = BinaryInstanceMask.from_bytes(
                    artifacts.resolve_ref(mask_ref).read_bytes()
                )
                if (mask.width, mask.height) != (width, height):
                    raise FinalEvaluationWorkerError(
                        f"Locked test mask dimensions changed: {row['sample_id']}"
                    )
                masks.append(mask.packed_bits)
                labels.append(class_index + 1)
            tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
            return tensor, {"masks": masks, "labels": labels}, str(row["sample_id"])

    def collate(batch):
        images, targets, sample_ids = zip(*batch)
        return list(images), list(targets), list(sample_ids)

    recipe = bundle.candidate["recipe"]
    loader = DataLoader(
        TestDataset(),
        batch_size=min(int(recipe["batch_size"]), len(rows)),
        shuffle=False,
        num_workers=0,
        collate_fn=collate,
    )
    predictions: dict[str, dict[str, object]] = {}
    truths: dict[str, dict[str, object]] = {}
    from training_experiments.segmentation_worker import _pack_mask_tensor

    with torch.inference_mode():
        for images, targets, sample_ids in loader:
            outputs = model([image.to(device) for image in images])
            for sample_id, target, output in zip(
                sample_ids,
                targets,
                outputs,
                strict=True,
            ):
                predictions[sample_id] = {
                    "masks": [
                        _pack_mask_tensor(torch, mask, threshold=0.5)
                        for mask in output["masks"]
                    ],
                    "labels": output["labels"].detach().cpu().tolist(),
                    "scores": output["scores"].detach().cpu().tolist(),
                }
                truths[sample_id] = target
    from training_experiments.segmentation_metrics import (
        evaluate_instance_segmentation,
    )

    evaluated = evaluate_instance_segmentation(
        predictions,
        truths,
        bundle.class_names,
    )
    errors = evaluated.pop("errors")
    return evaluated, errors


def run_final_evaluation(worker_spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from torchvision import transforms
    from torchvision.transforms import functional as transform_functional

    artifacts = ArtifactStore(
        Path(str(worker_spec["artifact_root"])).resolve(strict=True)
    )
    evaluation_spec = _load_evaluation_spec(artifacts, worker_spec)
    rows = _read_test_view(artifacts, evaluation_spec)
    bundle = load_candidate_runtime(
        artifacts,
        candidate_ref=str(evaluation_spec["candidate_manifest_ref"]),
        candidate_digest=str(evaluation_spec["candidate_manifest_digest"]),
        torch_module=torch,
    )
    if (
        bundle.task_ref != evaluation_spec.get("task_ref")
        or bundle.architecture != evaluation_spec.get("architecture")
        or list(bundle.class_ids) != evaluation_spec.get("class_ids")
        or list(bundle.class_names) != evaluation_spec.get("class_names")
        or bundle.image_size != int(evaluation_spec.get("image_size") or 0)
    ):
        raise FinalEvaluationWorkerError(
            "EvaluationRun spec does not match its candidate"
        )
    device = _resolve_device(torch, str(evaluation_spec["device"]))
    model = build_candidate_model(bundle, torch_module=torch, torchvision=torchvision)
    model = model.to(device)
    model.eval()
    if bundle.task_ref == CLASSIFICATION_TASK_REF:
        metrics, errors = _classification_evaluation(
            artifacts=artifacts,
            rows=rows,
            bundle=bundle,
            model=model,
            device=device,
            torch=torch,
            transforms=transforms,
        )
    elif bundle.task_ref == DETECTION_TASK_REF:
        metrics, errors = _detection_evaluation(
            artifacts=artifacts,
            rows=rows,
            bundle=bundle,
            model=model,
            device=device,
            torch=torch,
            transform_functional=transform_functional,
        )
    elif bundle.task_ref == SEGMENTATION_TASK_REF:
        metrics, errors = _segmentation_evaluation(
            artifacts=artifacts,
            rows=rows,
            bundle=bundle,
            model=model,
            device=device,
            torch=torch,
            transform_functional=transform_functional,
        )
    else:
        raise FinalEvaluationWorkerError("Evaluation task is unsupported")
    return {
        "format": FINAL_EVALUATION_WORKER_RESULT_FORMAT,
        "evaluation_id": str(evaluation_spec["evaluation_id"]),
        "purpose": "final_test",
        "task_ref": bundle.task_ref,
        "test_sample_count": len(rows),
        "metrics": metrics,
        "errors": errors,
        "device": device.type,
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        worker_spec = _read_worker_spec(args.spec.resolve(strict=True))
        result = run_final_evaluation(worker_spec)
    except Exception as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        return 1
    write_worker_event(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "FINAL_EVALUATION_WORKER_RESULT_FORMAT",
    "FINAL_EVALUATION_WORKER_SPEC_FORMAT",
    "FinalEvaluationWorkerError",
    "run_final_evaluation",
]
