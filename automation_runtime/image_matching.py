"""Passive image matching for generated programs through the public runtime.

The CV algorithm remains owned by vision. This facade accepts supplied pixels;
it does not acquire frames, resolve live targets or generate input events.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np


def _image(value: np.ndarray, name: str) -> None:
    if not isinstance(value, np.ndarray) or value.dtype != np.uint8:
        raise TypeError(f"{name} must be a uint8 numpy array")
    if (value.size == 0 or value.ndim not in (2, 3)
            or (value.ndim == 3 and value.shape[2] != 3)):
        raise ValueError(f"{name} must be a nonempty grayscale or BGR image")


def _fraction(value: float, name: str) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise TypeError(f"{name} must be a finite number in [0, 1]")
    number = float(value)
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise ValueError(f"{name} must be a finite number in [0, 1]")
    return number


def match_template_image(
    image: np.ndarray,
    template: np.ndarray,
    *,
    threshold: float = .92,
    top_k: int = 20,
    nms_iou: float = .25,
) -> dict[str, Any]:
    """Match an exact-scale template in supplied uint8 BGR/grayscale pixels.

    Returns ``{'matches': [{'rect': [x, y, width, height], 'score': float}],
    'best_score': float}``. Rectangles are local to the supplied image, in
    pixels. At most ``top_k`` matches are returned. Callers checking uniqueness
    must request at least two; they own source/desktop projection authority.

    Invalid images/parameters raise TypeError or ValueError. No resizing,
    capture, target binding, UI, backend selection or input is performed.
    """
    _image(image, "image")
    _image(template, "template")
    threshold = _fraction(threshold, "threshold")
    nms_iou = _fraction(nms_iou, "nms_iou")
    if isinstance(top_k, (bool, np.bool_)) or not isinstance(top_k, (int, np.integer)):
        raise TypeError("top_k must be an integer in [1, 500]")
    if not 1 <= top_k <= 500:
        raise ValueError("top_k must be an integer in [1, 500]")

    from vision.cv_algorithms.gui_features import template_match

    detections, _mask, metrics = template_match(
        image, template, method="ccoeff_normed", threshold=threshold,
        scale_min=1.0, scale_max=1.0, scale_steps=1, use_edges=False,
        top_k=int(top_k), nms_iou=nms_iou,
    )
    matches = []
    for detection in detections:
        x1, y1, x2, y2 = (int(value) for value in detection["bbox"])
        matches.append({"rect": [x1, y1, x2-x1, y2-y1], "score": float(detection["score"])})
    return {"matches": matches, "best_score": float(metrics["best_score"])}
