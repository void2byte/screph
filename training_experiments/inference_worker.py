"""One-shot trusted inference preview for Screph-promoted image models."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import hashlib
import json
import math
from pathlib import Path
import sys
from time import perf_counter

from project_core import ArtifactStore
from training_experiments.candidate_runtime import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    MINIMUM_DETECTION_SCORE,
    SEGMENTATION_TASK_REF,
    build_candidate_model,
    load_candidate_runtime,
)
from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT
from training_experiments.worker_protocol import write_worker_event
from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    PROMPT_SEGMENTATION_PROVIDER_REF,
    PROMPT_SEGMENTATION_RESULT_FORMAT,
    PROMPT_SEGMENTATION_SPEC_FORMAT,
)

INFERENCE_SPEC_FORMAT = "screph.image-model-inference-preview.v1"
INFERENCE_RESULT_FORMAT = "screph.image-model-inference-preview-result.v1"
MAX_PREVIEW_IMAGES = 20


class InferencePreviewError(RuntimeError):
    pass


def _await_owner_activation(token: str) -> None:
    expected = (str(token) + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise InferencePreviewError(
            "Inference worker was not activated by its exact owner"
        )


def _read_mapping(path: Path, description: str) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise InferencePreviewError(f"Cannot read {description}: {path}") from error
    if not isinstance(payload, dict):
        raise InferencePreviewError(f"{description} must be a JSON object")
    return payload


def _read_spec(path: Path) -> dict[str, object]:
    payload = _read_mapping(path, "inference preview spec")
    required = {
        "format",
        "artifact_root",
        "model_manifest_ref",
        "model_manifest_digest",
        "image_paths",
        "device",
    }
    if set(payload) != required or payload.get("format") != INFERENCE_SPEC_FORMAT:
        raise InferencePreviewError("Unsupported inference preview spec")
    image_paths = payload.get("image_paths")
    if (
        not isinstance(image_paths, Sequence)
        or isinstance(image_paths, (str, bytes))
        or not 1 <= len(image_paths) <= MAX_PREVIEW_IMAGES
        or not all(isinstance(value, str) and value.strip() for value in image_paths)
    ):
        raise InferencePreviewError("Inference preview requires 1..20 image paths")
    if payload.get("device") not in {"auto", "cpu", "cuda"}:
        raise InferencePreviewError("Inference preview device is unsupported")
    return payload


def _is_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _read_prompt_segmentation_spec(path: Path) -> dict[str, object]:
    payload = _read_mapping(path, "prompt segmentation spec")
    required = {
        "format",
        "image_path",
        "image_content_sha256",
        "width",
        "height",
        "model_path",
        "model_digest",
        "model_asset_id",
        "provider_ref",
        "device",
        "points",
        "box",
    }
    if (
        set(payload) != required
        or payload.get("format") != PROMPT_SEGMENTATION_SPEC_FORMAT
        or payload.get("model_asset_id") != MOBILE_SAM_ASSET.asset_id
        or payload.get("model_digest") != MOBILE_SAM_ASSET.digest
        or payload.get("provider_ref") != PROMPT_SEGMENTATION_PROVIDER_REF
    ):
        raise InferencePreviewError("Unsupported prompt segmentation spec")
    width = payload.get("width")
    height = payload.get("height")
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or width <= 0
        or isinstance(height, bool)
        or not isinstance(height, int)
        or height <= 0
    ):
        raise InferencePreviewError("Prompt segmentation image size is invalid")
    if payload.get("device") not in {"auto", "cpu", "cuda"}:
        raise InferencePreviewError("Prompt segmentation device is unsupported")
    for key in ("image_path", "model_path"):
        if not isinstance(payload.get(key), str) or not str(payload[key]).strip():
            raise InferencePreviewError(f"Prompt segmentation {key} is invalid")
    image_digest = str(payload.get("image_content_sha256") or "")
    if (
        len(image_digest) != 71
        or not image_digest.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in image_digest[7:])
    ):
        raise InferencePreviewError("Prompt segmentation image digest is invalid")

    points = payload.get("points")
    if not isinstance(points, list):
        raise InferencePreviewError("Prompt segmentation points must be a list")
    for point in points:
        if (
            not isinstance(point, list)
            or len(point) != 3
            or not _is_number(point[0])
            or not _is_number(point[1])
            or type(point[2]) is not int
            or point[2] not in {0, 1}
            or not math.isfinite(float(point[0]))
            or not math.isfinite(float(point[1]))
            or not 0.0 <= float(point[0]) <= width
            or not 0.0 <= float(point[1]) <= height
        ):
            raise InferencePreviewError("Prompt segmentation point is invalid")
    box = payload.get("box")
    if box is not None:
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(_is_number(value) for value in box)
            or not all(math.isfinite(float(value)) for value in box)
            or not 0.0 <= float(box[0]) < float(box[2]) <= width
            or not 0.0 <= float(box[1]) < float(box[3]) <= height
        ):
            raise InferencePreviewError("Prompt segmentation box is invalid")
    if not points and box is None:
        raise InferencePreviewError("Prompt segmentation requires a point or box")
    return payload


def _read_worker_spec(path: Path) -> dict[str, object]:
    payload = _read_mapping(path, "inference worker spec")
    spec_format = payload.get("format")
    if spec_format == INFERENCE_SPEC_FORMAT:
        return _read_spec(path)
    if spec_format == PROMPT_SEGMENTATION_SPEC_FORMAT:
        return _read_prompt_segmentation_spec(path)
    raise InferencePreviewError("Unsupported inference worker spec")


def _artifact_mapping(
    artifacts: ArtifactStore,
    artifact_ref: object,
    expected_digest: object,
    description: str,
) -> dict[str, object]:
    ref = str(artifact_ref or "")
    digest = str(expected_digest or "")
    if artifacts.current_digest(ref) != digest:
        raise InferencePreviewError(f"{description} digest changed")
    return _read_mapping(artifacts.resolve_ref(ref), description)


def _resolve_device(torch, requested: str):
    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if requested == "cuda" and not torch.cuda.is_available():
        raise InferencePreviewError("CUDA was selected but is unavailable")
    return torch.device(requested)


def _load_promoted_bundle(artifacts: ArtifactStore, spec: Mapping[str, object], torch):
    manifest = _artifact_mapping(
        artifacts,
        spec["model_manifest_ref"],
        spec["model_manifest_digest"],
        "promoted model manifest",
    )
    if manifest.get("format") != PROMOTED_MODEL_FORMAT:
        raise InferencePreviewError("Only Screph-promoted models can be previewed")
    candidate_ref = str(manifest.get("source_candidate_ref") or "")
    candidate_digest = str(manifest.get("source_candidate_digest") or "")
    bundle = load_candidate_runtime(
        artifacts,
        candidate_ref=candidate_ref,
        candidate_digest=candidate_digest,
        torch_module=torch,
    )
    candidate = bundle.candidate
    if bundle.task_ref != str(manifest.get("task_ref") or ""):
        raise InferencePreviewError("Promoted model task differs from its candidate")
    checkpoint_ref = str(manifest.get("checkpoint_ref") or "")
    checkpoint_digest = str(manifest.get("checkpoint_digest") or "")
    if checkpoint_ref != str(
        candidate.get("checkpoint_ref") or ""
    ) or checkpoint_digest != str(candidate.get("checkpoint_digest") or ""):
        raise InferencePreviewError("Promoted model checkpoint identity changed")
    return manifest, bundle


def _synchronize(torch, device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def _segmentation_mask_payload(torch, mask) -> dict[str, object] | None:
    from training_experiments.segmentation_worker import (
        _cropped_mask_transport_payload,
    )

    return _cropped_mask_transport_payload(torch, mask, threshold=0.5)


def _file_sha256_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _group_prompt_tensors(torch, points, labels, *, ratio: float, device):
    point_tensor = torch.as_tensor(
        points,
        dtype=torch.float32,
        device=device,
    )
    label_tensor = torch.as_tensor(
        labels,
        dtype=torch.int32,
        device=device,
    )
    return point_tensor.mul(ratio).unsqueeze(0), label_tensor.unsqueeze(0)


def run_prompt_segmentation(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import ultralytics
    from ultralytics import SAM
    from ultralytics.models.sam.predict import Predictor

    class GroupedPromptPredictor(Predictor):
        """Keep all foreground/background points in one SAM object prompt."""

        prompt_score = 0.0

        def inference(
            self,
            im,
            bboxes=None,
            points=None,
            labels=None,
            masks=None,
            multimask_output=True,
            *args,
            **kwargs,
        ):
            features = self.model.image_encoder(im)
            source_shape = self.batch[1][0].shape[:2]
            destination_shape = im.shape[2:]
            ratio = min(
                destination_shape[0] / source_shape[0],
                destination_shape[1] / source_shape[1],
            )
            grouped_points = None
            if points is not None:
                point_tensor, label_tensor = _group_prompt_tensors(
                    torch,
                    points,
                    labels,
                    ratio=ratio,
                    device=self.device,
                )
                grouped_points = (point_tensor, label_tensor)
            box_tensor = None
            if bboxes is not None:
                box_tensor = torch.as_tensor(
                    bboxes,
                    dtype=torch.float32,
                    device=self.device,
                ).reshape(1, 4)
                box_tensor = box_tensor.mul(ratio)
            sparse, dense = self.model.prompt_encoder(
                points=grouped_points,
                boxes=box_tensor,
                masks=None,
            )
            predicted_masks, predicted_scores = self.model.mask_decoder(
                image_embeddings=features,
                image_pe=self.model.prompt_encoder.get_dense_pe(),
                sparse_prompt_embeddings=sparse,
                dense_prompt_embeddings=dense,
                multimask_output=bool(multimask_output),
            )
            predicted_masks = predicted_masks.flatten(0, 1)
            predicted_scores = predicted_scores.flatten(0, 1)
            best = int(predicted_scores.argmax().item())
            self.prompt_score = float(predicted_scores[best].detach().cpu().item())
            return (
                predicted_masks[best : best + 1],
                predicted_scores[best : best + 1],
            )

    image_path = Path(str(spec["image_path"])).resolve(strict=True)
    model_path = Path(str(spec["model_path"])).resolve(strict=True)
    if _file_sha256_digest(image_path) != spec["image_content_sha256"]:
        raise InferencePreviewError("Prompt segmentation image digest changed")
    if (
        model_path.name != MOBILE_SAM_ASSET.filename
        or model_path.stat().st_size != MOBILE_SAM_ASSET.size_bytes
        or _file_sha256_digest(model_path) != MOBILE_SAM_ASSET.digest
    ):
        raise InferencePreviewError("Prompt segmentation model asset is invalid")

    device = _resolve_device(torch, str(spec["device"]))
    points = [[float(item[0]), float(item[1])] for item in spec["points"]]
    labels = [int(item[2]) for item in spec["points"]]
    box = spec["box"]
    model = SAM(str(model_path))
    predictor = GroupedPromptPredictor(
        overrides={
            "device": device.type,
            "verbose": False,
            "save": False,
            "show": False,
        }
    )
    predictor.setup_model(model.model, verbose=False)
    _synchronize(torch, device)
    started = perf_counter()
    results = predictor(
        source=str(image_path),
        points=points or None,
        labels=labels or None,
        bboxes=box,
        multimask_output=True,
    )
    _synchronize(torch, device)
    if len(results) != 1 or results[0].masks is None:
        raise InferencePreviewError("MobileSAM returned no prompt mask")
    mask_data = results[0].masks.data
    if len(mask_data) != 1:
        raise InferencePreviewError("MobileSAM returned an ambiguous prompt result")
    mask_payload = _segmentation_mask_payload(torch, mask_data[0])
    if mask_payload is None:
        raise InferencePreviewError("MobileSAM returned an empty prompt mask")
    raw_quality_score = predictor.prompt_score
    if not math.isfinite(raw_quality_score):
        raise InferencePreviewError("MobileSAM returned a non-finite quality score")
    confidence = min(1.0, max(0.0, raw_quality_score))
    return {
        "format": PROMPT_SEGMENTATION_RESULT_FORMAT,
        "purpose": "human_reviewed_prompt_proposal",
        "model_asset_id": MOBILE_SAM_ASSET.asset_id,
        "model_digest": MOBILE_SAM_ASSET.digest,
        "provider_ref": PROMPT_SEGMENTATION_PROVIDER_REF,
        "image_path": str(image_path),
        "image_content_sha256": str(spec["image_content_sha256"]),
        "width": int(spec["width"]),
        "height": int(spec["height"]),
        "device": device.type,
        "confidence": confidence,
        "raw_quality_score": raw_quality_score,
        "mask": mask_payload,
        "latency_ms": (perf_counter() - started) * 1000.0,
        "torch_version": str(torch.__version__),
        "ultralytics_version": str(ultralytics.__version__),
    }


def run_inference_preview(spec: Mapping[str, object]) -> dict[str, object]:
    import torch
    import torchvision
    from PIL import Image
    from torchvision import transforms
    from torchvision.transforms import functional as transform_functional

    artifacts = ArtifactStore(Path(str(spec["artifact_root"])).resolve(strict=True))
    manifest, bundle = _load_promoted_bundle(artifacts, spec, torch)
    checkpoint = bundle.checkpoint
    class_ids = bundle.class_ids
    class_names = bundle.class_names
    image_size = bundle.image_size
    device = _resolve_device(torch, str(spec["device"]))
    task_ref = bundle.task_ref
    model = build_candidate_model(bundle, torch_module=torch, torchvision=torchvision)
    if task_ref == CLASSIFICATION_TASK_REF:
        normalization = checkpoint.get("normalization")
        if not isinstance(normalization, Mapping):
            raise InferencePreviewError("Classifier normalization is missing")
        transform = transforms.Compose(
            (
                transforms.Resize((image_size, image_size)),
                transforms.ToTensor(),
                transforms.Normalize(
                    mean=tuple(float(value) for value in normalization["mean"]),
                    std=tuple(float(value) for value in normalization["std"]),
                ),
            )
        )
    else:
        transform = None
    model = model.to(device)
    model.eval()

    results = []
    with torch.inference_mode():
        for raw_path in spec["image_paths"]:
            path = Path(str(raw_path)).resolve(strict=True)
            with Image.open(path) as opened:
                image = opened.convert("RGB")
            width, height = image.size
            _synchronize(torch, device)
            started = perf_counter()
            if task_ref == CLASSIFICATION_TASK_REF:
                logits = model(transform(image).unsqueeze(0).to(device))
                probabilities = logits.softmax(dim=1)[0].detach().cpu()
                values, indices = probabilities.topk(min(3, len(class_ids)))
                predictions = [
                    {
                        "class_id": class_ids[int(index)],
                        "class_name": class_names[int(index)],
                        "confidence": float(value),
                    }
                    for value, index in zip(values.tolist(), indices.tolist())
                ]
            elif task_ref in {DETECTION_TASK_REF, SEGMENTATION_TASK_REF}:
                tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
                output = model([tensor.to(device)])[0]
                predictions = []
                boxes = output["boxes"].detach().cpu().tolist()
                labels = output["labels"].detach().cpu().tolist()
                scores = output["scores"].detach().cpu().tolist()
                masks = (
                    tuple(output["masks"])
                    if task_ref == SEGMENTATION_TASK_REF
                    else (None,) * len(boxes)
                )
                for box, label, score, mask in zip(
                    boxes,
                    labels,
                    scores,
                    masks,
                    strict=True,
                ):
                    confidence = float(score)
                    if confidence < MINIMUM_DETECTION_SCORE:
                        continue
                    class_index = int(label) - 1
                    prediction = {
                        "class_id": class_ids[class_index],
                        "class_name": class_names[class_index],
                        "confidence": confidence,
                        "bbox": {
                            "x": float(box[0]),
                            "y": float(box[1]),
                            "w": float(box[2] - box[0]),
                            "h": float(box[3] - box[1]),
                        },
                    }
                    if mask is not None:
                        mask_payload = _segmentation_mask_payload(torch, mask)
                        if mask_payload is None:
                            continue
                        prediction["mask"] = mask_payload
                    predictions.append(prediction)
            else:
                raise InferencePreviewError("Inference task is unsupported")
            _synchronize(torch, device)
            results.append(
                {
                    "image_path": str(path),
                    "image_name": path.name,
                    "width": width,
                    "height": height,
                    "latency_ms": (perf_counter() - started) * 1000.0,
                    "predictions": predictions,
                }
            )
    return {
        "format": INFERENCE_RESULT_FORMAT,
        "purpose": "interactive_preview_not_evaluation",
        "model_id": str(manifest["model_id"]),
        "task_ref": task_ref,
        "device": device.type,
        "minimum_detection_score": MINIMUM_DETECTION_SCORE,
        "results": results,
        "torch_version": str(torch.__version__),
        "torchvision_version": str(torchvision.__version__),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--activation-token", required=True)
    args = parser.parse_args(argv)
    try:
        _await_owner_activation(args.activation_token)
        spec = _read_worker_spec(args.spec.resolve(strict=True))
        if spec["format"] == INFERENCE_SPEC_FORMAT:
            result = run_inference_preview(spec)
        else:
            result = run_prompt_segmentation(spec)
    except Exception as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        return 1
    write_worker_event(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "INFERENCE_RESULT_FORMAT",
    "INFERENCE_SPEC_FORMAT",
    "InferencePreviewError",
    "MAX_PREVIEW_IMAGES",
    "MINIMUM_DETECTION_SCORE",
    "PROMPT_SEGMENTATION_RESULT_FORMAT",
    "PROMPT_SEGMENTATION_SPEC_FORMAT",
    "run_inference_preview",
    "run_prompt_segmentation",
]
