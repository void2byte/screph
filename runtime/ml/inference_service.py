"""Reusable candidate/promoted-model inference runtime service.

Heavy ML dependencies are imported only while an exact model runtime is loaded.
The service is UI-free and keeps one verified model resident for many frames.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from time import perf_counter

from project_core import ArtifactStore
from runtime.sources import SourceFrame
from training_experiments.candidate_runtime import (
    CANDIDATE_FORMAT,
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    MINIMUM_DETECTION_SCORE,
    SEGMENTATION_TASK_REF,
    build_candidate_model,
    load_candidate_runtime,
)
from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT
from runtime.ml.streaming_inference.contracts import (
    ModelFramePrediction,
    ImageModelRuntimeConfig,
    StreamingInferenceContractError,
)


class ImageModelInferenceService:
    """One digest-bound model loaded once for synchronous frame inference."""

    def __init__(
        self,
        *,
        config: ImageModelRuntimeConfig,
        model_id: str,
        task_ref: str,
        class_ids: tuple[str, ...],
        class_names: tuple[str, ...],
        model,
        torch_module,
        device,
        classification_transform=None,
    ) -> None:
        self._config = config
        self._model_id = str(model_id)
        self._task_ref = str(task_ref)
        self._class_ids = tuple(class_ids)
        self._class_names = tuple(class_names)
        self._model = model
        self._torch = torch_module
        self._device = device
        self._classification_transform = classification_transform
        self._closed = False

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def task_ref(self) -> str:
        return self._task_ref

    @property
    def device(self) -> str:
        return str(self._device.type)

    @classmethod
    def load(
        cls,
        config: ImageModelRuntimeConfig,
    ) -> "ImageModelInferenceService":
        if not isinstance(config, ImageModelRuntimeConfig):
            raise TypeError("config must be an ImageModelRuntimeConfig")

        import torch
        import torchvision
        from torchvision import transforms

        artifact_root = Path(config.artifact_root).resolve(strict=True)
        artifacts = ArtifactStore(artifact_root)
        if artifacts.current_digest(config.model_manifest_ref) != (
            config.model_manifest_digest
        ):
            raise StreamingInferenceContractError(
                "image model manifest digest changed"
            )
        manifest = json.loads(
            artifacts.resolve_ref(config.model_manifest_ref).read_text("utf-8")
        )
        if not isinstance(manifest, dict) or manifest.get("format") not in {
            CANDIDATE_FORMAT,
            PROMOTED_MODEL_FORMAT,
        }:
            raise StreamingInferenceContractError(
                "only Screph candidate or promoted-model manifests are supported"
            )
        promoted = manifest.get("format") == PROMOTED_MODEL_FORMAT
        model_id = str(
            (
                manifest.get("model_id")
                if promoted
                else manifest.get("run_id")
            )
            or ""
        ).strip()
        candidate_ref = (
            str(manifest.get("source_candidate_ref") or "").strip()
            if promoted
            else config.model_manifest_ref
        )
        candidate_digest = (
            str(manifest.get("source_candidate_digest") or "").strip()
            if promoted
            else config.model_manifest_digest
        )
        if not model_id or not candidate_ref or not candidate_digest:
            raise StreamingInferenceContractError(
                "image model manifest identity is incomplete"
            )
        bundle = load_candidate_runtime(
            artifacts,
            candidate_ref=candidate_ref,
            candidate_digest=candidate_digest,
            torch_module=torch,
        )
        if bundle.task_ref != str(manifest.get("task_ref") or ""):
            raise StreamingInferenceContractError(
                "image model task differs from its candidate runtime"
            )
        if promoted and (
            str(manifest.get("checkpoint_ref") or "")
            != str(bundle.candidate.get("checkpoint_ref") or "")
            or str(manifest.get("checkpoint_digest") or "")
            != str(bundle.candidate.get("checkpoint_digest") or "")
        ):
            raise StreamingInferenceContractError(
                "promoted model checkpoint identity changed"
            )
        if config.device == "cuda" and not torch.cuda.is_available():
            raise StreamingInferenceContractError(
                "CUDA was selected explicitly but is unavailable"
            )
        device = torch.device(config.device)
        model = build_candidate_model(
            bundle,
            torch_module=torch,
            torchvision=torchvision,
        )
        classification_transform = None
        if bundle.task_ref == CLASSIFICATION_TASK_REF:
            normalization = bundle.checkpoint.get("normalization")
            if not isinstance(normalization, Mapping):
                raise StreamingInferenceContractError(
                    "classifier normalization is missing"
                )
            mean = normalization.get("mean")
            std = normalization.get("std")
            if (
                not isinstance(mean, (tuple, list))
                or not isinstance(std, (tuple, list))
                or len(mean) != 3
                or len(std) != 3
            ):
                raise StreamingInferenceContractError(
                    "classifier normalization is invalid"
                )
            classification_transform = transforms.Compose(
                (
                    transforms.Resize((bundle.image_size, bundle.image_size)),
                    transforms.ToTensor(),
                    transforms.Normalize(
                        mean=tuple(float(value) for value in mean),
                        std=tuple(float(value) for value in std),
                    ),
                )
            )
        model = model.to(device)
        model.eval()
        return cls(
            config=config,
            model_id=model_id,
            task_ref=bundle.task_ref,
            class_ids=bundle.class_ids,
            class_names=bundle.class_names,
            model=model,
            torch_module=torch,
            device=device,
            classification_transform=classification_transform,
        )

    def infer(self, frame: SourceFrame) -> ModelFramePrediction:
        if self._closed:
            raise StreamingInferenceContractError("inference service is closed")
        if not isinstance(frame, SourceFrame):
            raise TypeError("frame must be a SourceFrame")
        if frame.pixel_format != "bgra8":
            raise StreamingInferenceContractError(
                "image-model runtime accepts exact bgra8 frames only"
            )
        if frame.stride != frame.width * 4:
            raise StreamingInferenceContractError(
                "image-model runtime requires compact bgra8 rows"
            )
        if len(frame.pixels) != frame.stride * frame.height:
            raise StreamingInferenceContractError(
                "frame byte length does not match its exact dimensions"
            )

        from PIL import Image
        from torchvision.transforms import functional as transform_functional

        image = Image.frombytes(
            "RGBA",
            (frame.width, frame.height),
            frame.pixels,
            "raw",
            "BGRA",
        ).convert("RGB")
        self._synchronize()
        started = perf_counter()
        with self._torch.inference_mode():
            if self._task_ref == CLASSIFICATION_TASK_REF:
                predictions = self._classify(image)
            elif self._task_ref in {DETECTION_TASK_REF, SEGMENTATION_TASK_REF}:
                tensor = transform_functional.pil_to_tensor(image).float().div(255.0)
                output = self._model([tensor.to(self._device)])[0]
                predictions = self._project_instances(output)
            else:
                raise StreamingInferenceContractError(
                    f"unsupported model task: {self._task_ref}"
                )
        self._synchronize()
        latency_ms = (perf_counter() - started) * 1000.0
        return ModelFramePrediction(
            frame_ref=frame.frame_ref,
            model_id=self._model_id,
            model_manifest_digest=self._config.model_manifest_digest,
            task_ref=self._task_ref,
            device=self.device,
            latency_ms=latency_ms,
            predictions=tuple(predictions),
            metadata={
                "preview_only": True,
                "confidence_threshold": self._config.confidence_threshold,
                "input_width": frame.width,
                "input_height": frame.height,
            },
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._model = None
        if self.device == "cuda":
            self._torch.cuda.empty_cache()

    def _classify(self, image) -> list[dict[str, object]]:
        if self._classification_transform is None:
            raise StreamingInferenceContractError(
                "classification preprocessing was not initialized"
            )
        logits = self._model(
            self._classification_transform(image).unsqueeze(0).to(self._device)
        )
        probabilities = logits.softmax(dim=1)[0].detach().cpu()
        values, indices = probabilities.topk(min(3, len(self._class_ids)))
        result: list[dict[str, object]] = []
        for rank, (value, index) in enumerate(
            zip(values.tolist(), indices.tolist(), strict=True),
            start=1,
        ):
            class_index = int(index)
            confidence = float(value)
            if not math.isfinite(confidence):
                raise StreamingInferenceContractError(
                    "classifier returned a non-finite confidence"
                )
            result.append(
                {
                    "rank": rank,
                    "class_id": self._class_ids[class_index],
                    "class_name": self._class_names[class_index],
                    "confidence": confidence,
                    "visible": confidence >= self._config.confidence_threshold,
                }
            )
        return result

    def _project_instances(self, output) -> list[dict[str, object]]:
        boxes = output["boxes"].detach().cpu().tolist()
        labels = output["labels"].detach().cpu().tolist()
        scores = output["scores"].detach().cpu().tolist()
        masks = (
            tuple(output["masks"])
            if self._task_ref == SEGMENTATION_TASK_REF
            else (None,) * len(boxes)
        )
        if not (len(boxes) == len(labels) == len(scores) == len(masks)):
            raise StreamingInferenceContractError(
                "model instance output lengths do not match"
            )
        minimum_score = max(
            MINIMUM_DETECTION_SCORE,
            self._config.confidence_threshold,
        )
        predictions: list[dict[str, object]] = []
        for box, label, score, mask in zip(
            boxes,
            labels,
            scores,
            masks,
            strict=True,
        ):
            confidence = float(score)
            if not math.isfinite(confidence):
                raise StreamingInferenceContractError(
                    "model returned a non-finite confidence"
                )
            if confidence < minimum_score:
                continue
            class_index = int(label) - 1
            if not 0 <= class_index < len(self._class_ids):
                raise StreamingInferenceContractError(
                    "model returned an unknown class index"
                )
            coordinates = tuple(float(value) for value in box)
            if len(coordinates) != 4 or not all(
                math.isfinite(value) for value in coordinates
            ):
                raise StreamingInferenceContractError(
                    "model returned an invalid bounding box"
                )
            prediction: dict[str, object] = {
                "class_id": self._class_ids[class_index],
                "class_name": self._class_names[class_index],
                "confidence": confidence,
                "bbox": {
                    "x": coordinates[0],
                    "y": coordinates[1],
                    "w": coordinates[2] - coordinates[0],
                    "h": coordinates[3] - coordinates[1],
                },
            }
            if mask is not None:
                mask_payload = _segmentation_mask_payload(self._torch, mask)
                if mask_payload is None:
                    continue
                prediction["mask"] = mask_payload
            predictions.append(prediction)
        return predictions

    def _synchronize(self) -> None:
        if self.device == "cuda":
            self._torch.cuda.synchronize(self._device)


def _segmentation_mask_payload(torch_module, mask) -> dict[str, object] | None:
    from learning_data import BinaryInstanceMask, encode_instance_mask_transport

    binary = (
        mask.detach()
        .cpu()
        .reshape(int(mask.shape[-2]), int(mask.shape[-1]))
        >= 0.5
    )
    foreground = binary.nonzero(as_tuple=False)
    if foreground.numel() == 0:
        return None
    y0 = int(foreground[:, 0].min().item())
    y1 = int(foreground[:, 0].max().item()) + 1
    x0 = int(foreground[:, 1].min().item())
    x1 = int(foreground[:, 1].max().item()) + 1
    crop = binary[y0:y1, x0:x1].reshape(-1)
    foreground_indices = crop.nonzero(as_tuple=False).reshape(-1).tolist()
    canonical = BinaryInstanceMask.from_foreground_indices(
        width=x1 - x0,
        height=y1 - y0,
        indices=(int(value) for value in foreground_indices),
    )
    return encode_instance_mask_transport(canonical, origin_x=x0, origin_y=y0)


__all__ = ["ImageModelInferenceService"]
