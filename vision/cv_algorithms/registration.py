"""Qt-free 2D image registration with an explicit source-to-target contract."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping

import cv2
import numpy as np

from screen_selector.cv.artifacts_2d import FrameTransform2D


_MOTION_MODELS = {
    "translation": cv2.MOTION_TRANSLATION,
    "euclidean": cv2.MOTION_EUCLIDEAN,
    "affine": cv2.MOTION_AFFINE,
}
_INTERPOLATIONS = {
    "nearest": cv2.INTER_NEAREST,
    "linear": cv2.INTER_LINEAR,
    "cubic": cv2.INTER_CUBIC,
}
_BORDER_MODES = {
    "constant": cv2.BORDER_CONSTANT,
    "replicate": cv2.BORDER_REPLICATE,
    "reflect": cv2.BORDER_REFLECT_101,
}


@dataclass(frozen=True, slots=True)
class RegistrationResult2D:
    """Focused result; invalid registrations never expose aligned pixels as success."""

    aligned_image: np.ndarray | None
    transform: FrameTransform2D
    valid_overlap_mask: np.ndarray | None
    correlation: float | None = None
    overlap_ratio: float = 0.0
    residual_summary: Mapping[str, Any] = field(default_factory=dict)
    transformed_source_polygon: tuple[tuple[float, float], ...] = ()
    issue_code: str = ""
    issue_message: str = ""

    @property
    def valid(self) -> bool:
        return bool(
            self.transform.valid
            and self.aligned_image is not None
            and self.valid_overlap_mask is not None
        )


def register_image_2d(
    source: np.ndarray,
    target: np.ndarray,
    *,
    model: str = "translation",
    initializer: str = "phase_translation",
    max_iterations: int = 100,
    epsilon: float = 1e-5,
    shape_policy: str = "strict",
    interpolation: str = "linear",
    border_policy: str = "constant",
    min_correlation: float = 0.0,
    min_overlap_ratio: float = 0.0,
    min_texture_std: float = 2.0,
    max_translation_px: float | None = None,
    max_rotation_deg: float | None = None,
    max_scale_deviation: float | None = None,
    max_shear: float | None = None,
    source_space: str = "source_image_px",
    target_space: str = "target_image_px",
    source_frame_ref: str | Mapping[str, Any] = "source",
    target_frame_ref: str | Mapping[str, Any] = "target",
) -> RegistrationResult2D:
    """Register ``source`` pixels into ``target`` geometry using ECC.

    The returned matrix always follows ``FrameTransform2D`` column-vector
    semantics: ``p_target = matrix @ p_source``. OpenCV's ECC warp convention is
    inverted exactly once inside this function and is never exposed to callers.
    """

    normalized_model = str(model or "").strip().lower()
    if normalized_model not in _MOTION_MODELS:
        raise ValueError(f"Unsupported registration model: {model!r}.")
    normalized_initializer = str(initializer or "").strip().lower()
    if normalized_initializer not in {"identity", "phase_translation"}:
        raise ValueError(f"Unsupported registration initializer: {initializer!r}.")
    normalized_shape_policy = str(shape_policy or "").strip().lower()
    if normalized_shape_policy not in {"strict", "resize_source"}:
        raise ValueError(f"Unsupported registration shape policy: {shape_policy!r}.")
    normalized_interpolation = str(interpolation or "").strip().lower()
    if normalized_interpolation not in _INTERPOLATIONS:
        raise ValueError(f"Unsupported registration interpolation: {interpolation!r}.")
    normalized_border = str(border_policy or "").strip().lower()
    if normalized_border not in _BORDER_MODES:
        raise ValueError(f"Unsupported registration border policy: {border_policy!r}.")

    source_image = _validated_image(source, role="source")
    target_image = _validated_image(target, role="target")
    iterations = _positive_int(max_iterations, label="max_iterations")
    epsilon_value = _positive_float(epsilon, label="epsilon")
    correlation_floor = _bounded_float(
        min_correlation, label="min_correlation", minimum=0.0, maximum=1.0
    )
    overlap_floor = _bounded_float(
        min_overlap_ratio, label="min_overlap_ratio", minimum=0.0, maximum=1.0
    )
    texture_floor = _bounded_float(
        min_texture_std, label="min_texture_std", minimum=0.0
    )
    bounds = {
        "max_translation_px": _optional_positive_float(
            max_translation_px, label="max_translation_px"
        ),
        "max_rotation_deg": _optional_positive_float(
            max_rotation_deg, label="max_rotation_deg"
        ),
        "max_scale_deviation": _optional_positive_float(
            max_scale_deviation, label="max_scale_deviation", allow_zero=True
        ),
        "max_shear": _optional_positive_float(
            max_shear, label="max_shear", allow_zero=True
        ),
    }

    target_height, target_width = target_image.shape[:2]
    if source_image.shape[:2] != target_image.shape[:2]:
        if normalized_shape_policy == "strict":
            return _invalid_result(
                model=normalized_model,
                source=source_image,
                target=target_image,
                source_space=source_space,
                target_space=target_space,
                source_frame_ref=source_frame_ref,
                target_frame_ref=target_frame_ref,
                code="registration_shape_mismatch",
                message="Registration source and target image sizes must match.",
                quality={
                    "source_shape": list(source_image.shape),
                    "target_shape": list(target_image.shape),
                    "shape_policy": normalized_shape_policy,
                },
            )
        source_image = cv2.resize(
            source_image,
            (int(target_width), int(target_height)),
            interpolation=cv2.INTER_AREA,
        )

    source_gray = _grayscale(source_image)
    target_gray = _grayscale(target_image)
    source_std = float(np.std(source_gray))
    target_std = float(np.std(target_gray))
    common_quality = {
        "initializer": normalized_initializer,
        "max_iterations": iterations,
        "epsilon": epsilon_value,
        "shape_policy": normalized_shape_policy,
        "interpolation": normalized_interpolation,
        "border_policy": normalized_border,
        "source_texture_std": source_std,
        "target_texture_std": target_std,
        "min_texture_std": texture_floor,
        "quality_bounds": {key: value for key, value in bounds.items()},
    }
    if min(source_std, target_std) < texture_floor:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_low_texture",
            message="Registration requires more texture or intensity variation.",
            quality=common_quality,
        )

    # findTransformECC returns the sampling warp from template/target to
    # input/source. The public contract is the inverse: source -> target.
    target_to_source = np.eye(2, 3, dtype=np.float32)
    phase_response: float | None = None
    if normalized_initializer == "phase_translation":
        shift, phase_response = cv2.phaseCorrelate(
            target_gray.astype(np.float32),
            source_gray.astype(np.float32),
        )
        target_to_source[0, 2] = float(shift[0])
        target_to_source[1, 2] = float(shift[1])

    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
        iterations,
        epsilon_value,
    )
    try:
        correlation, target_to_source = cv2.findTransformECC(
            target_gray.astype(np.float32) / 255.0,
            source_gray.astype(np.float32) / 255.0,
            target_to_source,
            _MOTION_MODELS[normalized_model],
            criteria,
        )
    except cv2.error as exc:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_non_converged",
            message="ECC registration did not converge.",
            quality={
                **common_quality,
                "phase_response": phase_response,
                "opencv_error": str(exc).splitlines()[0],
            },
        )

    target_to_source_3x3 = np.vstack(
        (
            np.asarray(target_to_source, dtype=np.float64),
            np.asarray((0.0, 0.0, 1.0), dtype=np.float64),
        )
    )
    try:
        source_to_target = np.linalg.inv(target_to_source_3x3)
    except np.linalg.LinAlgError:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_transform_invalid",
            message="ECC produced a singular transform.",
            quality={**common_quality, "correlation": float(correlation)},
        )

    transform_summary = _transform_summary(source_to_target)
    bound_issue = _transform_bound_issue(
        transform_summary,
        model=normalized_model,
        bounds=bounds,
    )
    quality = {
        **common_quality,
        "phase_response": phase_response,
        "correlation": float(correlation),
        "transform_summary": transform_summary,
        "opencv_version": str(cv2.__version__),
        "warp_convention": "normalized_source_to_target",
    }
    if float(correlation) < correlation_floor:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_low_correlation",
            message="ECC correlation is below the configured minimum.",
            quality={**quality, "min_correlation": correlation_floor},
            matrix=source_to_target,
            correlation=float(correlation),
        )
    if bound_issue is not None:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_transform_out_of_bounds",
            message=bound_issue,
            quality=quality,
            matrix=source_to_target,
            correlation=float(correlation),
        )

    aligned = cv2.warpAffine(
        source_image,
        source_to_target[:2],
        (int(target_width), int(target_height)),
        flags=_INTERPOLATIONS[normalized_interpolation],
        borderMode=_BORDER_MODES[normalized_border],
        borderValue=0,
    )
    source_mask = np.full(source_image.shape[:2], 255, dtype=np.uint8)
    valid_overlap = cv2.warpAffine(
        source_mask,
        source_to_target[:2],
        (int(target_width), int(target_height)),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    overlap_ratio = float(np.count_nonzero(valid_overlap) / max(valid_overlap.size, 1))
    polygon = _mapped_source_corners(source_image, source_to_target)
    residual = _residual_summary(aligned, target_image, valid_overlap)
    quality = {
        **quality,
        "min_correlation": correlation_floor,
        "min_overlap_ratio": overlap_floor,
        "residual": residual,
    }
    if overlap_ratio < overlap_floor:
        return _invalid_result(
            model=normalized_model,
            source=source_image,
            target=target_image,
            source_space=source_space,
            target_space=target_space,
            source_frame_ref=source_frame_ref,
            target_frame_ref=target_frame_ref,
            code="registration_low_overlap",
            message="Registration valid overlap is below the configured minimum.",
            quality=quality,
            matrix=source_to_target,
            correlation=float(correlation),
            overlap_ratio=overlap_ratio,
        )

    transform = FrameTransform2D(
        matrix=source_to_target,
        model=normalized_model,
        direction="source_to_target",
        source_space=str(source_space),
        target_space=str(target_space),
        source_frame_ref=source_frame_ref,
        target_frame_ref=target_frame_ref,
        source_size=(int(source_image.shape[1]), int(source_image.shape[0])),
        target_size=(int(target_width), int(target_height)),
        valid=True,
        overlap_ratio=overlap_ratio,
        residual=float(residual["mean_abs"]),
        quality=quality,
        provenance={
            "operation": "register_image_2d",
            "provider": "opencv.findTransformECC",
            "opencv_version": str(cv2.__version__),
        },
    )
    return RegistrationResult2D(
        aligned_image=aligned,
        transform=transform,
        valid_overlap_mask=valid_overlap,
        correlation=float(correlation),
        overlap_ratio=overlap_ratio,
        residual_summary=residual,
        transformed_source_polygon=polygon,
    )


def _validated_image(value: Any, *, role: str) -> np.ndarray:
    if not isinstance(value, np.ndarray) or value.size == 0:
        raise ValueError(f"Registration {role} must be a non-empty numpy array.")
    if value.dtype != np.uint8:
        raise ValueError(f"Registration {role} must use uint8 pixels.")
    if value.ndim == 2:
        return np.ascontiguousarray(value)
    if value.ndim == 3 and value.shape[2] == 3:
        return np.ascontiguousarray(value)
    raise ValueError(f"Registration {role} must be grayscale or BGR.")


def _grayscale(image: np.ndarray) -> np.ndarray:
    return image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _positive_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a positive integer.")
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a positive integer.") from exc
    if normalized <= 0:
        raise ValueError(f"{label} must be a positive integer.")
    return normalized


def _positive_float(value: Any, *, label: str) -> float:
    normalized = _bounded_float(value, label=label, minimum=0.0)
    if normalized <= 0.0:
        raise ValueError(f"{label} must be positive.")
    return normalized


def _bounded_float(
    value: Any,
    *,
    label: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    try:
        normalized = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number.") from exc
    if not math.isfinite(normalized):
        raise ValueError(f"{label} must be a finite number.")
    if minimum is not None and normalized < minimum:
        raise ValueError(f"{label} must be at least {minimum}.")
    if maximum is not None and normalized > maximum:
        raise ValueError(f"{label} must be at most {maximum}.")
    return normalized


def _optional_positive_float(
    value: Any,
    *,
    label: str,
    allow_zero: bool = False,
) -> float | None:
    if value is None:
        return None
    normalized = _bounded_float(value, label=label, minimum=0.0)
    if not allow_zero and normalized <= 0.0:
        raise ValueError(f"{label} must be positive when provided.")
    return normalized


def _transform_summary(matrix: np.ndarray) -> dict[str, float]:
    linear = np.asarray(matrix[:2, :2], dtype=np.float64)
    column_x = linear[:, 0]
    column_y = linear[:, 1]
    scale_x = float(np.linalg.norm(column_x))
    scale_y = float(np.linalg.norm(column_y))
    denominator = max(scale_x * scale_y, np.finfo(np.float64).eps)
    shear = float(np.dot(column_x, column_y) / denominator)
    tx = float(matrix[0, 2])
    ty = float(matrix[1, 2])
    return {
        "translation_x": tx,
        "translation_y": ty,
        "translation_magnitude": float(math.hypot(tx, ty)),
        "rotation_deg": float(math.degrees(math.atan2(linear[1, 0], linear[0, 0]))),
        "scale_x": scale_x,
        "scale_y": scale_y,
        "max_scale_deviation": max(abs(scale_x - 1.0), abs(scale_y - 1.0)),
        "shear": shear,
    }


def _transform_bound_issue(
    summary: Mapping[str, float],
    *,
    model: str,
    bounds: Mapping[str, float | None],
) -> str | None:
    checks = (
        ("max_translation_px", "translation_magnitude", "translation"),
        ("max_rotation_deg", "rotation_deg", "rotation"),
        ("max_scale_deviation", "max_scale_deviation", "scale"),
        ("max_shear", "shear", "shear"),
    )
    for bound_key, value_key, label in checks:
        bound = bounds.get(bound_key)
        if bound is None:
            continue
        if abs(float(summary[value_key])) > float(bound):
            return f"Registration {label} exceeds {bound_key}={bound}."
    if model == "translation" and (
        abs(float(summary["rotation_deg"])) > 1e-3
        or float(summary["max_scale_deviation"]) > 1e-3
    ):
        return "Translation registration produced a non-translation transform."
    return None


def _mapped_source_corners(
    source: np.ndarray,
    matrix: np.ndarray,
) -> tuple[tuple[float, float], ...]:
    height, width = source.shape[:2]
    corners = np.asarray(
        ((0.0, 0.0), (width - 1.0, 0.0), (width - 1.0, height - 1.0), (0.0, height - 1.0)),
        dtype=np.float64,
    )
    homogeneous = np.concatenate(
        (corners, np.ones((len(corners), 1), dtype=np.float64)), axis=1
    )
    mapped = (np.asarray(matrix, dtype=np.float64) @ homogeneous.T).T[:, :2]
    return tuple((float(point[0]), float(point[1])) for point in mapped)


def _residual_summary(
    aligned: np.ndarray,
    target: np.ndarray,
    valid_overlap: np.ndarray,
) -> dict[str, float | int]:
    aligned_gray = _grayscale(aligned).astype(np.float32)
    target_gray = _grayscale(target).astype(np.float32)
    values = cv2.absdiff(aligned_gray, target_gray)[valid_overlap > 0]
    if values.size == 0:
        return {"sample_count": 0, "mean_abs": 0.0, "median_abs": 0.0, "p95_abs": 0.0}
    return {
        "sample_count": int(values.size),
        "mean_abs": float(np.mean(values)),
        "median_abs": float(np.median(values)),
        "p95_abs": float(np.percentile(values, 95.0)),
    }


def _invalid_result(
    *,
    model: str,
    source: np.ndarray,
    target: np.ndarray,
    source_space: str,
    target_space: str,
    source_frame_ref: str | Mapping[str, Any],
    target_frame_ref: str | Mapping[str, Any],
    code: str,
    message: str,
    quality: Mapping[str, Any],
    matrix: np.ndarray | None = None,
    correlation: float | None = None,
    overlap_ratio: float = 0.0,
) -> RegistrationResult2D:
    transform = FrameTransform2D(
        matrix=np.eye(3, dtype=np.float64) if matrix is None else matrix,
        model=model,
        direction="source_to_target",
        source_space=str(source_space),
        target_space=str(target_space),
        source_frame_ref=source_frame_ref,
        target_frame_ref=target_frame_ref,
        source_size=(int(source.shape[1]), int(source.shape[0])),
        target_size=(int(target.shape[1]), int(target.shape[0])),
        valid=False,
        overlap_ratio=float(overlap_ratio),
        quality=dict(quality),
        provenance={
            "operation": "register_image_2d",
            "provider": "opencv.findTransformECC",
            "opencv_version": str(cv2.__version__),
        },
        issues=({"code": str(code), "message": str(message)},),
    )
    return RegistrationResult2D(
        aligned_image=None,
        transform=transform,
        valid_overlap_mask=None,
        correlation=correlation,
        overlap_ratio=float(overlap_ratio),
        issue_code=str(code),
        issue_message=str(message),
    )
