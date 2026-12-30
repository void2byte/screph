"""Bounded deterministic visible-gap proposal, with no semantic welding claim."""
from __future__ import annotations

import cv2
import numpy as np

from .model import Candidate, Parameters, Review, Source, validate_image, validate_roi


def extract(image: np.ndarray, source: Source, roi: tuple[int, int, int, int],
            params: Parameters, checkpoint=lambda: None) -> Review:
    validate_image(image)
    if image.shape[:2] != (source.height, source.width):
        raise ValueError("Source image shape changed")
    params.validate()
    validate_roi(source, roi)
    checkpoint()
    x, y, w, h = roi
    crop = image[y:y + h, x:x + w]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    # A dark strip must have two opposing boundaries and plate material on both sides.
    # Median projections deliberately reject tilted/curved/interrupted geometry.
    candidates = []
    overflow = False
    for axis, matrix in (("vertical", gray), ("horizontal", gray.T)):
        checkpoint()
        profile = np.median(matrix, axis=0).astype(np.float32)
        delta = np.diff(profile)
        starts = np.flatnonzero(delta <= -params.contrast)
        ends = np.flatnonzero(delta >= params.contrast)
        for start in starts:
            checkpoint()
            eligible = ends[(ends > start) & (ends - start >= params.min_gap) &
                            (ends - start <= params.max_gap)]
            # Pair only the first rising edge: nesting a later edge would invent a gap.
            if not len(eligible) or start < 2:
                continue
            end = int(eligible[0])
            if end + 3 >= matrix.shape[1]:
                continue
            inside = np.mean(matrix[:, start + 1:end + 1], axis=1)
            left = np.mean(matrix[:, max(0, start - 2):start + 1], axis=1)
            right = np.mean(matrix[:, end + 1:end + 4], axis=1)
            supported = (left - inside >= params.contrast) & (right - inside >= params.contrast)
            support = float(supported.mean())
            if support < params.support:
                continue
            # Preserve observed extent; never bridge a break greater than 10% of length.
            indices = np.flatnonzero(supported)
            if len(indices) < 8 or np.max(np.diff(indices), initial=1) > max(2, len(matrix) * .1):
                continue
            if len(candidates) >= 32:
                overflow = True
                break
            middle = (float(start) + end + 1) / 2
            a, b = float(indices[0]), float(indices[-1])
            points = ((x + middle, y + a), (x + middle, y + b)) if axis == "vertical" else (
                (x + a, y + middle), (x + b, y + middle))
            candidates.append(Candidate(f"gap-{len(candidates) + 1}", source.point(*points[0]),
                                        source.point(*points[1]), float(end - start), support))
    checkpoint()
    if overflow:
        # Dense textures are beyond this proposal method; do not display a truncated certainty.
        return Review(source, roi, params, (), "ambiguous")
    outcome = "empty" if not candidates else "found" if len(candidates) == 1 else "ambiguous"
    return Review(source, roi, params, tuple(candidates), outcome)
