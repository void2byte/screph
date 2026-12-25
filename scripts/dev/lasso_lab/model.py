"""Bounded algorithms for the standalone magnetic-lasso experiment.

Coordinates are pixels of the displayed, unscaled RGBA image. This module
does not publish Selector drafts or mutate project state.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
import math

import cv2
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage

from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
    MagneticLassoBudget,
    MagneticLassoOptions,
    MagneticLassoPathUnavailable,
    MagneticLassoSession,
)


MAX_SIDE = 768
MAX_TRACE = 1500
MODES = ("baseline", "opencv", "corridor", "ribbon")


@dataclass(frozen=True)
class Options:
    mode: str = "corridor"
    radius: int = 18
    contrast: int = 20
    frequency: int = 57
    attraction: float = 3.0
    proximity: float = 0.8
    smoothness: float = 1.0
    anchor_gap: int = 48

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError("Unknown mode")
        for name, low, high in (
            ("radius", 2, 48), ("contrast", 1, 100),
            ("frequency", 0, 100), ("attraction", 0, 10),
            ("proximity", 0, 5), ("smoothness", 0, 8),
            ("anchor_gap", 12, 160),
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name} outside {low}..{high}")


@dataclass(frozen=True)
class Result:
    points: np.ndarray
    elapsed_ms: float
    mean_deviation: float
    max_deviation: float
    detail: str


def intelligent_scissors_available() -> bool:
    return hasattr(getattr(cv2, "segmentation", None), "IntelligentScissorsMB")


def _validate(image: np.ndarray, trace: np.ndarray) -> np.ndarray:
    if (image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 4
            or min(image.shape[:2]) < 1 or max(image.shape[:2]) > MAX_SIDE):
        raise ValueError("Expected RGBA uint8 image, max side 768 px")
    points = np.asarray(trace, dtype=np.float64)
    if (points.ndim != 2 or points.shape[1] != 2 or not 2 <= len(points) <= MAX_TRACE
            or not np.isfinite(points).all()):
        raise ValueError("Trace needs 2..1500 finite points")
    if (np.any(points < 0) or np.any(points[:, 0] >= image.shape[1])
            or np.any(points[:, 1] >= image.shape[0])):
        raise ValueError("Trace outside image")
    return points


def _resample(points: np.ndarray, spacing: float = 4.0) -> np.ndarray:
    result = [points[0]]
    for first, second in zip(points[:-1], points[1:]):
        count = max(1, int(math.ceil(float(np.linalg.norm(second - first)) / spacing)))
        result.extend(first + (second - first) * (i / count) for i in range(1, count + 1))
        if len(result) > 5000:
            raise ValueError("Trace is too long")
    return np.asarray(result)


def _anchors(points: np.ndarray, gap: float) -> np.ndarray:
    """Retain user direction while limiting expensive live-wire map rebuilds."""
    selected = [points[0]]
    travelled = 0.0
    for first, second in zip(points[:-1], points[1:]):
        travelled += float(np.linalg.norm(second - first))
        if travelled >= gap:
            selected.append(second)
            travelled = 0.0
    if not np.array_equal(selected[-1], points[-1]):
        selected.append(points[-1])
    return np.asarray(selected)


def _edge_map(image: np.ndarray) -> np.ndarray:
    # Preserve chromatic and alpha boundaries, including equal-luminance colours.
    rgb = image[:, :, :3].astype(np.float32) * (image[:, :, 3:4] / 255.0)
    channels = np.concatenate((rgb, image[:, :, 3:4].astype(np.float32)), axis=2).astype(np.float32)
    strength = np.zeros(image.shape[:2], dtype=np.float32)
    for channel in cv2.split(channels):
        gx = cv2.Sobel(channel, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(channel, cv2.CV_32F, 0, 1, ksize=3)
        np.maximum(strength, cv2.magnitude(gx, gy), out=strength)
    return np.clip(strength / 4.0, 0, 255) / 255.0


def _ribbon_path(image: np.ndarray, trace: np.ndarray, options: Options) -> np.ndarray:
    """Dynamic programming over normal sections of the pointer trace.

    Corridor uses a strict narrow section and strong cursor-distance penalty;
    ribbon permits wider movement but rewards a continuous nearby edge.
    """
    samples = _resample(trace)
    h, w = image.shape[:2]
    radius = options.radius
    offsets = np.arange(-radius, radius + 1, 2, dtype=np.float32)
    edge = _edge_map(image)
    positions = []
    normals = []
    for index, point in enumerate(samples):
        before = samples[max(0, index - 1)]
        after = samples[min(len(samples) - 1, index + 1)]
        tangent = after - before
        length = float(np.linalg.norm(tangent))
        normal = np.array([-tangent[1], tangent[0]]) / max(length, 1e-6)
        if length < 1e-6:
            normal = np.array([0.0, 1.0])
        normals.append(normal)
        positions.append(np.rint(point + offsets[:, None] * normal).astype(np.int32))
    positions = np.stack(positions)
    positions[:, :, 0] = np.clip(positions[:, :, 0], 0, w - 1)
    positions[:, :, 1] = np.clip(positions[:, :, 1], 0, h - 1)
    strengths = edge[positions[:, :, 1], positions[:, :, 0]]
    floor = options.contrast / 100.0
    strengths = np.where(strengths >= floor, strengths, 0.0)
    # The penalty for straying from the cursor is deliberately much larger in
    # corridor mode. Ribbon keeps a soft tether and penalizes jumps between
    # sections, allowing one continuous boundary to win over isolated edges.
    narrow = options.mode == "corridor"
    deviation_cost = (offsets / radius) ** 2 * options.proximity * (4.0 if narrow else 0.7)
    unary = deviation_cost[None, :] - options.attraction * strengths
    if narrow:
        unary += np.where(np.abs(offsets)[None, :] > radius * 0.65, 1000.0, 0.0)
    count = len(offsets)
    parents = np.empty((len(samples), count), dtype=np.int16)
    scores = unary[0].copy()
    for index in range(1, len(samples)):
        previous = positions[index - 1].astype(np.float32)
        current = positions[index].astype(np.float32)
        jump = np.linalg.norm(current[:, None, :] - previous[None, :, :], axis=2)
        transition = scores[None, :] + options.smoothness * jump / 4.0
        parents[index] = np.argmin(transition, axis=1)
        scores = unary[index] + transition[np.arange(count), parents[index]]
    selected = np.empty(len(samples), dtype=np.int16)
    selected[-1] = int(np.argmin(scores))
    for index in range(len(samples) - 1, 0, -1):
        selected[index - 1] = parents[index, selected[index]]
    path = positions[np.arange(len(samples)), selected].astype(np.float64)
    return path[np.r_[True, np.any(np.diff(path, axis=0) != 0, axis=1)]]


def _qimage(image: np.ndarray) -> QImage:
    h, w = image.shape[:2]
    return QImage(image.data, w, h, image.strides[0], QImage.Format.Format_RGBA8888).copy()


def _baseline(image: np.ndarray, trace: np.ndarray, options: Options) -> np.ndarray:
    session = MagneticLassoSession.begin(
        _qimage(image), QPointF(*trace[0]),
        MagneticLassoOptions(width=options.radius, contrast=options.contrast,
                             frequency=options.frequency),
        budget=MagneticLassoBudget(max_search_ms=200.0),
    )
    for point in _anchors(trace, gap=12.0)[1:]:
        session.update_preview(QPointF(*point))
        if session.last_unavailable is not None:
            raise MagneticLassoPathUnavailable(session.last_unavailable)
    return np.asarray([[point.x(), point.y()] for point in session.points()], dtype=np.float64)


def _opencv(image: np.ndarray, trace: np.ndarray, options: Options) -> np.ndarray:
    if not intelligent_scissors_available():
        raise RuntimeError("OpenCV IntelligentScissorsMB is unavailable")
    scissors = cv2.segmentation.IntelligentScissorsMB()
    # OpenCV only accepts 1 or 3 channels. Alpha is composited on white here.
    alpha = image[:, :, 3:4].astype(np.float32) / 255.0
    rgb = np.clip(image[:, :, :3] * alpha + 255.0 * (1.0 - alpha), 0, 255).astype(np.uint8)
    scissors.applyImage(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    samples = _anchors(trace, gap=float(options.anchor_gap))
    result = []
    start = tuple(np.rint(samples[0]).astype(int))
    for target_float in samples[1:]:
        target = tuple(np.rint(target_float).astype(int))
        if start == target:
            continue
        scissors.buildMap(start)
        segment = np.asarray(scissors.getContour(target), dtype=np.float64).reshape(-1, 2)
        if len(segment) and np.linalg.norm(segment[0] - start) > np.linalg.norm(segment[-1] - start):
            segment = segment[::-1]
        if len(result) and len(segment):
            segment = segment[1:]
        result.extend(segment)
        start = target
    return np.asarray(result, dtype=np.float64).reshape(-1, 2)


def compute(image: np.ndarray, trace: np.ndarray, options: Options) -> Result:
    trace = _validate(image, trace)
    started = perf_counter()
    if options.mode == "baseline":
        path = _baseline(image, trace, options)
        detail = "Screph MagneticLassoSession; width, contrast, frequency"
    elif options.mode == "opencv":
        path = _opencv(image, trace, options)
        detail = "OpenCV IntelligentScissorsMB; anchor gap only; alpha on white"
    else:
        path = _ribbon_path(image, trace, options)
        detail = ("Trace corridor: strict radius, edge attraction, proximity, smoothness"
                  if options.mode == "corridor" else
                  "Elastic ribbon: soft tether, edge attraction, continuity")
    if len(path) == 0:
        raise RuntimeError("No path found")
    # Metric measures nearest pointer sample for each output point; this is
    # intentionally geometric and comparable across algorithms.
    deviations = []
    for point in path:
        deviations.append(float(np.min(np.linalg.norm(trace - point, axis=1))))
    return Result(path, (perf_counter() - started) * 1000.0,
                  float(np.mean(deviations)), float(max(deviations)), detail)
