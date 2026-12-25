"""Shared dense-motion primitives backed by OpenCV Farneback flow."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math

import cv2
import numpy as np

FARNEBACK_DENSE_FLOW_DEFAULTS = {
    "pyr_scale": 0.5,
    "levels": 3,
    "window_size": 15,
    "iterations": 3,
    "poly_n": 5,
    "poly_sigma": 1.2,
}


@dataclass(frozen=True, slots=True)
class FarnebackMaskPropagation:
    """One adjacent-frame mask projection and its inspectable quality signals."""

    mask: np.ndarray | None
    step_confidence: float
    forward_backward_consistency: float
    valid_mapping_ratio: float
    area_ratio: float
    source_area: int
    target_area: int
    lost_reason: str | None = None


def compute_farneback_dense_flow(
    previous_gray: object,
    current_gray: object,
    params: Mapping[str, object] | None = None,
) -> np.ndarray:
    """Compute dense displacement from ``previous_gray`` to ``current_gray``."""

    previous = _gray_array(previous_gray)
    current = _gray_array(current_gray)
    if previous.shape != current.shape:
        raise ValueError("Farneback grayscale frames must have matching shapes.")
    values = dict(FARNEBACK_DENSE_FLOW_DEFAULTS)
    if params is not None:
        if not isinstance(params, Mapping):
            raise TypeError("Farneback parameters must be a mapping.")
        values.update(params)
    return cv2.calcOpticalFlowFarneback(
        previous,
        current,
        None,
        float(values["pyr_scale"]),
        int(values["levels"]),
        int(values["window_size"]),
        int(values["iterations"]),
        int(values["poly_n"]),
        float(values["poly_sigma"]),
        0,
    )


def propagate_binary_mask_farneback(
    source_gray: object,
    target_gray: object,
    source_mask: object,
    *,
    params: Mapping[str, object] | None = None,
    consistency_alpha: float = 0.01,
    consistency_beta: float = 0.5,
) -> FarnebackMaskPropagation:
    """Project a binary mask to one adjacent frame using backward remapping.

    Confidence is the product of three visible diagnostics: valid donor-pixel
    coverage, forward/backward flow consistency, and symmetric area retention.
    The caller decides whether that confidence is sufficient to continue a
    longer track.
    """

    source = _gray_array(source_gray)
    target = _gray_array(target_gray)
    if source.shape != target.shape:
        raise ValueError("Mask propagation requires equal source and target sizes.")
    mask = np.asarray(source_mask)
    if mask.ndim != 2 or mask.shape != source.shape:
        raise ValueError("Source mask must match the source frame.")
    mask = mask.astype(np.uint8, copy=False)
    mask = np.where(mask > 0, 1, 0).astype(np.uint8, copy=False)
    source_area = int(mask.sum())
    if source_area == 0:
        raise ValueError("Source mask must not be empty.")
    if not math.isfinite(float(consistency_alpha)) or consistency_alpha < 0:
        raise ValueError("consistency_alpha must be finite and non-negative.")
    if not math.isfinite(float(consistency_beta)) or consistency_beta < 0:
        raise ValueError("consistency_beta must be finite and non-negative.")

    forward = compute_farneback_dense_flow(source, target, params)
    backward = compute_farneback_dense_flow(target, source, params)
    height, width = source.shape
    grid_x, grid_y = np.meshgrid(
        np.arange(width, dtype=np.float32),
        np.arange(height, dtype=np.float32),
    )
    source_x = grid_x + backward[..., 0]
    source_y = grid_y + backward[..., 1]
    warped = cv2.remap(
        mask,
        source_x,
        source_y,
        interpolation=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    warped = warped > 0
    target_area = int(warped.sum())
    if target_area == 0:
        return FarnebackMaskPropagation(
            mask=None,
            step_confidence=0.0,
            forward_backward_consistency=0.0,
            valid_mapping_ratio=0.0,
            area_ratio=0.0,
            source_area=source_area,
            target_area=0,
            lost_reason="empty_warped_mask",
        )

    valid_mapping = (
        (source_x >= 0.0)
        & (source_x <= width - 1)
        & (source_y >= 0.0)
        & (source_y <= height - 1)
    )
    evaluated = warped
    valid_count = int(np.count_nonzero(evaluated & valid_mapping))
    valid_ratio = float(valid_count / target_area)

    sampled_forward_x = cv2.remap(
        forward[..., 0],
        source_x,
        source_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    sampled_forward_y = cv2.remap(
        forward[..., 1],
        source_x,
        source_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    sampled_forward = np.stack((sampled_forward_x, sampled_forward_y), axis=-1)
    round_trip_error = np.linalg.norm(backward + sampled_forward, axis=-1)
    tolerance = float(consistency_beta) + float(consistency_alpha) * (
        np.linalg.norm(backward, axis=-1) + np.linalg.norm(sampled_forward, axis=-1)
    )
    consistent = valid_mapping & (round_trip_error <= tolerance)
    consistency = float(
        np.count_nonzero(evaluated & consistent) / valid_count if valid_count else 0.0
    )
    area_ratio = float(target_area / source_area)
    area_retention = min(area_ratio, 1.0 / area_ratio)
    confidence = min(
        1.0,
        max(0.0, valid_ratio * consistency * area_retention),
    )
    return FarnebackMaskPropagation(
        mask=warped,
        step_confidence=confidence,
        forward_backward_consistency=consistency,
        valid_mapping_ratio=valid_ratio,
        area_ratio=area_ratio,
        source_area=source_area,
        target_area=target_area,
    )


def _gray_array(value: object) -> np.ndarray:
    array = np.asarray(value)
    if array.ndim != 2:
        raise ValueError("Farneback dense flow requires 2D grayscale frames.")
    if array.size == 0:
        raise ValueError("Farneback grayscale frames must not be empty.")
    if not np.issubdtype(array.dtype, np.number):
        raise TypeError("Farneback grayscale frames must be numeric.")
    return array


__all__ = [
    "FARNEBACK_DENSE_FLOW_DEFAULTS",
    "FarnebackMaskPropagation",
    "compute_farneback_dense_flow",
    "propagate_binary_mask_farneback",
]
