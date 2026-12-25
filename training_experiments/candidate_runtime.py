"""Shared trusted loader for Screph-produced image-model candidates."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from project_core import ArtifactStore
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.model_checkpoint_contract import (
    CANDIDATE_FORMAT,
    CLASSIFICATION_CHECKPOINT_FORMAT,
    CLASSIFICATION_TASK_REF,
    DETECTION_CHECKPOINT_FORMAT,
    DETECTION_TASK_REF,
    SEGMENTATION_CHECKPOINT_FORMAT,
    SEGMENTATION_TASK_REF,
    ULTRALYTICS_DETECTION_CHECKPOINT_FORMAT,
    ULTRALYTICS_SEGMENTATION_CHECKPOINT_FORMAT,
    checkpoint_format_for,
)
from training_experiments.model_catalog import (
    TORCHVISION_BACKEND_REF,
    ULTRALYTICS_BACKEND_REF,
    training_model_definition,
    validate_training_model_image_size,
)
from training_experiments.training_output_verification import (
    TrainingOutputVerificationError,
    require_candidate_output_verification,
)
from training_experiments.training_model_assets import require_ultralytics_version

MINIMUM_DETECTION_SCORE = 0.05


class CandidateRuntimeError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CandidateRuntimeBundle:
    candidate_ref: str
    candidate_digest: str
    candidate: dict[str, object]
    checkpoint: dict[str, object]
    task_ref: str
    backend_ref: str
    backend_version: str
    architecture: str
    class_ids: tuple[str, ...]
    class_names: tuple[str, ...]
    image_size: int


def load_candidate_runtime(
    artifacts: ArtifactStore,
    *,
    candidate_ref: str,
    candidate_digest: str,
    torch_module,
) -> CandidateRuntimeBundle:
    """Load only a digest-bound Screph candidate and its weights-only checkpoint."""

    if artifacts.current_digest(candidate_ref) != candidate_digest:
        raise CandidateRuntimeError("Candidate manifest digest changed")
    candidate = artifacts.load_json(candidate_ref)
    if not isinstance(candidate, dict) or candidate.get("format") != CANDIDATE_FORMAT:
        raise CandidateRuntimeError("Candidate manifest format is unsupported")
    task_ref = str(candidate.get("task_ref") or "")
    architecture = str(candidate.get("architecture") or "")
    backend_ref = str(candidate.get("backend_ref") or "")
    backend_version = str(candidate.get("backend_version") or "")
    try:
        expected_format = checkpoint_format_for(task_ref, backend_ref)
    except ValueError as error:
        raise CandidateRuntimeError("Candidate task/backend is unsupported")
    try:
        model_definition = training_model_definition(task_ref, architecture)
    except ValueError as error:
        raise CandidateRuntimeError(str(error)) from error
    if model_definition.backend_ref != backend_ref or not backend_version:
        raise CandidateRuntimeError("Candidate backend does not match its model")
    class_ids = candidate.get("class_ids")
    class_names = candidate.get("class_names")
    if (
        not architecture
        or not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
        or any(type(value) is not str or not value for value in class_ids)
        or any(type(value) is not str or not value for value in class_names)
    ):
        raise CandidateRuntimeError("Candidate model mapping is invalid")
    recipe = candidate.get("recipe")
    if not isinstance(recipe, Mapping):
        raise CandidateRuntimeError("Candidate recipe is missing")
    try:
        TrainingExecutionEvidence.from_document(candidate.get("execution"))
    except (TypeError, ValueError) as error:
        raise CandidateRuntimeError(
            "Candidate execution evidence is invalid"
        ) from error
    image_size = int(recipe.get("image_size") or 0)
    try:
        validate_training_model_image_size(task_ref, architecture, image_size)
    except ValueError as error:
        raise CandidateRuntimeError("Candidate image size is invalid") from error
    try:
        require_candidate_output_verification(artifacts, candidate)
    except TrainingOutputVerificationError as error:
        raise CandidateRuntimeError(str(error)) from error

    checkpoint_ref = str(candidate.get("checkpoint_ref") or "")
    checkpoint_digest = str(candidate.get("checkpoint_digest") or "")
    if artifacts.current_digest(checkpoint_ref) != checkpoint_digest:
        raise CandidateRuntimeError("Candidate checkpoint digest changed")
    checkpoint = torch_module.load(
        artifacts.resolve_ref(checkpoint_ref),
        map_location="cpu",
        weights_only=True,
    )
    if (
        not isinstance(checkpoint, dict)
        or checkpoint.get("format") != expected_format
        or checkpoint.get("architecture") != architecture
        or checkpoint.get("backend_ref") != backend_ref
        or checkpoint.get("backend_version") != backend_version
        or checkpoint.get("class_ids") != class_ids
        or checkpoint.get("class_names") != class_names
        or int(checkpoint.get("image_size") or 0) != image_size
        or checkpoint.get("experiment_spec_ref") != candidate.get("experiment_spec_ref")
        or checkpoint.get("experiment_spec_digest")
        != candidate.get("experiment_spec_digest")
        or not isinstance(checkpoint.get("state_dict"), Mapping)
    ):
        raise CandidateRuntimeError(
            "Candidate checkpoint does not match its immutable manifest"
        )
    return CandidateRuntimeBundle(
        candidate_ref=candidate_ref,
        candidate_digest=candidate_digest,
        candidate=candidate,
        checkpoint=checkpoint,
        task_ref=task_ref,
        backend_ref=backend_ref,
        backend_version=backend_version,
        architecture=architecture,
        class_ids=tuple(class_ids),
        class_names=tuple(class_names),
        image_size=image_size,
    )


def build_candidate_model(bundle: CandidateRuntimeBundle, *, torch_module, torchvision):
    """Build the exact recorded backend without network or executable checkpoints."""

    if not isinstance(bundle, CandidateRuntimeBundle):
        raise TypeError("bundle must be CandidateRuntimeBundle")
    if bundle.backend_ref == ULTRALYTICS_BACKEND_REF:
        if bundle.task_ref not in {DETECTION_TASK_REF, SEGMENTATION_TASK_REF}:
            raise CandidateRuntimeError("Ultralytics task is unsupported")
        import ultralytics
        from ultralytics.nn.tasks import (
            DetectionModel,
            RTDETRDetectionModel,
            SegmentationModel,
        )
        from ultralytics.utils import ops

        try:
            require_ultralytics_version(ultralytics)
        except RuntimeError as error:
            raise CandidateRuntimeError(str(error)) from error
        model_yaml = bundle.checkpoint.get("model_yaml")
        if not isinstance(model_yaml, Mapping):
            raise CandidateRuntimeError("Ultralytics architecture metadata is missing")
        if bundle.task_ref == SEGMENTATION_TASK_REF:
            factory = SegmentationModel
        elif bundle.architecture == "rtdetr-l":
            factory = RTDETRDetectionModel
        else:
            factory = DetectionModel
        backend_model = factory(
            cfg=dict(model_yaml),
            ch=3,
            nc=len(bundle.class_ids),
            verbose=False,
        )
        backend_model.load_state_dict(bundle.checkpoint["state_dict"], strict=True)

        class UltralyticsRuntime(torch_module.nn.Module):
            def __init__(self):
                super().__init__()
                self.model = backend_model

            def _prepare(self, images, *, stretch: bool):
                if not isinstance(images, (list, tuple)) or not images:
                    raise CandidateRuntimeError(
                        "Ultralytics model expects a non-empty image list"
                    )
                prepared = []
                shapes = []
                for image in images:
                    if image.ndim != 3 or image.shape[0] != 3:
                        raise CandidateRuntimeError(
                            "Ultralytics input tensor must be CHW RGB"
                        )
                    height, width = int(image.shape[1]), int(image.shape[2])
                    shapes.append((height, width))
                    if stretch:
                        prepared.append(
                            torch_module.nn.functional.interpolate(
                                image.unsqueeze(0),
                                size=(bundle.image_size, bundle.image_size),
                                mode="bilinear",
                                align_corners=False,
                            )[0]
                        )
                        continue
                    gain = min(
                        bundle.image_size / height,
                        bundle.image_size / width,
                    )
                    resized_height = round(height * gain)
                    resized_width = round(width * gain)
                    resized = torch_module.nn.functional.interpolate(
                        image.unsqueeze(0),
                        size=(resized_height, resized_width),
                        mode="bilinear",
                        align_corners=False,
                    )[0]
                    pad_width = bundle.image_size - resized_width
                    pad_height = bundle.image_size - resized_height
                    left = round(pad_width / 2 - 0.1)
                    right = pad_width - left
                    top = round(pad_height / 2 - 0.1)
                    bottom = pad_height - top
                    prepared.append(
                        torch_module.nn.functional.pad(
                            resized,
                            (left, right, top, bottom),
                            value=114.0 / 255.0,
                        )
                    )
                return torch_module.stack(prepared), shapes

            def forward(self, images):
                stretch = bundle.architecture == "rtdetr-l"
                batch, shapes = self._prepare(images, stretch=stretch)
                raw = self.model(batch)
                prediction = raw[0] if isinstance(raw, (tuple, list)) else raw
                if bundle.architecture == "rtdetr-l":
                    outputs = []
                    for item, original_shape in zip(
                        prediction,
                        shapes,
                        strict=True,
                    ):
                        boxes, class_scores = item.split(
                            (4, item.shape[-1] - 4),
                            dim=-1,
                        )
                        boxes = ops.xywh2xyxy(boxes)
                        scores, labels = class_scores.max(-1)
                        keep = scores >= MINIMUM_DETECTION_SCORE
                        boxes = boxes[keep]
                        scores = scores[keep]
                        labels = labels[keep]
                        order = scores.argsort(descending=True)[:100]
                        boxes = boxes[order]
                        scores = scores[order]
                        labels = labels[order]
                        boxes[:, [0, 2]] *= original_shape[1]
                        boxes[:, [1, 3]] *= original_shape[0]
                        outputs.append(
                            {
                                "boxes": boxes,
                                "scores": scores,
                                "labels": labels.to(torch_module.int64) + 1,
                            }
                        )
                    return outputs
                detections = ops.non_max_suppression(
                    prediction,
                    conf_thres=MINIMUM_DETECTION_SCORE,
                    iou_thres=0.7,
                    max_det=100,
                    nc=len(bundle.class_ids),
                )
                outputs = []
                protos = None
                if bundle.task_ref == SEGMENTATION_TASK_REF:
                    protos = raw[1][-1] if isinstance(raw[1], tuple) else raw[1]
                for index, (detection, original_shape) in enumerate(
                    zip(detections, shapes, strict=True)
                ):
                    if len(detection):
                        detection[:, :4] = ops.scale_boxes(
                            batch.shape[2:],
                            detection[:, :4],
                            original_shape,
                        )
                    output = {
                        "boxes": detection[:, :4],
                        "scores": detection[:, 4],
                        "labels": detection[:, 5].to(torch_module.int64) + 1,
                    }
                    if protos is not None:
                        if len(detection):
                            masks = ops.process_mask_native(
                                protos[index],
                                detection[:, 6:],
                                detection[:, :4],
                                original_shape,
                            )
                        else:
                            masks = torch_module.zeros(
                                (0, original_shape[0], original_shape[1]),
                                device=detection.device,
                            )
                        output["masks"] = masks[:, None]
                    outputs.append(output)
                return outputs

        return UltralyticsRuntime()
    if bundle.backend_ref != TORCHVISION_BACKEND_REF:
        raise CandidateRuntimeError("Candidate backend is unsupported")
    needs_one_based_detection_adapter = False
    if bundle.task_ref == CLASSIFICATION_TASK_REF:
        from training_experiments.classification_worker import _build_model

        model, _filename, _digest = _build_model(
            torch_module,
            torchvision.models,
            bundle.architecture,
            len(bundle.class_ids),
            False,
        )
    elif bundle.task_ref == DETECTION_TASK_REF:
        from torchvision.models.detection.faster_rcnn import FastRCNNPredictor

        from training_experiments.detection_worker import _build_model

        model, _filename, _digest = _build_model(
            torch_module,
            torchvision.models.detection,
            FastRCNNPredictor,
            architecture=bundle.architecture,
            class_count=len(bundle.class_ids),
            pretrained=False,
            image_size=bundle.image_size,
        )
        from training_experiments.detection_worker import (
            _configure_inference_threshold,
            _externalize_detection_output,
        )

        _configure_inference_threshold(
            model,
            bundle.architecture,
            MINIMUM_DETECTION_SCORE,
        )
        needs_one_based_detection_adapter = bundle.architecture in {
            "retinanet_resnet50_fpn_v2",
            "fcos_resnet50_fpn",
        }
    elif bundle.task_ref == SEGMENTATION_TASK_REF:
        from torchvision.models.detection.faster_rcnn import FastRCNNPredictor
        from torchvision.models.detection.mask_rcnn import MaskRCNNPredictor

        from training_experiments.segmentation_worker import _build_model

        model, _filename, _digest = _build_model(
            torch_module,
            torchvision.models.detection,
            FastRCNNPredictor,
            MaskRCNNPredictor,
            architecture=bundle.architecture,
            class_count=len(bundle.class_ids),
            pretrained=False,
            image_size=bundle.image_size,
        )
        model.roi_heads.score_thresh = MINIMUM_DETECTION_SCORE
    else:
        raise CandidateRuntimeError("Candidate task is unsupported")
    model.load_state_dict(bundle.checkpoint["state_dict"])
    if needs_one_based_detection_adapter:
        backend_model = model

        class OneBasedDetectionRuntime(torch_module.nn.Module):
            def __init__(self):
                super().__init__()
                self.model = backend_model

            def forward(self, images):
                return [
                    _externalize_detection_output(output, bundle.architecture)
                    for output in self.model(images)
                ]

        model = OneBasedDetectionRuntime()
    return model


__all__ = [
    "CANDIDATE_FORMAT",
    "CLASSIFICATION_CHECKPOINT_FORMAT",
    "CLASSIFICATION_TASK_REF",
    "CandidateRuntimeBundle",
    "CandidateRuntimeError",
    "DETECTION_CHECKPOINT_FORMAT",
    "DETECTION_TASK_REF",
    "MINIMUM_DETECTION_SCORE",
    "SEGMENTATION_CHECKPOINT_FORMAT",
    "SEGMENTATION_TASK_REF",
    "ULTRALYTICS_DETECTION_CHECKPOINT_FORMAT",
    "ULTRALYTICS_SEGMENTATION_CHECKPOINT_FORMAT",
    "build_candidate_model",
    "load_candidate_runtime",
]
