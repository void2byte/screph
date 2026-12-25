from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np


def _as_uint8_image(img: np.ndarray) -> np.ndarray:
    if not isinstance(img, np.ndarray) or img.size == 0:
        raise ValueError("Expected a non-empty numpy image")
    if img.ndim not in (2, 3):
        raise ValueError(f"Expected HxW or HxWxC image, got shape {img.shape!r}")
    if img.ndim == 3 and img.shape[2] != 3:
        raise ValueError(f"Expected 3-channel BGR image, got {img.shape[2]} channels")
    if img.dtype != np.uint8:
        raise TypeError(f"Expected uint8 image, got {img.dtype}")
    if not img.flags["C_CONTIGUOUS"]:
        return np.ascontiguousarray(img)
    return img


def _odd_kernel(value: Any, *, minimum: int = 1) -> int:
    kernel = int(value or 0)
    if kernel < minimum:
        kernel = minimum
    if kernel % 2 == 0:
        kernel += 1
    return kernel


def _metrics(name: str, img: np.ndarray) -> Dict[str, Any]:
    return {
        "operation": name,
        "shape": [int(part) for part in img.shape],
        "dtype": str(img.dtype),
    }


def _homogeneous(matrix_2x3: np.ndarray) -> np.ndarray:
    matrix = np.asarray(matrix_2x3, dtype=np.float64)
    if matrix.shape != (2, 3):
        raise ValueError(f"Expected 2x3 affine matrix, got {matrix.shape!r}")
    return np.vstack([matrix, np.array([[0.0, 0.0, 1.0]], dtype=np.float64)])


def _identity_transform() -> np.ndarray:
    return np.eye(3, dtype=np.float64)


def _interpolation_flag(value: str, *, scale_x: float = 1.0, scale_y: float = 1.0) -> int:
    mode = str(value or "linear").strip().lower()
    if mode in {"area_or_cubic", "auto"}:
        return cv2.INTER_AREA if min(float(scale_x), float(scale_y)) < 1.0 else cv2.INTER_CUBIC
    mapping = {
        "nearest": cv2.INTER_NEAREST,
        "linear": cv2.INTER_LINEAR,
        "area": cv2.INTER_AREA,
        "cubic": cv2.INTER_CUBIC,
        "lanczos": cv2.INTER_LANCZOS4,
    }
    if mode not in mapping:
        raise ValueError(f"Unknown interpolation mode: {value!r}")
    return mapping[mode]


def _border_flag(value: str) -> int:
    mode = str(value or "replicate").strip().lower()
    mapping = {
        "constant": cv2.BORDER_CONSTANT,
        "replicate": cv2.BORDER_REPLICATE,
        "reflect": cv2.BORDER_REFLECT,
        "reflect_101": cv2.BORDER_REFLECT_101,
    }
    if mode not in mapping:
        raise ValueError(f"Unknown border mode: {value!r}")
    return mapping[mode]


def _bounded_dimension(value: Any, *, fallback: int, maximum: int = 8192) -> int:
    try:
        raw = int(round(float(value)))
    except Exception:
        raw = int(fallback)
    return max(1, min(raw, int(maximum)))


def _signed_margin(value: Any) -> int:
    try:
        return int(round(float(value)))
    except Exception:
        return 0


def _clamped_u8_value(value: Any) -> int:
    try:
        return int(max(0, min(int(value or 0), 255)))
    except Exception:
        return 0


def _border_value_for_image(img: np.ndarray, value: Any) -> int | tuple[int, ...]:
    clamped = _clamped_u8_value(value)
    if isinstance(img, np.ndarray) and img.ndim == 3:
        return tuple(clamped for _channel in range(int(img.shape[2])))
    return clamped


