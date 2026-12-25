"""Experimental adjacent-frame mask propagation using shared OpenCV flow."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from learning_data import BinaryInstanceMask
from vision.cv_algorithms.dense_motion import (
    FARNEBACK_DENSE_FLOW_DEFAULTS,
    propagate_binary_mask_farneback,
)

MASK_PROPAGATION_MODEL_FORMAT = "screph.foundation-algorithm.v1"
MASK_PROPAGATION_MODEL_ID = "algorithm:opencv-farneback-mask-propagation-v1"
MASK_PROPAGATION_PROVIDER_REF = "opencv.farneback.mask-propagation.v1"
MASK_PROPAGATION_DOCUMENTATION_URL = (
    "https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html"
)
MASK_PROPAGATION_LICENSE_URL = "https://github.com/opencv/opencv/blob/4.x/LICENSE"
MASK_PROPAGATION_PARAMETERS = {
    **FARNEBACK_DENSE_FLOW_DEFAULTS,
    "consistency_alpha": 0.01,
    "consistency_beta": 0.5,
}
MINIMUM_PROPAGATION_STEP_CONFIDENCE = 0.35
MINIMUM_PROPAGATION_CHAIN_CONFIDENCE = 0.20


@dataclass(frozen=True, slots=True)
class MaskPropagationStepResult:
    mask: BinaryInstanceMask | None
    step_confidence: float
    forward_backward_consistency: float
    valid_mapping_ratio: float
    area_ratio: float
    source_area: int
    target_area: int
    latency_ms: float
    opencv_version: str
    lost_reason: str | None = None


def mask_propagation_model_manifest() -> dict[str, object]:
    return {
        "format": MASK_PROPAGATION_MODEL_FORMAT,
        "model_id": MASK_PROPAGATION_MODEL_ID,
        "display_name": "OpenCV Farneback · перенос маски по соседним кадрам",
        "provider_ref": MASK_PROPAGATION_PROVIDER_REF,
        "implementation": {
            "module": "vision.cv_algorithms.dense_motion",
            "algorithm": "farneback-backward-nearest-mask-remap",
            "parameters": dict(MASK_PROPAGATION_PARAMETERS),
            "confidence": (
                "forward_backward_consistency * valid_mapping_ratio * "
                "symmetric_area_retention"
            ),
            "minimum_step_confidence": MINIMUM_PROPAGATION_STEP_CONFIDENCE,
            "minimum_chain_confidence": MINIMUM_PROPAGATION_CHAIN_CONFIDENCE,
        },
        "upstream": {
            "project": "OpenCV",
            "documentation_url": MASK_PROPAGATION_DOCUMENTATION_URL,
            "license": "Apache-2.0",
            "license_url": MASK_PROPAGATION_LICENSE_URL,
        },
        "status": "experimental_baseline",
        "limitations": [
            "adjacent frames must have equal pixel dimensions",
            "large motion, occlusion and appearance changes can stop a track",
            "every produced mask remains a proposal until human review",
        ],
    }


def propagate_mask_step(
    source_image_path: str | Path,
    target_image_path: str | Path,
    source_mask: BinaryInstanceMask,
    *,
    parameters: Mapping[str, object] | None = None,
) -> MaskPropagationStepResult:
    if not isinstance(source_mask, BinaryInstanceMask):
        raise TypeError("source_mask must be BinaryInstanceMask")
    values = dict(MASK_PROPAGATION_PARAMETERS)
    if parameters is not None:
        if not isinstance(parameters, Mapping):
            raise TypeError("propagation parameters must be a mapping")
        if set(parameters) != set(MASK_PROPAGATION_PARAMETERS):
            raise ValueError(
                "propagation parameters must use the exact provider schema"
            )
        values.update(parameters)
    source = _read_gray_image(source_image_path)
    target = _read_gray_image(target_image_path)
    if source.shape != (source_mask.height, source_mask.width):
        raise ValueError("source mask dimensions do not match the source image")

    mask_array = np.unpackbits(
        np.frombuffer(source_mask.packed_bits, dtype=np.uint8),
        bitorder="little",
    )[: source_mask.width * source_mask.height].reshape(
        source_mask.height,
        source_mask.width,
    )
    started = perf_counter()
    propagated = propagate_binary_mask_farneback(
        source,
        target,
        mask_array,
        params={key: values[key] for key in FARNEBACK_DENSE_FLOW_DEFAULTS},
        consistency_alpha=float(values["consistency_alpha"]),
        consistency_beta=float(values["consistency_beta"]),
    )
    resolved_mask = None
    if propagated.mask is not None:
        indices = np.flatnonzero(propagated.mask.reshape(-1))
        resolved_mask = BinaryInstanceMask.from_foreground_indices(
            width=source_mask.width,
            height=source_mask.height,
            indices=(int(value) for value in indices),
        )
    return MaskPropagationStepResult(
        mask=resolved_mask,
        step_confidence=propagated.step_confidence,
        forward_backward_consistency=propagated.forward_backward_consistency,
        valid_mapping_ratio=propagated.valid_mapping_ratio,
        area_ratio=propagated.area_ratio,
        source_area=propagated.source_area,
        target_area=propagated.target_area,
        latency_ms=(perf_counter() - started) * 1000.0,
        opencv_version=str(cv2.__version__),
        lost_reason=propagated.lost_reason,
    )


def _read_gray_image(path: str | Path) -> np.ndarray:
    resolved = Path(path).resolve(strict=True)
    encoded = np.frombuffer(resolved.read_bytes(), dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
    if image is None or image.ndim != 2 or image.size == 0:
        raise ValueError(f"cannot decode propagation frame: {resolved}")
    return image


__all__ = [
    "MASK_PROPAGATION_DOCUMENTATION_URL",
    "MASK_PROPAGATION_LICENSE_URL",
    "MASK_PROPAGATION_MODEL_FORMAT",
    "MASK_PROPAGATION_MODEL_ID",
    "MASK_PROPAGATION_PARAMETERS",
    "MASK_PROPAGATION_PROVIDER_REF",
    "MINIMUM_PROPAGATION_CHAIN_CONFIDENCE",
    "MINIMUM_PROPAGATION_STEP_CONFIDENCE",
    "MaskPropagationStepResult",
    "mask_propagation_model_manifest",
    "propagate_mask_step",
]
