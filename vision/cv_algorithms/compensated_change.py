"""Bounded, Qt-free adjacent-frame change evidence after forward similarity fit.

No I/O, execution host, publication, georeferencing or model confidence. Callers
own the provenance of frozen input placements; this kernel verifies pixel bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import hashlib
import math
import re
from time import monotonic
from typing import Callable

import cv2
import numpy as np

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.artifacts_2d import FrameTransform2D
from vision.cv_algorithms.sparse_motion import (
    SparseTrackParams, estimate_global_motion_2d, sparse_tracks_lk,
    warp_with_forward_matrix,
)


MAX_WIDTH, MAX_HEIGHT = 1920, 1080
MAX_COMPONENTS = 128
MAX_EVIDENCE_BYTES = 8 * 1024 * 1024
_COMPONENT_ARRAY_RESERVE_BYTES = 40 * 1024 * 1024
_STATS_BLOCK_ROWS = 32768
_MAPPING_STRIPE_ROWS = 64
_METADATA_RESERVE_BYTES = 64 * 1024
MAX_ELAPSED_SECONDS = 5.0
SUPPORT_EPSILON = 1e-6
MIN_OVERLAP = 0.70
MIN_INLIER_HULL_FRACTION = 0.25
MIN_INLIER_GRID_CELLS = 6
MAX_MEDIAN_RESIDUAL_PX = 1.0
MAX_P90_RESIDUAL_PX = 1.5
_SHA256 = re.compile(r"[0-9a-f]{64}")


class CompensatedChangeStatus(str, Enum):
    CHANGED = "changed"
    NO_CHANGE = "no_change"
    REGISTRATION_FAILED = "registration_failed"
    INSUFFICIENT_OVERLAP = "insufficient_overlap"
    INPUT_ERROR = "input_error"
    BUDGET_EXCEEDED = "budget_exceeded"
    CANCELLED = "cancelled"
    COMPUTATION_FAILED = "computation_failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class FrozenChangeFrame2D:
    image: np.ndarray
    placement: TimelinePlacement
    pixel_sha256: str
    full_size: tuple[int, int]
    pixel_format: str
    coordinate_space: str = "source_image_px"
    processing_scale: float = 1.0


@dataclass(frozen=True, slots=True)
class CompensatedChangePolicy:
    pixel_threshold: int = 20
    minimum_component_area: int = 32
    max_components: int = MAX_COMPONENTS
    max_evidence_bytes: int = MAX_EVIDENCE_BYTES
    max_elapsed_seconds: float = MAX_ELAPSED_SECONDS
    version: str = field(default="u1-a-v2-area-stats", init=False)


@dataclass(frozen=True, slots=True)
class ChangeComponent2D:
    """Pixel-cell area, xywh bbox and pixel-center centroid in current image."""

    bbox: tuple[int, int, int, int]
    centroid: tuple[float, float]
    area_px2: int


@dataclass(frozen=True, slots=True)
class CompensatedChangeDiagnostics2D:
    detected_tracks: int = 0
    accepted_tracks: int = 0
    inlier_count: int = 0
    inlier_hull_fractions: tuple[float, float] | None = None
    inlier_grid_cells: tuple[int, int] | None = None
    inlier_residual_median_px: float | None = None
    inlier_residual_p90_px: float | None = None
    all_track_residual_p90_px: float | None = None
    overlap_fraction: float | None = None
    valid_pixel_count: int | None = None
    raw_changed_fraction: float | None = None
    compensated_changed_fraction: float | None = None
    raw_mean_difference: float | None = None
    compensated_mean_difference: float | None = None
    foreground_components: int | None = None
    foreground_pixel_count: int | None = None
    qualified_components: int | None = None
    qualified_pixel_count: int | None = None
    rejected_components: int | None = None
    rejected_pixel_count: int | None = None
    component_accounting_complete: bool = False
    component_buffer_estimate_bytes: int | None = None
    accepted_components: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CompensatedChangeResult2D:
    status: CompensatedChangeStatus
    reason: str
    policy: CompensatedChangePolicy | None = None
    reference_placement: TimelinePlacement | None = None
    current_placement: TimelinePlacement | None = None
    pixel_sha256: tuple[str, str] | None = None
    full_size: tuple[int, int] | None = None
    pixel_format: str | None = None
    coordinate_space: str = "source_image_px"
    transform: FrameTransform2D | None = None
    valid_overlap: np.ndarray | None = None
    difference: np.ndarray | None = None
    change_mask: np.ndarray | None = None
    components: tuple[ChangeComponent2D, ...] = ()
    diagnostics: CompensatedChangeDiagnostics2D = field(
        default_factory=CompensatedChangeDiagnostics2D
    )

    @property
    def changed(self) -> bool | None:
        if self.status == CompensatedChangeStatus.CHANGED:
            return True
        if self.status == CompensatedChangeStatus.NO_CHANGE:
            return False
        return None


class _Abort(Exception):
    def __init__(self, status: CompensatedChangeStatus, reason: str):
        self.status, self.reason = status, reason


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise _Abort(CompensatedChangeStatus.INPUT_ERROR, reason)


def _integer(value: object, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value <= 2**63 - 1


def _identity(value: object) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 256
        and value == value.strip() and "\x00" not in value
    )


def _validate_policy(policy: CompensatedChangePolicy) -> None:
    _require(isinstance(policy, CompensatedChangePolicy), "invalid_policy")
    _require(_integer(policy.pixel_threshold, 1) and policy.pixel_threshold <= 255,
             "invalid_pixel_threshold")
    _require(_integer(policy.minimum_component_area, 1)
             and policy.minimum_component_area <= MAX_WIDTH * MAX_HEIGHT,
             "invalid_minimum_component_area")
    _require(_integer(policy.max_components, 1) and policy.max_components <= MAX_COMPONENTS,
             "invalid_component_budget")
    _require(_integer(policy.max_evidence_bytes, 1)
             and policy.max_evidence_bytes <= MAX_EVIDENCE_BYTES, "invalid_evidence_budget")
    _require(type(policy.max_elapsed_seconds) in (int, float)
             and math.isfinite(policy.max_elapsed_seconds)
             and 0 < policy.max_elapsed_seconds <= MAX_ELAPSED_SECONDS,
             "invalid_elapsed_budget")


def _admit_frame(frame: FrozenChangeFrame2D) -> None:
    _require(isinstance(frame, FrozenChangeFrame2D), "invalid_frame")
    image = frame.image
    _require(type(image) is np.ndarray and image.dtype == np.uint8, "invalid_dtype")
    _require(image.ndim in (2, 3) and image.shape[0] > 0 and image.shape[1] > 0,
             "invalid_shape")
    height, width = image.shape[:2]
    if width > MAX_WIDTH or height > MAX_HEIGHT:
        raise _Abort(CompensatedChangeStatus.BUDGET_EXCEEDED, "frame_size_limit")
    _require((frame.pixel_format == "gray8" and image.ndim == 2)
             or (frame.pixel_format == "bgr8" and image.ndim == 3 and image.shape[2] == 3),
             "invalid_pixel_format")
    _require(type(frame.full_size) is tuple and len(frame.full_size) == 2
             and all(_integer(value, 1) for value in frame.full_size)
             and frame.full_size == (width, height), "full_frame_geometry_mismatch")
    _require(frame.coordinate_space == "source_image_px", "invalid_coordinate_space")
    _require(type(frame.processing_scale) in (int, float) and frame.processing_scale == 1,
             "unsupported_processing_scale")
    _require(image.flags.c_contiguous and not image.flags.writeable, "input_not_frozen")
    _require(isinstance(frame.pixel_sha256, str)
             and _SHA256.fullmatch(frame.pixel_sha256) is not None, "invalid_pixel_hash")
    placement = frame.placement
    _require(isinstance(placement, TimelinePlacement), "invalid_placement")
    _require(_identity(placement.timeline_id) and _identity(placement.clip_id)
             and _integer(placement.timeline_revision) and _integer(placement.timeline_frame_index),
             "invalid_placement_identity")
    ref = placement.source_frame_ref
    _require(isinstance(ref, SourceFrameRef), "invalid_source_ref")
    _require(_identity(ref.asset_id) and _identity(ref.asset_revision_id)
             and _integer(ref.source_frame_ordinal) and _integer(ref.pts_ns)
             and (ref.duration_ns is None or _integer(ref.duration_ns, 1))
             and (ref.member_revision_id is None or _identity(ref.member_revision_id)),
             "invalid_source_identity")


def _admit_pair(reference: FrozenChangeFrame2D, current: FrozenChangeFrame2D) -> None:
    # Both frames are admitted before either pixel snapshot is allocated.
    _admit_frame(reference)
    _admit_frame(current)
    _require(reference.image.shape == current.image.shape, "pair_shape_mismatch")
    _require(reference.pixel_format == current.pixel_format, "pair_pixel_format_mismatch")
    before, after = reference.placement, current.placement
    _require((before.timeline_id, before.timeline_revision, before.clip_id)
             == (after.timeline_id, after.timeline_revision, after.clip_id),
             "pair_placement_mismatch")
    a, b = before.source_frame_ref, after.source_frame_ref
    _require((a.asset_id, a.asset_revision_id) == (b.asset_id, b.asset_revision_id),
             "pair_source_mismatch")
    _require(after.timeline_frame_index == before.timeline_frame_index + 1
             and b.source_frame_ordinal == a.source_frame_ordinal + 1
             and b.pts_ns > a.pts_ns, "pair_not_adjacent_forward")


def _snapshot(frame: FrozenChangeFrame2D, check: Callable[[str], None]) -> np.ndarray:
    check("before_snapshot")
    image = frame.image.copy(order="C")
    check("after_snapshot")
    digest = hashlib.sha256()
    data = memoryview(image).cast("B")
    for offset in range(0, data.nbytes, 1024 * 1024):
        check("before_hash_chunk")
        digest.update(data[offset:offset + 1024 * 1024])
        check("after_hash_chunk")
    _require(digest.hexdigest() == frame.pixel_sha256, "pixel_hash_mismatch")
    image.setflags(write=False)
    return image


def _inlier_support(points: np.ndarray, size: tuple[int, int]) -> tuple[float, int]:
    width, height = size
    hull = cv2.convexHull(points.astype(np.float32))
    fraction = float(cv2.contourArea(hull)) / (width * height)
    cells = np.clip((points * (3 / width, 3 / height)).astype(np.int32), 0, 2)
    counts = np.bincount(cells[:, 1] * 3 + cells[:, 0], minlength=9)
    return fraction, int(np.count_nonzero(counts >= 2))


def _check_fit(tracks, transform, size, diagnostics) -> None:
    indices = tracks.valid_indices()
    flags = transform.quality.get("inlier_mask", ())
    if (len(flags) != len(indices)
            or tuple(transform.quality.get("accepted_track_indices", ())) != tuple(indices)
            or any(value not in (0, 1) for value in flags)):
        raise _Abort(CompensatedChangeStatus.REGISTRATION_FAILED, "missing_inlier_evidence")
    accepted = np.asarray(indices, dtype=np.int32)
    inliers = np.asarray(flags, dtype=bool)
    if np.count_nonzero(inliers) != transform.inlier_count:
        raise _Abort(CompensatedChangeStatus.REGISTRATION_FAILED, "inlier_count_mismatch")
    source = np.asarray(tracks.source_points, dtype=np.float64)[accepted]
    target = np.asarray(tracks.target_points, dtype=np.float64)[accepted]
    projected = cv2.transform(source[:, None, :], transform.normalized_matrix()[:2])[:, 0, :]
    residuals = np.linalg.norm(projected - target, axis=1)
    median, p90 = map(float, np.quantile(residuals[inliers], (.5, .9)))
    support = (_inlier_support(source[inliers], size), _inlier_support(target[inliers], size))
    hulls, cells = tuple(row[0] for row in support), tuple(row[1] for row in support)
    diagnostics.update(
        inlier_hull_fractions=hulls, inlier_grid_cells=cells,
        inlier_residual_median_px=median, inlier_residual_p90_px=p90,
        all_track_residual_p90_px=float(np.quantile(residuals, .9)),
    )
    if min(hulls) < MIN_INLIER_HULL_FRACTION or min(cells) < MIN_INLIER_GRID_CELLS:
        raise _Abort(CompensatedChangeStatus.REGISTRATION_FAILED, "insufficient_spatial_inliers")
    if median > MAX_MEDIAN_RESIDUAL_PX or p90 > MAX_P90_RESIDUAL_PX:
        raise _Abort(CompensatedChangeStatus.REGISTRATION_FAILED, "inlier_residual_too_large")


def _component_array_estimate(width: int, height: int, output_limit: int) -> int:
    # Controlled ndarray buffers + payload reserves, NOT Python/OpenCV RSS.
    rows = ((width + 1) // 2) * ((height + 1) // 2) + 1
    return (7 * width * height + 37 * rows + 9 * _STATS_BLOCK_ROWS
            + 8 * output_limit + _METADATA_RESERVE_BYTES + 128 * output_limit)


def _native_components_require(condition: bool) -> None:
    if not condition:
        raise _Abort(CompensatedChangeStatus.COMPUTATION_FAILED, "invalid_component_native_result")


def _validate_component_arrays(binary, count, labels, stats, centroids, check):
    height, width = binary.shape
    max_labels = ((width + 1) // 2) * ((height + 1) // 2)
    _native_components_require(_integer(count, 1) and count <= max_labels + 1)
    for array, dtype, shape in (
        (labels, np.int32, binary.shape), (stats, np.int32, (count, 5)),
        (centroids, np.float64, (count, 2)),
    ):
        _native_components_require(type(array) is np.ndarray and array.dtype == dtype
                                   and array.shape == shape and array.flags.c_contiguous)
    # Validate every index before any LUT use; negative indexing must not pass.
    for start in range(0, height, _MAPPING_STRIPE_ROWS):
        check("before_label_validation")
        stripe = labels[start:start + _MAPPING_STRIPE_ROWS]
        _native_components_require(int(stripe.min()) >= 0 and int(stripe.max()) < count)
        _native_components_require(not np.any(
            (stripe != 0) != (binary[start:start + _MAPPING_STRIPE_ROWS] != 0)
        ))
        check("after_label_validation")


def _component_accounting(stats, centroids, size, minimum_area, expected_pixels, check):
    width, height = size
    total_pixels = qualified_count = qualified_pixels = 0
    for start in range(1, len(stats), _STATS_BLOCK_ROWS):
        check("before_stats_block")
        block = stats[start:start + _STATS_BLOCK_ROWS]
        centers = centroids[start:start + _STATS_BLOCK_ROWS]
        x, y, w, h, area = (block[:, column] for column in range(5))
        _native_components_require(not np.any(x < 0) and not np.any(x >= width)
                                   and not np.any(y < 0) and not np.any(y >= height))
        _native_components_require(not np.any(w < 1) and not np.any(w > width - x)
                                   and not np.any(h < 1) and not np.any(h > height - y))
        # w*h fits int32 after validating both dimensions against the raster.
        _native_components_require(not np.any(area < 1) and not np.any(area > w * h))
        _native_components_require(bool(np.isfinite(centers).all())
                                   and not np.any(centers[:, 0] < x)
                                   and not np.any(centers[:, 0] > x + w - 1)
                                   and not np.any(centers[:, 1] < y)
                                   and not np.any(centers[:, 1] > y + h - 1))
        qualified = area >= minimum_area
        total_pixels += int(np.sum(area, dtype=np.int64))
        qualified_count += int(np.count_nonzero(qualified))
        qualified_pixels += int(np.sum(area, where=qualified, dtype=np.int64))
        check("after_stats_block")
    _native_components_require(total_pixels == expected_pixels)
    return qualified_count, qualified_pixels, total_pixels


def _qualified_components(stats, centroids, policy, qualified_count, check):
    lut = np.zeros(len(stats), np.uint8)
    components = []
    for start in range(1, len(stats), _STATS_BLOCK_ROWS):
        check("before_qualified_block")
        selected = np.flatnonzero(
            stats[start:start + _STATS_BLOCK_ROWS, cv2.CC_STAT_AREA]
            >= policy.minimum_component_area
        ) + start
        _native_components_require(len(components) + len(selected) <= qualified_count)
        lut[selected] = 255
        for label in selected:
            check("before_component")
            x, y, width, height, area = map(int, stats[label])
            components.append(ChangeComponent2D(
                bbox=(x, y, width, height), centroid=tuple(map(float, centroids[label])),
                area_px2=area,
            ))
            check("after_component")
        check("after_qualified_block")
    _native_components_require(len(components) == qualified_count)
    return lut, tuple(components)


def _components(binary, expected_pixels, policy, check, diagnostics):
    check("before_component_count")
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        binary, connectivity=8, ltype=cv2.CV_32S,
    )
    check("after_component_count")
    _validate_component_arrays(binary, count, labels, stats, centroids, check)
    qualified_count, qualified_pixels, total_pixels = _component_accounting(
        stats, centroids, (binary.shape[1], binary.shape[0]),
        policy.minimum_component_area, expected_pixels, check,
    )
    # Commit totals together, only after checking ALL rows. No partial totals.
    diagnostics.update(
        foreground_components=count - 1, foreground_pixel_count=total_pixels,
        qualified_components=qualified_count, qualified_pixel_count=qualified_pixels,
        rejected_components=count - 1 - qualified_count,
        rejected_pixel_count=total_pixels - qualified_pixels,
        component_accounting_complete=True,
    )
    check("after_component_accounting")
    if qualified_count > policy.max_components:
        raise _Abort(CompensatedChangeStatus.BUDGET_EXCEEDED, "qualified_component_count_limit")
    lut, components = _qualified_components(stats, centroids, policy, qualified_count, check)
    del stats, centroids  # Helpers returned: no surviving views retain the tables.
    mapped_pixels = 0
    for start in range(0, binary.shape[0], _MAPPING_STRIPE_ROWS):
        check("before_mask_stripe")
        stop = start + _MAPPING_STRIPE_ROWS
        # Cast/gather only a stripe; reuse the owned binary as the output mask.
        indices = labels[start:stop].astype(np.intp)
        binary[start:stop] = lut[indices]
        mapped_pixels += int(np.count_nonzero(binary[start:stop]))
        del indices
        check("after_mask_stripe")
    _native_components_require(mapped_pixels == qualified_pixels)
    diagnostics["accepted_components"] = len(components)
    return binary, components


def compensated_change_2d(
    reference: FrozenChangeFrame2D,
    current: FrozenChangeFrame2D,
    *,
    policy: CompensatedChangePolicy = CompensatedChangePolicy(),
    cancelled: Callable[[], bool] | None = None,
) -> CompensatedChangeResult2D:
    """Compare two full frozen frames; all output geometry belongs to current.

    Cancellation/deadline are cooperative at bounded stage boundaries. Native
    OpenCV calls cannot be interrupted internally. No failed result means False.
    """
    started = monotonic()
    diagnostics = {}
    identity = {}

    def check(stage: str) -> None:
        if cancelled is not None and cancelled():
            raise _Abort(CompensatedChangeStatus.CANCELLED, stage)
        if monotonic() - started >= policy.max_elapsed_seconds:
            raise _Abort(CompensatedChangeStatus.BUDGET_EXCEEDED, "elapsed_time_limit")

    def result(status, reason, **payload):
        return CompensatedChangeResult2D(
            status=status, reason=reason, **identity,
            diagnostics=CompensatedChangeDiagnostics2D(**diagnostics), **payload,
        )

    try:
        _validate_policy(policy)
        identity["policy"] = policy
        _require(cancelled is None or callable(cancelled), "invalid_cancellation")
        check("before_admission")
        _admit_pair(reference, current)
        width, height = current.full_size
        evidence_bytes = 3 * width * height + 128 * policy.max_components + _METADATA_RESERVE_BYTES
        if evidence_bytes > policy.max_evidence_bytes:
            raise _Abort(CompensatedChangeStatus.BUDGET_EXCEEDED, "evidence_bytes_limit")
        component_bytes = _component_array_estimate(width, height, policy.max_components)
        if component_bytes > _COMPONENT_ARRAY_RESERVE_BYTES:
            raise _Abort(CompensatedChangeStatus.BUDGET_EXCEEDED, "component_array_reserve_limit")
        diagnostics["component_buffer_estimate_bytes"] = component_bytes
        identity.update(
            reference_placement=reference.placement, current_placement=current.placement,
            pixel_sha256=(reference.pixel_sha256, current.pixel_sha256), full_size=current.full_size,
            pixel_format=current.pixel_format,
        )
        check("after_admission")
        before, after = _snapshot(reference, check), _snapshot(current, check)
        check("before_gray")
        before_gray = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY) if before.ndim == 3 else before
        after_gray = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY) if after.ndim == 3 else after
        check("after_gray")
        tracks = sparse_tracks_lk(before_gray, after_gray, SparseTrackParams(
            source_frame_ref=reference.placement.source_frame_ref.to_dict(),
            target_frame_ref=current.placement.source_frame_ref.to_dict(),
            source_space="source_image_px", target_space="source_image_px",
        ))
        check("after_lk")
        diagnostics.update(detected_tracks=len(tracks.track_ids), accepted_tracks=len(tracks.valid_indices()))
        transform = estimate_global_motion_2d(tracks)
        check("after_ransac")
        diagnostics["inlier_count"] = transform.inlier_count
        if not transform.valid:
            reason = transform.issues[0]["code"]
            status = CompensatedChangeStatus.REGISTRATION_FAILED
            if reason == "motion_low_overlap":
                status = CompensatedChangeStatus.INSUFFICIENT_OVERLAP
            raise _Abort(status, reason)
        _check_fit(tracks, transform, current.full_size, diagnostics)
        check("after_fit_gates")
        matrix = transform.normalized_matrix()
        support = warp_with_forward_matrix(
            np.ones((height, width), np.float32), matrix, current.full_size,
            interpolation=cv2.INTER_LINEAR, border_mode=cv2.BORDER_CONSTANT,
        )
        check("after_support_warp")
        valid = support >= 1 - SUPPORT_EPSILON
        del support
        valid_count = int(np.count_nonzero(valid))
        overlap = valid_count / (width * height)
        diagnostics.update(overlap_fraction=overlap, valid_pixel_count=valid_count)
        if overlap < MIN_OVERLAP:
            raise _Abort(CompensatedChangeStatus.INSUFFICIENT_OVERLAP, "full_bilinear_overlap_too_small")
        # Keep the accepted transform's overlap consistent with the result mask.
        # The shared estimator's nearest-mask measurement remains explicitly named.
        transform = replace(transform, overlap_ratio=overlap, quality={
            **transform.quality, "nearest_overlap_ratio": transform.overlap_ratio,
            "overlap_ratio": overlap, "overlap_policy": "full_bilinear_support",
            "support_epsilon": SUPPORT_EPSILON,
        })
        check("before_reference_warp")
        aligned = warp_with_forward_matrix(
            before_gray, matrix, current.full_size,
            interpolation=cv2.INTER_LINEAR, border_mode=cv2.BORDER_CONSTANT,
        )
        check("after_reference_warp")
        raw = cv2.absdiff(before_gray, after_gray)
        difference = cv2.absdiff(aligned, after_gray)
        foreground_pixels = int(np.count_nonzero((difference >= policy.pixel_threshold) & valid))
        diagnostics.update(
            raw_changed_fraction=float(np.count_nonzero((raw >= policy.pixel_threshold) & valid) / valid_count),
            compensated_changed_fraction=float(foreground_pixels / valid_count),
            raw_mean_difference=float(raw[valid].mean()),
            compensated_mean_difference=float(difference[valid].mean()),
        )
        difference[~valid] = 0
        binary = ((difference >= policy.pixel_threshold) & valid).astype(np.uint8) * 255
        del raw, aligned, before, after, before_gray, after_gray
        check("after_difference")
        change_mask, components = _components(binary, foreground_pixels, policy, check, diagnostics)
        for array in (valid, difference, change_mask):
            array.setflags(write=False)
        completed = result(
            CompensatedChangeStatus.CHANGED if components else CompensatedChangeStatus.NO_CHANGE,
            "components_detected" if components else "no_components_above_threshold",
            transform=transform, valid_overlap=valid, difference=difference,
            change_mask=change_mask, components=components,
        )
        check("before_success")
        return completed
    except _Abort as exc:
        return result(exc.status, exc.reason)
    except MemoryError:
        return result(CompensatedChangeStatus.BUDGET_EXCEEDED, "allocation_failed")
    except cv2.error:
        return result(CompensatedChangeStatus.COMPUTATION_FAILED, "opencv_error")