def _float_param(value: Any, *, fallback: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        result = float(value)
    except Exception:
        result = float(fallback)
    if minimum is not None:
        result = max(float(minimum), result)
    if maximum is not None:
        result = min(float(maximum), result)
    return result


def _deskew_precision_steps(value: str) -> tuple[float, float]:
    mode = str(value or "balanced").strip().lower()
    if mode == "fast":
        return 1.0, 0.25
    if mode == "precise":
        return 0.5, 0.05
    if mode != "balanced":
        raise ValueError(f"Unknown deskew precision: {value!r}")
    return 1.0, 0.1


def _deskew_foreground_mask(
    src: np.ndarray,
    *,
    foreground_mode: str = "auto",
) -> tuple[np.ndarray, dict[str, Any]]:
    gray = src if src.ndim == 2 else cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    mode = str(foreground_mode or "auto").strip().lower()
    if mode not in {"auto", "dark_on_light", "light_on_dark"}:
        raise ValueError(f"Unknown foreground_mode: {foreground_mode!r}")

    if mode == "auto":
        border = np.concatenate(
            [
                gray[0, :],
                gray[-1, :],
                gray[:, 0],
                gray[:, -1],
            ]
        )
        bg_median = float(np.median(border)) if border.size else float(np.median(gray))
        mode = "dark_on_light" if bg_median >= 127.0 else "light_on_dark"
    else:
        bg_median = float(np.median(gray))

    threshold_flag = cv2.THRESH_BINARY_INV if mode == "dark_on_light" else cv2.THRESH_BINARY
    _threshold, mask = cv2.threshold(gray, 0, 255, threshold_flag | cv2.THRESH_OTSU)
    return mask, {
        "foreground_mode": mode,
        "background_median": bg_median,
        "threshold_mode": f"otsu_{mode}",
    }


def _deskew_projection_score(mask: np.ndarray, angle: float) -> float:
    height, width = mask.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, float(angle), 1.0).astype(np.float64)
    rotated = cv2.warpAffine(
        mask,
        matrix,
        (int(width), int(height)),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    rows = rotated.astype(np.float32).sum(axis=1)
    if rows.size < 2:
        return 0.0
    diff = np.diff(rows)
    return float(np.sum(diff * diff))


def _projection_deskew_angle(
    mask: np.ndarray,
    *,
    max_angle: float,
    precision: str,
) -> tuple[float, dict[str, Any]]:
    coarse_step, fine_step = _deskew_precision_steps(precision)
    safe_max = max(float(max_angle), fine_step)
    coarse_angles = np.arange(-safe_max, safe_max + coarse_step * 0.5, coarse_step)
    coarse_scores = np.array(
        [_deskew_projection_score(mask, float(angle)) for angle in coarse_angles],
        dtype=np.float64,
    )
    if coarse_scores.size == 0:
        return 0.0, {"score_peak": 0.0, "score_baseline": 0.0, "confidence": 0.0}

    best_idx = int(np.argmax(coarse_scores))
    coarse_best = float(coarse_angles[best_idx])
    fine_start = max(-safe_max, coarse_best - coarse_step)
    fine_stop = min(safe_max, coarse_best + coarse_step)
    fine_angles = np.arange(fine_start, fine_stop + fine_step * 0.5, fine_step)
    fine_scores = np.array(
        [_deskew_projection_score(mask, float(angle)) for angle in fine_angles],
        dtype=np.float64,
    )
    fine_best_idx = int(np.argmax(fine_scores)) if fine_scores.size else best_idx
    best_angle = float(fine_angles[fine_best_idx]) if fine_scores.size else coarse_best
    score_peak = float(fine_scores[fine_best_idx]) if fine_scores.size else float(coarse_scores[best_idx])
    score_baseline = float(np.median(fine_scores)) if fine_scores.size else float(np.median(coarse_scores))
    confidence = score_peak / max(score_baseline, 1.0)
    return best_angle, {
        "score_peak": score_peak,
        "score_baseline": score_baseline,
        "confidence": float(confidence),
        "coarse_step": float(coarse_step),
        "fine_step": float(fine_step),
    }


def _normalize_axis_angle(angle: float) -> float:
    return float(((float(angle) + 45.0) % 90.0) - 45.0)


def _weighted_median(values: list[float], weights: list[float]) -> float:
    if not values:
        return 0.0
    order = np.argsort(np.asarray(values, dtype=np.float64))
    sorted_values = np.asarray(values, dtype=np.float64)[order]
    sorted_weights = np.asarray(weights, dtype=np.float64)[order]
    cumulative = np.cumsum(sorted_weights)
    cutoff = float(sorted_weights.sum()) * 0.5
    index = int(np.searchsorted(cumulative, cutoff, side="left"))
    return float(sorted_values[min(index, sorted_values.size - 1)])


def _hough_deskew_angle(
    src: np.ndarray,
    *,
    max_angle: float,
) -> tuple[float, dict[str, Any]]:
    gray = src if src.ndim == 2 else cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    height, width = gray.shape[:2]
    min_len = max(12, min(height, width) // 4)
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180.0,
        threshold=max(12, min_len // 2),
        minLineLength=min_len,
        maxLineGap=max(4, min_len // 3),
    )
    if lines is None:
        return 0.0, {
            "confidence": 0.0,
            "hough_line_count": 0,
            "hough_used_line_count": 0,
            "hough_angle_std": 0.0,
        }

    angles: list[float] = []
    weights: list[float] = []
    for item in lines.reshape(-1, 4):
        x1, y1, x2, y2 = (float(value) for value in item)
        length = float(np.hypot(x2 - x1, y2 - y1))
        if length < min_len:
            continue
        raw_angle = float(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        axis_angle = _normalize_axis_angle(raw_angle)
        if abs(axis_angle) <= float(max_angle):
            angles.append(axis_angle)
            weights.append(length)

    if len(angles) < 3:
        return 0.0, {
            "confidence": 0.0,
            "hough_line_count": int(len(lines.reshape(-1, 4))),
            "hough_used_line_count": int(len(angles)),
            "hough_angle_std": 0.0,
        }

    median_skew = _weighted_median(angles, weights)
    angle_std = float(np.std(np.asarray(angles, dtype=np.float64)))
    confidence = max(0.0, min(5.0, len(angles) / max(angle_std + 1.0, 1.0)))
    return float(median_skew), {
        "confidence": float(confidence),
        "hough_line_count": int(len(lines.reshape(-1, 4))),
        "hough_used_line_count": int(len(angles)),
        "hough_angle_median": float(median_skew),
        "hough_angle_std": angle_std,
        "hough_total_weight": float(sum(weights)),
    }


def to_grayscale_image(img: np.ndarray, *, keep_channels: bool = True) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    if src.ndim == 2:
        gray = src
    elif src.ndim == 3:
        gray = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    else:
        raise ValueError(f"Unsupported image shape for grayscale: {src.shape!r}")
    out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR) if keep_channels else gray
    metrics = _metrics("grayscale", out)
    metrics["keep_channels"] = bool(keep_channels)
    return out, metrics


def adjust_brightness_contrast(
    img: np.ndarray,
    *,
    alpha: float = 1.0,
    beta: int = 0,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    out = np.clip(src.astype(np.float32) * float(alpha) + float(beta), 0, 255).astype(np.uint8)
    metrics = _metrics("brightness_contrast", out)
    metrics["alpha"] = float(alpha)
    metrics["beta"] = int(beta)
    return out, metrics


def apply_gamma(img: np.ndarray, *, gamma: float = 1.0) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    safe_gamma = max(float(gamma or 1.0), 0.01)
    table = np.array(
        [((value / 255.0) ** safe_gamma) * 255.0 for value in range(256)],
        dtype=np.float32,
    )
    out = cv2.LUT(src, np.clip(table, 0, 255).astype(np.uint8))
    metrics = _metrics("gamma", out)
    metrics["gamma"] = safe_gamma
    metrics["gamma_convention"] = "opencv_exponent"
    return out, metrics


def gaussian_blur(
    img: np.ndarray,
    *,
    kernel: int = 3,
    sigma: float = 0.0,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    k = _odd_kernel(kernel, minimum=1)
    out = src.copy() if k <= 1 else cv2.GaussianBlur(src, (k, k), float(sigma or 0.0))
    metrics = _metrics("gaussian_blur", out)
    metrics["kernel"] = int(k)
    metrics["sigma"] = float(sigma or 0.0)
    return out, metrics


def median_blur(img: np.ndarray, *, kernel: int = 3) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    k = _odd_kernel(kernel, minimum=1)
    out = src.copy() if k <= 1 else cv2.medianBlur(src, k)
    metrics = _metrics("median_blur", out)
    metrics["kernel"] = int(k)
    return out, metrics


def apply_clahe(
    img: np.ndarray,
    *,
    color_mode: str = "lab_l",
    clip_limit: float = 2.0,
    tile_grid: int = 8,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    src = _as_uint8_image(img)
    grid = max(int(tile_grid or 8), 2)
    clahe = cv2.createCLAHE(
        clipLimit=max(float(clip_limit or 0.1), 0.1),
        tileGridSize=(grid, grid),
    )
    mode = str(color_mode or "lab_l").strip().lower()
    if mode not in {"lab_l", "gray"}:
        raise ValueError("CLAHE color_mode must be 'lab_l' or 'gray'")
    if src.ndim == 2 or mode == "gray":
        gray = src if src.ndim == 2 else cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
        out = cv2.cvtColor(clahe.apply(gray), cv2.COLOR_GRAY2BGR) if src.ndim == 3 else clahe.apply(gray)
    elif src.ndim == 3 and src.shape[2] == 3:
        lab = cv2.cvtColor(src, cv2.COLOR_BGR2LAB)
        l_channel, a_channel, b_channel = cv2.split(lab)
        out = cv2.cvtColor(cv2.merge((clahe.apply(l_channel), a_channel, b_channel)), cv2.COLOR_LAB2BGR)
    else:
        raise ValueError(f"Unsupported image shape for CLAHE: {src.shape!r}")
    metrics = _metrics("clahe", out)
    metrics["color_mode"] = mode
    metrics["clip_limit"] = float(clip_limit or 0.1)
    metrics["tile_grid"] = int(grid)
    return out, metrics


def resize_image(
    img: np.ndarray,
    *,
    mode: str = "scale",
    scale: float = 1.0,
    width: int = 0,
    height: int = 0,
    interpolation: str = "area_or_cubic",
) -> tuple[np.ndarray, Dict[str, Any], np.ndarray]:
    src = _as_uint8_image(img)
    src_h, src_w = int(src.shape[0]), int(src.shape[1])
    requested_mode = str(mode or "scale").strip().lower()
    if requested_mode not in {"scale", "fit_width", "fit_height", "fit_box", "exact"}:
        raise ValueError(f"Unknown resize mode: {mode!r}")

    safe_scale = max(float(scale or 1.0), 0.01)
    target_w = int(width or 0)
    target_h = int(height or 0)

    if requested_mode == "scale":
        out_w = _bounded_dimension(round(src_w * safe_scale), fallback=src_w)
        out_h = _bounded_dimension(round(src_h * safe_scale), fallback=src_h)
    elif requested_mode == "fit_width":
        out_w = _bounded_dimension(target_w, fallback=src_w)
        factor = out_w / max(float(src_w), 1.0)
        out_h = _bounded_dimension(round(src_h * factor), fallback=src_h)
    elif requested_mode == "fit_height":
        out_h = _bounded_dimension(target_h, fallback=src_h)
        factor = out_h / max(float(src_h), 1.0)
        out_w = _bounded_dimension(round(src_w * factor), fallback=src_w)
    elif requested_mode == "fit_box":
        box_w = _bounded_dimension(target_w, fallback=src_w) if target_w > 0 else src_w
        box_h = _bounded_dimension(target_h, fallback=src_h) if target_h > 0 else src_h
        factor = min(box_w / max(float(src_w), 1.0), box_h / max(float(src_h), 1.0))
        out_w = _bounded_dimension(round(src_w * factor), fallback=src_w)
        out_h = _bounded_dimension(round(src_h * factor), fallback=src_h)
    else:
        out_w = _bounded_dimension(target_w, fallback=round(src_w * safe_scale))
        out_h = _bounded_dimension(target_h, fallback=round(src_h * safe_scale))

    scale_x = out_w / max(float(src_w), 1.0)
    scale_y = out_h / max(float(src_h), 1.0)
    transform = np.array(
        [[scale_x, 0.0, 0.0], [0.0, scale_y, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    if out_w == src_w and out_h == src_h:
        out = src.copy()
    else:
        out = cv2.resize(
            src,
            (int(out_w), int(out_h)),
            interpolation=_interpolation_flag(interpolation, scale_x=scale_x, scale_y=scale_y),
        )
    metrics = _metrics("resize", out)
    metrics.update(
        {
            "mode": requested_mode,
            "scale_x": float(scale_x),
            "scale_y": float(scale_y),
            "width": int(out_w),
            "height": int(out_h),
            "interpolation": str(interpolation or "area_or_cubic"),
            "changes_geometry": bool(out_w != src_w or out_h != src_h),
        }
    )
    return out, metrics, transform


def crop_pad_image(
    img: np.ndarray,
    *,
    left: int = 0,
    top: int = 0,
    right: int = 0,
    bottom: int = 0,
    pad_mode: str = "constant",
    pad_value: int = 0,
) -> tuple[np.ndarray, Dict[str, Any], np.ndarray]:
    src = _as_uint8_image(img)
    src_h, src_w = int(src.shape[0]), int(src.shape[1])
    margins = {
        "left": _signed_margin(left),
        "top": _signed_margin(top),
        "right": _signed_margin(right),
        "bottom": _signed_margin(bottom),
    }
    crop_left = max(margins["left"], 0)
    crop_top = max(margins["top"], 0)
    crop_right = max(margins["right"], 0)
    crop_bottom = max(margins["bottom"], 0)
    crop_left = min(crop_left, max(src_w - 1, 0))
    crop_right = min(crop_right, max(src_w - crop_left - 1, 0))
    crop_top = min(crop_top, max(src_h - 1, 0))
    crop_bottom = min(crop_bottom, max(src_h - crop_top - 1, 0))

    pad_left = max(-margins["left"], 0)
    pad_top = max(-margins["top"], 0)
    pad_right = max(-margins["right"], 0)
    pad_bottom = max(-margins["bottom"], 0)

    cropped = src[crop_top : src_h - crop_bottom, crop_left : src_w - crop_right]
    if any((pad_left, pad_top, pad_right, pad_bottom)):
        out = cv2.copyMakeBorder(
            cropped,
            pad_top,
            pad_bottom,
            pad_left,
            pad_right,
            _border_flag(pad_mode),
            value=_border_value_for_image(cropped, pad_value),
        )
    else:
        out = cropped.copy()

    transform = np.array(
        [
            [1.0, 0.0, float(-crop_left + pad_left)],
            [0.0, 1.0, float(-crop_top + pad_top)],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    metrics = _metrics("crop_pad", out)
    metrics.update(
        {
            "left": margins["left"],
            "top": margins["top"],
            "right": margins["right"],
            "bottom": margins["bottom"],
            "crop_left": int(crop_left),
            "crop_top": int(crop_top),
            "crop_right": int(crop_right),
            "crop_bottom": int(crop_bottom),
            "pad_left": int(pad_left),
            "pad_top": int(pad_top),
            "pad_right": int(pad_right),
            "pad_bottom": int(pad_bottom),
            "pad_mode": str(pad_mode or "constant"),
            "pad_value": _clamped_u8_value(pad_value),
            "changes_geometry": bool(
                out.shape[:2] != src.shape[:2]
                or not np.allclose(transform, _identity_transform())
            ),
        }
    )
    return out, metrics, transform


def rotate_image(
    img: np.ndarray,
    *,
    angle: float = 0.0,
    expand_canvas: bool = True,
    interpolation: str = "linear",
    border_mode: str = "replicate",
    border_value: int = 0,
) -> tuple[np.ndarray, Dict[str, Any], np.ndarray]:
    src = _as_uint8_image(img)
    src_h, src_w = int(src.shape[0]), int(src.shape[1])
    safe_angle = float(angle or 0.0)
    if abs(safe_angle) < 1e-9:
        metrics = _metrics("rotate", src)
        metrics.update(
            {
                "angle": 0.0,
                "expand_canvas": bool(expand_canvas),
                "interpolation": str(interpolation or "linear"),
                "border_mode": str(border_mode or "replicate"),
                "border_value": _clamped_u8_value(border_value),
                "changes_geometry": False,
            }
        )
        return src.copy(), metrics, _identity_transform()

    center = (src_w / 2.0, src_h / 2.0)
    matrix = cv2.getRotationMatrix2D(center, safe_angle, 1.0).astype(np.float64)
    out_w = src_w
    out_h = src_h
    if bool(expand_canvas):
        corners = np.array(
            [[0.0, 0.0], [float(src_w), 0.0], [float(src_w), float(src_h)], [0.0, float(src_h)]],
            dtype=np.float64,
        )
        mapped = np.column_stack([corners, np.ones((4, 1), dtype=np.float64)]) @ matrix.T
        min_xy = np.min(mapped, axis=0)
        max_xy = np.max(mapped, axis=0)
        out_w = _bounded_dimension(np.ceil(max_xy[0] - min_xy[0]), fallback=src_w)
        out_h = _bounded_dimension(np.ceil(max_xy[1] - min_xy[1]), fallback=src_h)
        matrix[0, 2] -= min_xy[0]
        matrix[1, 2] -= min_xy[1]

    out = cv2.warpAffine(
        src,
        matrix,
        (int(out_w), int(out_h)),
        flags=_interpolation_flag(interpolation),
        borderMode=_border_flag(border_mode),
        borderValue=_border_value_for_image(src, border_value),
    )
    transform = _homogeneous(matrix)
    metrics = _metrics("rotate", out)
    metrics.update(
        {
            "angle": float(safe_angle),
            "expand_canvas": bool(expand_canvas),
            "interpolation": str(interpolation or "linear"),
            "border_mode": str(border_mode or "replicate"),
            "border_value": _clamped_u8_value(border_value),
            "changes_geometry": True,
        }
    )
    return out, metrics, transform


def deskew_image(
    img: np.ndarray,
    *,
    algorithm: str = "projection_profile",
    max_angle: float = 7.0,
    precision: str = "balanced",
    foreground_mode: str = "auto",
    min_confidence: float = 1.25,
    min_angle_to_apply: float = 0.15,
    expand_canvas: bool = True,
    interpolation: str = "linear",
    border_mode: str = "constant",
    border_value: int = 255,
) -> tuple[np.ndarray, Dict[str, Any], np.ndarray]:
    src = _as_uint8_image(img)
    src_h, src_w = int(src.shape[0]), int(src.shape[1])
    normalized_algorithm = str(algorithm or "projection_profile").strip().lower()
    if normalized_algorithm not in {"projection_profile", "hough_lines"}:
        raise ValueError(f"Unknown deskew algorithm: {algorithm!r}")

    safe_max_angle = _float_param(max_angle, fallback=7.0, minimum=0.0, maximum=45.0)
    safe_min_confidence = _float_param(min_confidence, fallback=1.25, minimum=1.0, maximum=5.0)
    safe_min_angle = _float_param(min_angle_to_apply, fallback=0.15, minimum=0.0, maximum=5.0)
    base_metrics = _metrics("deskew", src)
    base_metrics.update(
        {
            "algorithm": normalized_algorithm,
            "status": "skipped",
            "skip_reason": "",
            "detected_angle": 0.0,
            "applied_angle": 0.0,
            "max_angle": float(safe_max_angle),
            "confidence": 0.0,
            "min_confidence": float(safe_min_confidence),
            "min_angle_to_apply": float(safe_min_angle),
            "precision": str(precision or "balanced"),
            "foreground_mode": str(foreground_mode or "auto"),
            "expand_canvas": bool(expand_canvas),
            "interpolation": str(interpolation or "linear"),
            "border_mode": str(border_mode or "constant"),
            "border_value": _clamped_u8_value(border_value),
            "changes_geometry": False,
        }
    )

    def _skip(reason: str, extra: dict[str, Any] | None = None) -> tuple[np.ndarray, Dict[str, Any], np.ndarray]:
        metrics = dict(base_metrics)
        metrics["skip_reason"] = str(reason or "unsafe")
        if extra:
            metrics.update(extra)
        return src.copy(), metrics, _identity_transform()

    if src_h < 32 or src_w < 32:
        return _skip("roi_too_small")
    if safe_max_angle <= 0.0:
        return _skip("max_angle_zero")

    if normalized_algorithm == "projection_profile":
        mask, mask_metrics = _deskew_foreground_mask(src, foreground_mode=foreground_mode)
        foreground_pixels = int(np.count_nonzero(mask))
        foreground_ratio = float(foreground_pixels / max(mask.size, 1))
        if foreground_pixels < max(12, int(mask.size * 0.001)):
            return _skip(
                "too_few_foreground_pixels",
                {
                    **mask_metrics,
                    "foreground_pixels": foreground_pixels,
                    "foreground_ratio": foreground_ratio,
                },
            )
        if foreground_ratio > 0.65:
            return _skip(
                "foreground_ratio_too_high",
                {
                    **mask_metrics,
                    "foreground_pixels": foreground_pixels,
                    "foreground_ratio": foreground_ratio,
                },
            )
        detected_angle, detect_metrics = _projection_deskew_angle(
            mask,
            max_angle=safe_max_angle,
            precision=precision,
        )
        detect_metrics.update(mask_metrics)
        detect_metrics["foreground_pixels"] = foreground_pixels
        detect_metrics["foreground_ratio"] = foreground_ratio
    else:
        detected_angle, detect_metrics = _hough_deskew_angle(
            src,
            max_angle=safe_max_angle,
        )

    confidence = float(detect_metrics.get("confidence", 0.0) or 0.0)
    if not np.isfinite(detected_angle) or abs(float(detected_angle)) > safe_max_angle + 1e-6:
        return _skip("angle_out_of_range", detect_metrics)
    if confidence < safe_min_confidence:
        return _skip("low_confidence", detect_metrics)
    if abs(float(detected_angle)) < safe_min_angle:
        return _skip("angle_below_minimum", detect_metrics)

    out, rotate_metrics, transform = rotate_image(
        src,
        angle=float(detected_angle),
        expand_canvas=bool(expand_canvas),
        interpolation=interpolation,
        border_mode=border_mode,
        border_value=_clamped_u8_value(border_value),
    )
    metrics = _metrics("deskew", out)
    metrics.update(base_metrics)
    metrics.update(detect_metrics)
    metrics.update(
        {
            "shape": tuple(int(part) for part in out.shape),
            "status": "applied",
            "skip_reason": "",
            "detected_angle": float(detected_angle),
            "applied_angle": float(detected_angle),
            "confidence": confidence,
            "changes_geometry": bool(rotate_metrics.get("changes_geometry", True)),
        }
    )
    return out, metrics, transform
