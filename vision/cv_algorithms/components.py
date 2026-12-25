"""Qt-free connected-component analysis and JSON-safe evidence descriptors."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from numbers import Integral
from typing import Any, Mapping

import cv2
import numpy as np


COMPONENT_EVIDENCE_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class ComponentAnalysisResult:
    """Runtime labeling plus the persistable evidence derived from it.

    ``labels`` deliberately remains a runtime ndarray.  Persisted consumers use
    ``evidence`` and never serialize the label raster.
    """

    filtered_mask: np.ndarray
    labels: np.ndarray
    label_count: int
    accepted_count: int
    evidence: tuple[Mapping[str, Any], ...]

    @property
    def rejected_count(self) -> int:
        return int(self.label_count) - int(self.accepted_count)

    @property
    def accepted_labels(self) -> tuple[int, ...]:
        return tuple(
            int(item["label"])
            for item in self.evidence
            if bool(item.get("accepted"))
        )


def analyze_binary_components(
    mask: np.ndarray,
    *,
    source_image: np.ndarray | None = None,
    connectivity: int = 8,
    area_min: int = 1,
    area_max: int = 1_000_000_000,
) -> ComponentAnalysisResult:
    """Label a validated binary mask and describe every foreground label.

    Area limits are the only acceptance filters.  Descriptor failures are
    represented by ``null`` fields and typed issues; they never reject a label.
    """

    binary = _validated_binary_mask(mask)
    connectivity = _validated_connectivity(connectivity)
    area_min, area_max = _validated_area_limits(area_min, area_max)
    intensity = _intensity_plane(source_image, expected_shape=binary.shape)

    count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        binary,
        connectivity=connectivity,
    )
    filtered = np.zeros_like(binary)
    evidence: list[dict[str, Any]] = []
    accepted_count = 0
    height, width = binary.shape
    for label in range(1, int(count)):
        area = int(stats[label, cv2.CC_STAT_AREA])
        x = int(stats[label, cv2.CC_STAT_LEFT])
        y = int(stats[label, cv2.CC_STAT_TOP])
        box_width = int(stats[label, cv2.CC_STAT_WIDTH])
        box_height = int(stats[label, cv2.CC_STAT_HEIGHT])
        reject_reasons = []
        if area < area_min:
            reject_reasons.append(
                {"code": "area_below_min", "actual": area, "limit": area_min}
            )
        if area > area_max:
            reject_reasons.append(
                {"code": "area_above_max", "actual": area, "limit": area_max}
            )
        accepted = not reject_reasons
        label_mask = labels == label
        if accepted:
            filtered[label_mask] = 255
            accepted_count += 1

        descriptor_issues: list[dict[str, str]] = []
        perimeter, solidity = _contour_descriptors(
            label_mask, area=area, issues=descriptor_issues
        )
        orientation, major_axis, minor_axis, eccentricity = _axis_descriptors(
            label_mask, issues=descriptor_issues
        )
        mean_intensity, std_intensity = _intensity_descriptors(
            intensity, label_mask, issues=descriptor_issues
        )
        bbox_area = box_width * box_height
        record = {
            "schema_version": COMPONENT_EVIDENCE_SCHEMA_VERSION,
            "evidence_id": f"cc_label_{label}",
            "label": int(label),
            "accepted": bool(accepted),
            "reject_reasons": reject_reasons,
            "space": "current_px",
            "bbox": {
                "x": x,
                "y": y,
                "width": box_width,
                "height": box_height,
            },
            "centroid": {
                "x": _finite_float(centroids[label, 0]),
                "y": _finite_float(centroids[label, 1]),
            },
            "area_px2": area,
            "perimeter_px": perimeter,
            "equivalent_diameter_px": _finite_float(
                math.sqrt(4.0 * float(area) / math.pi)
            ),
            "orientation_deg": orientation,
            "major_axis_px": major_axis,
            "minor_axis_px": minor_axis,
            "eccentricity": eccentricity,
            "solidity": solidity,
            "extent": (
                _finite_float(float(area) / float(bbox_area))
                if bbox_area > 0
                else None
            ),
            "mean_intensity": mean_intensity,
            "std_intensity": std_intensity,
            "touches_border": bool(
                x == 0
                or y == 0
                or x + box_width == width
                or y + box_height == height
            ),
            "descriptor_issues": descriptor_issues,
        }
        evidence.append(record)

    # This is both a development invariant and a hard guard against NaN/Inf
    # entering Industrial run JSON.
    json.dumps(evidence, ensure_ascii=False, allow_nan=False)
    return ComponentAnalysisResult(
        filtered_mask=filtered,
        labels=np.asarray(labels, dtype=np.int32),
        label_count=max(0, int(count) - 1),
        accepted_count=accepted_count,
        evidence=tuple(evidence),
    )


def _validated_binary_mask(mask: Any) -> np.ndarray:
    if not isinstance(mask, np.ndarray):
        raise TypeError("component mask must be a numpy array")
    if mask.size == 0 or mask.ndim != 2:
        raise ValueError("component mask must be a non-empty single-channel image")
    if mask.dtype != np.uint8:
        raise ValueError("component mask must use uint8 values 0 and 255")
    unique = np.unique(mask)
    if not set(int(item) for item in unique).issubset({0, 255}):
        raise ValueError("component mask must be binary with values 0 and 255")
    return np.ascontiguousarray(mask)


def _validated_connectivity(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError("component connectivity must be 4 or 8")
    normalized = int(value)
    if normalized not in {4, 8}:
        raise ValueError("component connectivity must be 4 or 8")
    return normalized


def _validated_area_limits(area_min: Any, area_max: Any) -> tuple[int, int]:
    if (
        isinstance(area_min, bool)
        or isinstance(area_max, bool)
        or not isinstance(area_min, Integral)
        or not isinstance(area_max, Integral)
    ):
        raise ValueError("component area limits must be integers")
    minimum, maximum = int(area_min), int(area_max)
    if minimum < 1 or maximum < minimum:
        raise ValueError("component area limits require 1 <= area_min <= area_max")
    return minimum, maximum


def _intensity_plane(
    source_image: np.ndarray | None,
    *,
    expected_shape: tuple[int, int],
) -> np.ndarray | None:
    if source_image is None:
        return None
    if not isinstance(source_image, np.ndarray) or source_image.size == 0:
        raise ValueError("component intensity source must be a non-empty numpy image")
    if source_image.shape[:2] != expected_shape:
        raise ValueError("component mask and intensity source geometry must match")
    if source_image.ndim == 2:
        plane = source_image
    elif source_image.ndim == 3 and source_image.shape[2] == 1:
        plane = source_image[:, :, 0]
    elif source_image.ndim == 3 and source_image.shape[2] == 3:
        plane = cv2.cvtColor(source_image, cv2.COLOR_BGR2GRAY)
    elif source_image.ndim == 3 and source_image.shape[2] == 4:
        plane = cv2.cvtColor(source_image, cv2.COLOR_BGRA2GRAY)
    else:
        raise ValueError(
            "component intensity source must have one, three, or four channels"
        )
    if not np.issubdtype(plane.dtype, np.number):
        raise ValueError("component intensity source must be numeric")
    return np.asarray(plane, dtype=np.float64)


def _contour_descriptors(
    label_mask: np.ndarray,
    *,
    area: int,
    issues: list[dict[str, str]],
) -> tuple[float | None, float | None]:
    binary = np.where(label_mask, 255, 0).astype(np.uint8)
    contours, _hierarchy = cv2.findContours(
        binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    if not contours:
        issues.append(
            {
                "code": "component_contour_missing",
                "message": "No external contour could be reconstructed for this label.",
            }
        )
        return None, None
    contour = max(contours, key=cv2.contourArea)
    perimeter = _finite_or_issue(
        cv2.arcLength(contour, True),
        code="component_perimeter_non_finite",
        message="Contour perimeter is not finite.",
        issues=issues,
    )
    if len(contour) < 3:
        issues.append(
            {
                "code": "component_contour_degenerate",
                "message": "The external contour has fewer than three points.",
            }
        )
    hull = cv2.convexHull(contour)
    geometric_hull_area = (
        float(cv2.contourArea(hull)) if hull is not None else 0.0
    )
    if not math.isfinite(geometric_hull_area) or geometric_hull_area <= 0.0:
        issues.append(
            {
                "code": "component_convex_hull_degenerate",
                "message": "Convex hull area is zero or invalid.",
            }
        )
        solidity = None
    else:
        # ``CC_STAT_AREA`` counts occupied pixel cells, while contourArea uses
        # distances between pixel centres.  Dividing the former by the latter
        # makes even a filled rectangle report solidity > 1.  Rasterizing the
        # non-degenerate convex hull keeps numerator and denominator in the
        # same discrete px² convention and preserves the expected [0, 1]
        # range without changing the documented contour perimeter.
        hull_mask = np.zeros_like(binary)
        cv2.fillConvexPoly(hull_mask, hull, 255)
        hull_area_px = int(np.count_nonzero(hull_mask))
        if hull_area_px < area:
            issues.append(
                {
                    "code": "component_convex_hull_invalid",
                    "message": "Rasterized convex hull is smaller than the label.",
                }
            )
            solidity = None
        else:
            solidity = _finite_float(float(area) / float(hull_area_px))
    return perimeter, solidity


def _axis_descriptors(
    label_mask: np.ndarray,
    *,
    issues: list[dict[str, str]],
) -> tuple[float | None, float | None, float | None, float | None]:
    ys, xs = np.nonzero(label_mask)
    if len(xs) < 2:
        issues.append(
            {
                "code": "component_covariance_degenerate",
                "message": "At least two foreground pixels are required for axis descriptors.",
            }
        )
        return None, None, None, None
    points = np.column_stack((xs, ys)).astype(np.float64)
    centered = points - np.mean(points, axis=0, keepdims=True)
    covariance = (centered.T @ centered) / float(len(points))
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    order = np.argsort(eigenvalues)[::-1]
    major_variance = float(eigenvalues[order[0]])
    minor_variance = float(eigenvalues[order[1]])
    if (
        not math.isfinite(major_variance)
        or not math.isfinite(minor_variance)
        or major_variance <= 1e-12
        or minor_variance <= 1e-12
    ):
        issues.append(
            {
                "code": "component_covariance_degenerate",
                "message": "Foreground covariance is singular or not finite.",
            }
        )
        return None, None, None, None
    vector = eigenvectors[:, order[0]]
    orientation = math.degrees(math.atan2(float(vector[1]), float(vector[0]))) % 180.0
    major_axis = 4.0 * math.sqrt(major_variance)
    minor_axis = 4.0 * math.sqrt(minor_variance)
    eccentricity = math.sqrt(max(0.0, 1.0 - minor_variance / major_variance))
    return tuple(
        _finite_float(value)
        for value in (orientation, major_axis, minor_axis, eccentricity)
    )  # type: ignore[return-value]


def _intensity_descriptors(
    intensity: np.ndarray | None,
    label_mask: np.ndarray,
    *,
    issues: list[dict[str, str]],
) -> tuple[float | None, float | None]:
    if intensity is None:
        issues.append(
            {
                "code": "component_intensity_unavailable",
                "message": "No same-context intensity source was supplied.",
            }
        )
        return None, None
    values = intensity[label_mask]
    if values.size == 0 or not np.all(np.isfinite(values)):
        issues.append(
            {
                "code": "component_intensity_non_finite",
                "message": "Label intensity values are empty or non-finite.",
            }
        )
        return None, None
    with np.errstate(over="ignore", invalid="ignore"):
        mean = float(np.mean(values))
        standard_deviation = float(np.std(values))
    if not math.isfinite(mean) or not math.isfinite(standard_deviation):
        issues.append(
            {
                "code": "component_intensity_non_finite",
                "message": "Label intensity aggregates are not finite.",
            }
        )
        return None, None
    return mean, standard_deviation


def _finite_float(value: Any) -> float:
    normalized = float(value)
    if not math.isfinite(normalized):
        raise ValueError("component descriptor is not finite")
    return normalized


def _finite_or_issue(
    value: Any,
    *,
    code: str,
    message: str,
    issues: list[dict[str, str]],
) -> float | None:
    try:
        return _finite_float(value)
    except (TypeError, ValueError):
        issues.append({"code": code, "message": message})
        return None


__all__ = [
    "COMPONENT_EVIDENCE_SCHEMA_VERSION",
    "ComponentAnalysisResult",
    "analyze_binary_components",
]
