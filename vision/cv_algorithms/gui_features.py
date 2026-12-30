from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Sequence

import cv2
import numpy as np

from vision import template_compute


def as_uint8_image(img: np.ndarray) -> np.ndarray:
    if not isinstance(img, np.ndarray) or img.size == 0:
        raise ValueError("Expected a non-empty numpy image")
    if img.ndim not in (2, 3):
        raise ValueError(f"Expected HxW or HxWxC image, got shape {img.shape!r}")
    if img.ndim == 3 and img.shape[2] not in (3, 4):
        raise ValueError(f"Expected BGR/BGRA image, got {img.shape[2]} channels")
    if img.dtype != np.uint8:
        raise TypeError(f"Expected uint8 image, got {img.dtype}")
    return np.ascontiguousarray(img) if not img.flags["C_CONTIGUOUS"] else img


def load_image(path: str | Path) -> np.ndarray:
    text = str(path or "").strip()
    if not text:
        raise ValueError("Image path is empty")
    # cv2.imread cannot open non-ASCII paths on Windows, so decode the bytes.
    try:
        data = np.frombuffer(Path(text).read_bytes(), dtype=np.uint8)
    except OSError as exc:
        raise ValueError(f"Failed to load image: {text}") from exc
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
    if image is None or image.size == 0:
        raise ValueError(f"Failed to load image: {text}")
    return as_uint8_image(image)


def _to_bgr(img: np.ndarray) -> np.ndarray:
    src = as_uint8_image(img)
    if src.ndim == 2:
        return cv2.cvtColor(src, cv2.COLOR_GRAY2BGR)
    if src.shape[2] == 4:
        return cv2.cvtColor(src, cv2.COLOR_BGRA2BGR)
    return src


def _to_gray(img: np.ndarray) -> np.ndarray:
    src = as_uint8_image(img)
    if src.ndim == 2:
        return src
    if src.shape[2] == 4:
        return cv2.cvtColor(src, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)


def _clip_box_xyxy(
    box: Sequence[float],
    width: int,
    height: int,
) -> list[int] | None:
    x1, y1, x2, y2 = [float(value) for value in tuple(box)[:4]]
    x1 = max(0.0, min(x1, float(width)))
    y1 = max(0.0, min(y1, float(height)))
    x2 = max(0.0, min(x2, float(width)))
    y2 = max(0.0, min(y2, float(height)))
    if x2 <= x1 or y2 <= y1:
        return None
    return [int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))]


def _bbox_area(box: Sequence[float]) -> float:
    if len(box) < 4:
        return 0.0
    return max(0.0, float(box[2]) - float(box[0])) * max(0.0, float(box[3]) - float(box[1]))


def _bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ax1, ay1, ax2, ay2 = [float(value) for value in tuple(a)[:4]]
    bx1, by1, bx2, by2 = [float(value) for value in tuple(b)[:4]]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    return float(inter / max(_bbox_area(a) + _bbox_area(b) - inter, 1e-9))


def _nms(items: list[dict[str, Any]], iou_threshold: float, limit: int) -> list[dict[str, Any]]:
    if not items:
        return []
    threshold = max(0.0, min(float(iou_threshold), 1.0))
    remaining = sorted(items, key=lambda item: float(item.get("score", 0.0) or 0.0), reverse=True)
    kept: list[dict[str, Any]] = []
    while remaining and (limit <= 0 or len(kept) < limit):
        current = remaining.pop(0)
        kept.append(current)
        current_box = current.get("bbox") or ()
        remaining = [
            item
            for item in remaining
            if _bbox_iou(current_box, item.get("bbox") or ()) <= threshold
        ]
    return kept


def _item(
    *,
    source: str,
    role: str,
    bbox: Sequence[float],
    score: float,
    index: int,
    **extra: Any,
) -> dict[str, Any]:
    payload = {
        "id": f"{source}_{index:03d}",
        "source": source,
        "role": role,
        "label": role,
        "bbox": [int(round(float(v))) for v in tuple(bbox)[:4]],
        "bbox_format": "xyxy",
        "score": float(max(0.0, min(float(score), 1.0))),
    }
    payload.update(extra)
    return payload


def mask_from_boxes(shape: Sequence[int], boxes: Iterable[Sequence[float]]) -> np.ndarray:
    height, width = int(shape[0]), int(shape[1])
    mask = np.zeros((height, width), dtype=np.uint8)
    for box in boxes:
        clipped = _clip_box_xyxy(box, width, height)
        if clipped is None:
            continue
        x1, y1, x2, y2 = clipped
        cv2.rectangle(mask, (x1, y1), (max(x1, x2 - 1), max(y1, y2 - 1)), 255, -1)
    return mask


def contour_features(contour: np.ndarray) -> dict[str, Any]:
    area = float(cv2.contourArea(contour))
    perimeter = float(cv2.arcLength(contour, True))
    x, y, w, h = cv2.boundingRect(contour)
    extent = area / max(float(w * h), 1.0)
    hull = cv2.convexHull(contour)
    hull_area = float(cv2.contourArea(hull))
    solidity = area / max(hull_area, 1.0)
    circularity = 0.0 if perimeter <= 0.0 else float(4.0 * np.pi * area / (perimeter * perimeter))
    epsilon = 0.025 * perimeter
    approx = cv2.approxPolyDP(contour, epsilon, True) if perimeter > 0.0 else contour
    return {
        "area": area,
        "perimeter": perimeter,
        "bbox": [int(x), int(y), int(x + w), int(y + h)],
        "width": int(w),
        "height": int(h),
        "aspect_ratio": float(w / max(float(h), 1.0)),
        "extent": float(extent),
        "solidity": float(solidity),
        "circularity": float(circularity),
        "vertices": int(len(approx)),
    }


def _role_from_shape(features: dict[str, Any], image_shape: Sequence[int]) -> str:
    width = max(float(features.get("width", 0) or 0), 1.0)
    height = max(float(features.get("height", 0) or 0), 1.0)
    aspect = float(features.get("aspect_ratio", width / height) or 0.0)
    circularity = float(features.get("circularity", 0.0) or 0.0)
    extent = float(features.get("extent", 0.0) or 0.0)
    vertices = int(features.get("vertices", 0) or 0)
    area_ratio = float(features.get("area", 0.0) or 0.0) / max(
        float(int(image_shape[0]) * int(image_shape[1])),
        1.0,
    )
    if aspect >= 6.0 or aspect <= 0.16:
        return "separator"
    if 0.75 <= aspect <= 1.35 and circularity >= 0.65:
        return "round_control"
    if 0.75 <= aspect <= 1.35 and 0.55 <= extent <= 1.05 and vertices in {4, 5}:
        return "checkbox_or_icon"
    if vertices in {4, 5} and 0.35 <= extent <= 1.05:
        return "rect_control"
    if area_ratio <= 0.01:
        return "icon_glyph"
    return "shape"


def threshold_gui_foreground(
    img: np.ndarray,
    *,
    blur: int = 3,
    adaptive: bool = False,
) -> tuple[np.ndarray, dict[str, Any]]:
    gray = _to_gray(img)
    k = max(0, int(blur or 0))
    if k > 0:
        if k % 2 == 0:
            k += 1
        gray = cv2.GaussianBlur(gray, (k, k), 0)
    if adaptive:
        mask = cv2.adaptiveThreshold(
            gray,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            15,
            2,
        )
        method = "adaptive"
    else:
        _threshold, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        method = "otsu"
    coverage = float(np.count_nonzero(mask) / max(mask.size, 1))
    if coverage > 0.5:
        mask = 255 - mask
        coverage = float(np.count_nonzero(mask) / max(mask.size, 1))
        polarity = "inverted"
    else:
        polarity = "normal"
    return mask.astype(np.uint8, copy=False), {
        "threshold_method": method,
        "threshold_polarity": polarity,
        "threshold_coverage": coverage,
    }


@dataclass(frozen=True, slots=True)
class TemplateMatchInputs:
    source: np.ndarray
    template: np.ndarray
    alpha_mask: np.ndarray | None
    search: np.ndarray
    method_key: str
    cv_method: int
    use_edges: bool


def _checked_cv(operation, *args, checkpoint=None, **kwargs):
    if checkpoint is not None:
        checkpoint()
    result = operation(*args, **kwargs)
    if checkpoint is not None:
        checkpoint()
    return result


def prepare_template_match_inputs(
    img: np.ndarray,
    template: np.ndarray,
    method: str,
    use_edges: bool,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> TemplateMatchInputs:
    """Shared pixel preparation; callers own input freezing and admission."""
    src = _checked_cv(_to_bgr, img, checkpoint=checkpoint)
    raw = as_uint8_image(template)
    alpha = raw[:, :, 3] if raw.ndim == 3 and raw.shape[2] == 4 else None
    tmpl = _checked_cv(_to_bgr, raw, checkpoint=checkpoint)
    method_key = str(method or "ccoeff_normed").strip().lower()
    methods = {"ccoeff_normed": cv2.TM_CCOEFF_NORMED,
               "ccorr_normed": cv2.TM_CCORR_NORMED,
               "sqdiff_normed": cv2.TM_SQDIFF_NORMED}
    if method_key not in methods:
        raise ValueError(f"Unknown template matching method: {method!r}")
    search = _checked_cv(_to_gray, src, checkpoint=checkpoint) if use_edges else src
    if use_edges:
        search = _checked_cv(cv2.Canny, search, 50, 150, checkpoint=checkpoint)
    return TemplateMatchInputs(src, tmpl, alpha, search, method_key, methods[method_key], use_edges)


def prepare_template_match_scale(inputs: TemplateMatchInputs, size, *, checkpoint=None):
    resized = _checked_cv(cv2.resize, inputs.template, size,
                          interpolation=cv2.INTER_AREA, checkpoint=checkpoint)
    tmpl = _checked_cv(_to_gray, resized, checkpoint=checkpoint) if inputs.use_edges else resized
    if inputs.use_edges:
        tmpl = _checked_cv(cv2.Canny, tmpl, 50, 150, checkpoint=checkpoint)
    mask = None if inputs.use_edges else scaled_template_mask(
        inputs.alpha_mask, inputs.method_key, size, checkpoint=checkpoint)
    return tmpl, mask


def scaled_template_mask(alpha, method_key, size, *, checkpoint=None):
    """The uint8 support mask used by both matching and position verification."""
    if alpha is None or method_key not in {"ccorr_normed", "sqdiff_normed"}:
        return None
    return _checked_cv(cv2.resize, alpha, size, interpolation=cv2.INTER_NEAREST, checkpoint=checkpoint)


def template_has_contrast(template: np.ndarray, mask: np.ndarray | None = None) -> bool:
    """False for one colour over the compared pixels: it has no normalized correlation.

    OpenCV answers 1 at every position there, which would pass every threshold.
    """
    pixels = template.reshape(-1, *template.shape[2:]) if mask is None else template[mask > 0]
    return bool(pixels.size and np.any(pixels != pixels[0]))


def template_response_map(inputs: TemplateMatchInputs, template, mask, *, checkpoint=None):
    if mask is None and inputs.cv_method == cv2.TM_CCOEFF_NORMED:
        if not template_has_contrast(template):  # it matches nothing
            rows, columns = (inputs.search.shape[axis] - template.shape[axis] + 1 for axis in (0, 1))
            return np.zeros((rows, columns), dtype=np.float32)
        # Plain colour correlation may run on the device selected for this process.
        compute = template_compute.active()
        if compute is not None:
            scores = _checked_cv(compute.scores, inputs.search, template, checkpoint=checkpoint)
            if scores is not None:
                return scores
    result = _checked_cv(cv2.matchTemplate, inputs.search, template, inputs.cv_method,
                        mask=mask, checkpoint=checkpoint)
    return 1.0 - result if inputs.cv_method == cv2.TM_SQDIFF_NORMED else result


UNDEFINED_TEMPLATE_SCORE = -1.0  # below every admissible threshold


def defined_template_scores(scores: np.ndarray) -> tuple[np.ndarray, int]:
    """Scores with undefined positions made non-matching, and the number of such positions.

    Normalized matching with a mask divides by the energy of the image pixels under the
    mask. Where all of them are zero (a black area) OpenCV returns NaN, or +/-inf from
    rounding in the numerator, and an infinite score passes every threshold. Such a
    position holds no evidence of the template, so it is no match at any threshold -
    the decision OpenCV's unmasked path makes itself for a zero denominator.
    """
    defined = np.isfinite(scores)
    undefined = int(scores.size - np.count_nonzero(defined))
    if undefined:
        scores = np.where(defined, scores, np.float32(UNDEFINED_TEMPLATE_SCORE))
    return scores, undefined


SEARCH_TILE_PX = 640  # side of one search tile of the outward search, before the template overlap


def outward_search_tiles(width, height, template_w, template_h, point, region=None, tile=None):
    """Tiles of the search area ordered outwards from ``point``, grouped in rings.

    The first group is the tile centred on the expected place; each next ring holds the
    tiles one step farther (a square spiral), so the likeliest places are searched first
    and the rings together cover every position of the area exactly once. Returns a list
    of rings; a tile is ``(x1, y1, x2, y2)`` of image pixels including the template overlap.
    """
    left, top, right, bottom = (0, 0, width, height) if region is None else region
    left, top = max(0, int(left)), max(0, int(top))
    right, bottom = min(width, int(right)), min(height, int(bottom))
    if right - left < template_w or bottom - top < template_h:
        return []
    step = max(int(SEARCH_TILE_PX if tile is None else tile), template_w, template_h)
    # Top-left positions of the template; the grid is anchored so that one cell is centred on the point.
    last_x, last_y = right - template_w, bottom - template_h
    px = min(max(int(point[0]) - template_w // 2, left), last_x)
    py = min(max(int(point[1]) - template_h // 2, top), last_y)
    origin_x, origin_y = px - step // 2, py - step // 2
    first_col, last_col = (left - origin_x) // step, (last_x - origin_x) // step
    first_row, last_row = (top - origin_y) // step, (last_y - origin_y) // step
    rings: dict[int, list[tuple[int, int, int, int]]] = {}
    for row in range(first_row, last_row + 1):
        for col in range(first_col, last_col + 1):
            x1 = max(left, origin_x + col * step)
            y1 = max(top, origin_y + row * step)
            x2 = min(last_x, origin_x + (col + 1) * step - 1)
            y2 = min(last_y, origin_y + (row + 1) * step - 1)
            if x2 < x1 or y2 < y1:
                continue
            rings.setdefault(max(abs(col), abs(row)), []).append((x1, y1, x2 + template_w, y2 + template_h))
    return [rings[index] for index in sorted(rings)]


def template_match(
    img: np.ndarray,
    template: np.ndarray,
    *,
    method: str = "ccoeff_normed",
    threshold: float = 0.85,
    scale_min: float = 1.0,
    scale_max: float = 1.0,
    scale_steps: int = 1,
    use_edges: bool = False,
    nms_iou: float = 0.25,
    top_k: int = 20,
    search_point: tuple[int, int] | None = None,
    search_region: tuple[int, int, int, int] | None = None,
) -> tuple[list[dict[str, Any]], np.ndarray, dict[str, Any]]:
    """Match a template; optionally search outwards from an expected place.

    ``search_region`` (x1, y1, x2, y2) limits where the template may be found.
    ``search_point`` is the expected centre of the match: the area is then searched in
    rings of tiles around it and the search ends with the first ring that holds a match,
    so a target near its expected place costs one small tile instead of the whole image.
    A target that is absent still costs the whole area; matches farther than the first
    matching ring are not reported.
    """
    inputs = prepare_template_match_inputs(img, template, method, use_edges)
    src, tmpl = inputs.source, inputs.template
    height, width = src.shape[:2]
    method_key = inputs.method_key
    safe_threshold = max(0.0, min(float(threshold), 1.0))
    steps = max(1, int(scale_steps or 1))
    min_scale = max(0.05, float(scale_min or 1.0))
    max_scale = max(min_scale, float(scale_max or min_scale))
    scales = np.linspace(min_scale, max_scale, steps)

    candidates: list[dict[str, Any]] = []
    best_score = 0.0
    best_scale = 0.0
    tiles_searched = 0
    undefined_scores = 0
    devices = template_compute.watch_devices()
    for scale in scales:
        scaled_w = max(1, int(round(tmpl.shape[1] * float(scale))))
        scaled_h = max(1, int(round(tmpl.shape[0] * float(scale))))
        if scaled_w > width or scaled_h > height:
            continue
        match_template, match_mask = prepare_template_match_scale(inputs, (scaled_w, scaled_h))
        if search_point is None and search_region is None:
            rings = [[(0, 0, width, height)]]
        elif search_point is None:
            left, top = max(0, int(search_region[0])), max(0, int(search_region[1]))
            right, bottom = min(width, int(search_region[2])), min(height, int(search_region[3]))
            rings = [[(left, top, right, bottom)]] if right - left >= scaled_w and bottom - top >= scaled_h else []
        else:
            rings = outward_search_tiles(width, height, scaled_w, scaled_h, search_point, search_region)
        for ring in rings:
            found_in_ring = False
            for x1, y1, x2, y2 in ring:
                tiles_searched += 1
                whole = (x1, y1, x2, y2) == (0, 0, width, height)
                tile_inputs = inputs if whole else replace(inputs, search=inputs.search[y1:y2, x1:x2])
                score_map = template_response_map(tile_inputs, match_template, match_mask)
                if score_map.size <= 0:
                    continue
                if match_mask is not None:
                    # Only the masked methods can return a score that is not a number.
                    score_map, undefined = defined_template_scores(score_map)
                    undefined_scores += undefined
                local_best = float(np.nanmax(score_map))
                if local_best > best_score:
                    best_score = local_best
                    best_scale = float(scale)
                ys, xs = np.where(score_map >= safe_threshold)
                if xs.size <= 0:
                    continue
                found_in_ring = True
                scores = score_map[ys, xs]
                order = np.argsort(scores)[::-1][: max(1, int(top_k or 20)) * 8]
                for order_index in order:
                    x = int(xs[order_index]) + x1
                    y = int(ys[order_index]) + y1
                    score = float(scores[order_index])
                    candidates.append(
                        _item(
                            source="template_match",
                            role="template_match",
                            bbox=[x, y, x + scaled_w, y + scaled_h],
                            score=score,
                            index=len(candidates),
                            scale=float(scale),
                            width=int(scaled_w),
                            height=int(scaled_h),
                        )
                    )
            if found_in_ring and search_point is not None:
                break  # the likeliest places held a match: farther rings are not searched
    detections = _nms(candidates, nms_iou, int(top_k or 20))
    for index, item in enumerate(detections):
        item["id"] = f"template_match_{index:03d}"
    mask = mask_from_boxes(src.shape[:2], [item["bbox"] for item in detections])
    metrics = {
        "method": method_key,
        "threshold": safe_threshold,
        "scale_min": float(min_scale),
        "scale_max": float(max_scale),
        "scale_steps": int(steps),
        "use_edges": bool(use_edges),
        "best_score": float(best_score),
        "best_scale": float(best_scale),
        "detections_count": int(len(detections)),
    }
    if search_point is not None or search_region is not None:
        metrics["search"] = "outward_tiles" if search_point is not None else "region"
        metrics["search_tiles"] = int(tiles_searched)
    if undefined_scores:
        # Positions where the masked score has no value (black under the mask): never a match.
        metrics["undefined_scores"] = int(undefined_scores)
    if devices:
        # Named only when a selected device computed a response map of this call.
        metrics["compute_device"] = ", ".join(sorted(devices))
    return detections, mask, metrics


def point_region_grow(
    img: np.ndarray,
    point_xy: tuple[int, int],
    *,
    color_space: str = "lab",
    tolerance: float = 18.0,
    min_area: int = 4,
    max_area_ratio: float = 0.45,
    close_k: int = 1,
) -> tuple[np.ndarray, list[np.ndarray], dict[str, Any], list[dict[str, Any]]]:
    src = _to_bgr(img)
    height, width = src.shape[:2]
    x = max(0, min(int(round(point_xy[0])), width - 1))
    y = max(0, min(int(round(point_xy[1])), height - 1))
    mode = str(color_space or "lab").strip().lower()
    if mode == "lab":
        work = cv2.cvtColor(src, cv2.COLOR_BGR2LAB)
    elif mode == "hsv":
        work = cv2.cvtColor(src, cv2.COLOR_BGR2HSV)
    elif mode == "gray":
        work = _to_gray(src)[:, :, None]
    else:
        raise ValueError(f"Unknown point grow color_space: {color_space!r}")
    seed = work[y, x].astype(np.float32)
    delta = work.astype(np.float32) - seed.reshape(1, 1, -1)
    distance = np.sqrt(np.sum(delta * delta, axis=2))
    candidate = (distance <= float(tolerance)).astype(np.uint8)
    labels_count, labels, stats, _centroids = cv2.connectedComponentsWithStats(candidate, connectivity=8)
    label = int(labels[y, x]) if labels_count > 0 else 0
    mask = np.zeros((height, width), dtype=np.uint8)
    if label > 0:
        mask[labels == label] = 255
    k = max(0, int(close_k or 0))
    if k > 1:
        kernel = np.ones((k, k), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    area = int(np.count_nonzero(mask))
    too_large = area > int(max_area_ratio * max(mask.size, 1))
    too_small = area < int(min_area or 0)
    if too_large or too_small:
        mask[:, :] = 0
    contours, _hier = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    elements: list[dict[str, Any]] = []
    if contours:
        contour = max(contours, key=cv2.contourArea)
        x1, y1, w, h = cv2.boundingRect(contour)
        score = min(1.0, max(0.0, area / max(float(width * height) * 0.08, 1.0)))
        elements.append(
            _item(
                source="point_region_grow",
                role="point_region",
                bbox=[x1, y1, x1 + w, y1 + h],
                score=score,
                index=0,
                point=[int(x), int(y)],
                color_space=mode,
            )
        )
    metrics = {
        "point_x": int(x),
        "point_y": int(y),
        "color_space": mode,
        "tolerance": float(tolerance),
        "area": int(area),
        "too_large": bool(too_large),
        "too_small": bool(too_small),
        "elements_count": int(len(elements)),
    }
    return mask, contours, metrics, elements


def analyze_shapes(
    img_shape: Sequence[int],
    contours: Iterable[np.ndarray],
    *,
    area_min: float = 4.0,
    area_max: float = 1e9,
    max_items: int = 200,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    for contour in list(contours or []):
        if contour is None:
            continue
        features = contour_features(contour)
        area = float(features.get("area", 0.0) or 0.0)
        if area < float(area_min) or area > float(area_max):
            continue
        role = _role_from_shape(features, img_shape)
        elements.append(
            _item(
                source="shape_analyze",
                role=role,
                bbox=features["bbox"],
                score=min(1.0, max(0.1, float(features.get("solidity", 0.0) or 0.0))),
                index=len(elements),
                features=features,
            )
        )
        if len(elements) >= int(max_items or 200):
            break
    return elements, {
        "elements_count": int(len(elements)),
        "area_min": float(area_min),
        "area_max": float(area_max),
    }


def contours_from_gui_image(
    img: np.ndarray,
    *,
    threshold_mode: str = "auto",
    blur: int = 3,
    area_min: float = 4.0,
) -> tuple[list[np.ndarray], np.ndarray, dict[str, Any]]:
    adaptive = str(threshold_mode or "auto").strip().lower() == "adaptive"
    mask, metrics = threshold_gui_foreground(img, blur=blur, adaptive=adaptive)
    contours, _hier = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filtered = [contour for contour in contours if cv2.contourArea(contour) >= float(area_min)]
    metrics["raw_contours_count"] = int(len(contours))
    metrics["contours_count"] = int(len(filtered))
    return filtered, mask, metrics


def line_rect_layout(
    img: np.ndarray,
    *,
    min_line_length: int = 16,
    min_rect_area: float = 36.0,
    axis_tolerance_deg: float = 12.0,
    max_items: int = 250,
) -> tuple[list[dict[str, Any]], list[np.ndarray], np.ndarray, dict[str, Any]]:
    src = _to_bgr(img)
    gray = _to_gray(src)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    height, width = gray.shape[:2]
    elements: list[dict[str, Any]] = []

    lines = None
    if hasattr(cv2, "createLineSegmentDetector"):
        try:
            detector = cv2.createLineSegmentDetector()
            lines, _widths, _prec, _nfa = detector.detect(gray)
        except Exception:
            lines = None
    if lines is None:
        hough = cv2.HoughLinesP(
            edges,
            1,
            np.pi / 180.0,
            threshold=max(8, int(min_line_length // 2)),
            minLineLength=max(4, int(min_line_length)),
            maxLineGap=max(2, int(min_line_length // 4)),
        )
        lines = hough.astype(np.float32) if hough is not None else None

    line_count = 0
    if lines is not None:
        for raw in lines.reshape(-1, 4):
            x1, y1, x2, y2 = [float(value) for value in raw]
            length = float(np.hypot(x2 - x1, y2 - y1))
            if length < float(min_line_length):
                continue
            angle = abs(float(np.degrees(np.arctan2(y2 - y1, x2 - x1))))
            axis_angle = min(angle, abs(180.0 - angle), abs(90.0 - angle))
            if axis_angle > float(axis_tolerance_deg):
                continue
            clipped = _clip_box_xyxy(
                [min(x1, x2), min(y1, y2), max(x1, x2) + 1, max(y1, y2) + 1],
                width,
                height,
            )
            if clipped is None:
                continue
            orientation = "horizontal" if abs(y2 - y1) <= abs(x2 - x1) else "vertical"
            elements.append(
                _item(
                    source="line_rect_layout",
                    role="separator",
                    bbox=clipped,
                    score=min(1.0, length / max(float(max(width, height)), 1.0)),
                    index=len(elements),
                    orientation=orientation,
                    length=length,
                )
            )
            line_count += 1
            if len(elements) >= max_items:
                break

    contours, _hier = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    rect_contours: list[np.ndarray] = []
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < float(min_rect_area):
            continue
        perimeter = float(cv2.arcLength(contour, True))
        if perimeter <= 0.0:
            continue
        approx = cv2.approxPolyDP(contour, 0.025 * perimeter, True)
        x, y, w, h = cv2.boundingRect(contour)
        if w < 3 or h < 3:
            continue
        extent = area / max(float(w * h), 1.0)
        if len(approx) < 4 or extent < 0.15:
            continue
        role = "input_box" if w >= 30 and h >= 12 and 1.8 <= w / max(float(h), 1.0) <= 20.0 else "rect_region"
        elements.append(
            _item(
                source="line_rect_layout",
                role=role,
                bbox=[x, y, x + w, y + h],
                score=min(1.0, max(0.25, extent)),
                index=len(elements),
                area=area,
                extent=extent,
                vertices=int(len(approx)),
            )
        )
        rect_contours.append(contour)
        if len(elements) >= max_items:
            break
    elements = _nms(elements, 0.85, int(max_items or 250))
    mask = mask_from_boxes(src.shape[:2], [item["bbox"] for item in elements])
    metrics = {
        "line_count": int(line_count),
        "rect_count": int(len(rect_contours)),
        "elements_count": int(len(elements)),
        "min_line_length": int(min_line_length),
        "min_rect_area": float(min_rect_area),
    }
    return elements, rect_contours, mask, metrics


def feature_match(
    img: np.ndarray,
    reference: np.ndarray,
    *,
    detector: str = "orb",
    max_features: int = 1000,
    ratio: float = 0.75,
    min_matches: int = 8,
    ransac_reproj_threshold: float = 5.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    src = _to_gray(img)
    ref = _to_gray(reference)
    detector_key = str(detector or "orb").strip().lower()
    if detector_key == "orb":
        finder = cv2.ORB_create(nfeatures=max(32, int(max_features or 1000)))
        norm = cv2.NORM_HAMMING
    elif detector_key == "akaze":
        finder = cv2.AKAZE_create()
        norm = cv2.NORM_HAMMING
    elif detector_key == "sift":
        if not hasattr(cv2, "SIFT_create"):
            raise ValueError("OpenCV SIFT is unavailable in this runtime")
        finder = cv2.SIFT_create(nfeatures=max(32, int(max_features or 1000)))
        norm = cv2.NORM_L2
    else:
        raise ValueError(f"Unknown feature detector: {detector!r}")
    ref_kp, ref_desc = finder.detectAndCompute(ref, None)
    src_kp, src_desc = finder.detectAndCompute(src, None)
    metrics = {
        "detector": detector_key,
        "reference_keypoints": int(len(ref_kp or [])),
        "image_keypoints": int(len(src_kp or [])),
        "good_matches": 0,
        "inliers": 0,
    }
    if ref_desc is None or src_desc is None or len(ref_kp) < 2 or len(src_kp) < 2:
        return [], metrics
    matcher = cv2.BFMatcher(norm)
    raw_matches = matcher.knnMatch(ref_desc, src_desc, k=2)
    good = []
    safe_ratio = max(0.1, min(float(ratio), 1.0))
    for pair in raw_matches:
        if len(pair) < 2:
            continue
        first, second = pair
        if first.distance < safe_ratio * second.distance:
            good.append(first)
    metrics["good_matches"] = int(len(good))
    if len(good) < int(min_matches or 0):
        return [], metrics
    ref_points = np.float32([ref_kp[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    src_points = np.float32([src_kp[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    homography, inlier_mask = cv2.findHomography(
        ref_points,
        src_points,
        cv2.RANSAC,
        float(ransac_reproj_threshold),
    )
    if homography is None or inlier_mask is None:
        return [], metrics
    inliers = int(np.count_nonzero(inlier_mask))
    metrics["inliers"] = inliers
    if inliers < int(min_matches or 0):
        return [], metrics
    h, w = ref.shape[:2]
    corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, homography).reshape(-1, 2)
    x1, y1 = np.min(projected, axis=0)
    x2, y2 = np.max(projected, axis=0)
    clipped = _clip_box_xyxy([x1, y1, x2, y2], src.shape[1], src.shape[0])
    if clipped is None:
        return [], metrics
    score = min(1.0, inliers / max(float(len(good)), 1.0))
    detection = _item(
        source="feature_match",
        role="feature_match",
        bbox=clipped,
        score=score,
        index=0,
        good_matches=int(len(good)),
        inliers=int(inliers),
        homography=homography.tolist(),
    )
    return [detection], metrics


def align_to_reference(
    img: np.ndarray,
    reference: np.ndarray,
    *,
    mode: str = "phase",
    warp_mode: str = "translation",
    max_iterations: int = 50,
    epsilon: float = 1e-4,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    src = _to_bgr(img)
    ref = _to_bgr(reference)
    ref_h, ref_w = ref.shape[:2]
    src_gray = _to_gray(src)
    ref_gray = _to_gray(ref)
    mode_key = str(mode or "phase").strip().lower()
    if mode_key == "phase":
        src_float = src_gray.astype(np.float32)
        ref_float = ref_gray.astype(np.float32)
        if src_float.shape != ref_float.shape:
            resized = cv2.resize(src_float, (ref_w, ref_h), interpolation=cv2.INTER_AREA)
        else:
            resized = src_float
        shift, response = cv2.phaseCorrelate(ref_float, resized)
        dx, dy = float(shift[0]), float(shift[1])
        matrix_2x3 = np.array([[1.0, 0.0, -dx], [0.0, 1.0, -dy]], dtype=np.float64)
        metrics = {
            "mode": "phase",
            "shift_x": dx,
            "shift_y": dy,
            "response": float(response),
        }
    elif mode_key == "ecc":
        from .registration import register_image_2d

        motion = str(warp_mode or "translation").strip().lower()
        motion_map = {
            "translation": cv2.MOTION_TRANSLATION,
            "euclidean": cv2.MOTION_EUCLIDEAN,
            "affine": cv2.MOTION_AFFINE,
        }
        if motion not in motion_map:
            raise ValueError(f"Unknown ECC warp_mode: {warp_mode!r}")
        registration = register_image_2d(
            src,
            ref,
            model=motion,
            initializer="identity",
            max_iterations=max(1, int(max_iterations or 50)),
            epsilon=float(epsilon or 1e-4),
            shape_policy="resize_source",
            interpolation="linear",
            border_policy="replicate",
            min_correlation=0.0,
            min_overlap_ratio=0.0,
            min_texture_std=0.0,
            source_space="compat_current_px",
            target_space="compat_reference_px",
            source_frame_ref="compat_current",
            target_frame_ref="compat_reference",
        )
        if not registration.valid:
            raise cv2.error(registration.issue_message or "ECC registration failed")
        assert registration.aligned_image is not None
        src = (
            src
            if src.shape[:2] == ref.shape[:2]
            else cv2.resize(src, (ref_w, ref_h), interpolation=cv2.INTER_AREA)
        )
        # Compatibility returns OpenCV's historical target->source ECC warp,
        # while the shared kernel exposes normalized source->target geometry.
        matrix_3x3 = registration.transform.inverse().normalized_matrix()
        matrix_2x3 = matrix_3x3[:2]
        metrics = {
            "mode": "ecc",
            "warp_mode": motion,
            "correlation": float(registration.correlation or 0.0),
        }
    else:
        raise ValueError(f"Unknown alignment mode: {mode!r}")
    if mode_key == "ecc":
        aligned = registration.aligned_image
    else:
        aligned = cv2.warpAffine(
            src,
            matrix_2x3,
            (int(ref_w), int(ref_h)),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        matrix_3x3 = np.vstack(
            [matrix_2x3.astype(np.float64), np.array([[0.0, 0.0, 1.0]])]
        )
    metrics["output_shape"] = tuple(int(part) for part in aligned.shape)
    metrics["changes_geometry"] = bool(aligned.shape[:2] != src.shape[:2] or not np.allclose(matrix_3x3, np.eye(3)))
    return aligned, matrix_3x3, metrics


def before_after_diff(
    before: np.ndarray,
    after: np.ndarray,
    *,
    color_space: str = "lab",
    threshold: float = 24.0,
    min_area: int = 8,
    close_k: int = 3,
    align: bool = False,
) -> tuple[np.ndarray, list[np.ndarray], list[dict[str, Any]], dict[str, Any]]:
    ref = _to_bgr(before)
    cur = _to_bgr(after)
    metrics: dict[str, Any] = {}
    if ref.shape[:2] != cur.shape[:2]:
        raise ValueError(f"before/after image shapes differ: {ref.shape!r} vs {cur.shape!r}")
    work_cur = cur
    if align:
        work_cur, _matrix, align_metrics = align_to_reference(cur, ref, mode="phase")
        metrics.update({f"align_{key}": value for key, value in align_metrics.items()})
    mode = str(color_space or "lab").strip().lower()
    if mode == "gray":
        a = _to_gray(ref).astype(np.float32)
        b = _to_gray(work_cur).astype(np.float32)
        diff = np.abs(a - b)
    elif mode == "lab":
        a = cv2.cvtColor(ref, cv2.COLOR_BGR2LAB).astype(np.float32)
        b = cv2.cvtColor(work_cur, cv2.COLOR_BGR2LAB).astype(np.float32)
        diff = np.sqrt(np.sum((a - b) * (a - b), axis=2))
    elif mode == "bgr":
        a = ref.astype(np.float32)
        b = work_cur.astype(np.float32)
        diff = np.sqrt(np.sum((a - b) * (a - b), axis=2))
    else:
        raise ValueError(f"Unknown diff color_space: {color_space!r}")
    mask = (diff >= float(threshold)).astype(np.uint8) * 255
    k = max(0, int(close_k or 0))
    if k > 1:
        kernel = np.ones((k, k), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _hier = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    detections: list[dict[str, Any]] = []
    kept_contours: list[np.ndarray] = []
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < int(min_area or 0):
            continue
        x, y, w, h = cv2.boundingRect(contour)
        score = min(1.0, area / max(float(mask.size) * 0.04, 1.0))
        detections.append(
            _item(
                source="before_after_diff",
                role="changed_region",
                bbox=[x, y, x + w, y + h],
                score=score,
                index=len(detections),
                area=area,
            )
        )
        kept_contours.append(contour)
    metrics.update(
        {
            "color_space": mode,
            "threshold": float(threshold),
            "changed_pixels": int(np.count_nonzero(mask)),
            "changed_ratio": float(np.count_nonzero(mask) / max(mask.size, 1)),
            "detections_count": int(len(detections)),
        }
    )
    return mask, kept_contours, detections, metrics


def target_track_klt(
    before: np.ndarray,
    after: np.ndarray,
    bbox_xyxy: Sequence[float],
    *,
    max_corners: int = 64,
    quality_level: float = 0.01,
    min_distance: float = 3.0,
    min_points: int = 4,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ref = _to_gray(before)
    cur = _to_gray(after)
    ref_h, ref_w = ref.shape[:2]
    clipped = _clip_box_xyxy(bbox_xyxy, ref_w, ref_h)
    if clipped is None:
        raise ValueError(f"Invalid tracking bbox: {bbox_xyxy!r}")
    x1, y1, x2, y2 = clipped
    roi_mask = np.zeros_like(ref, dtype=np.uint8)
    roi_mask[y1:y2, x1:x2] = 255
    points = cv2.goodFeaturesToTrack(
        ref,
        maxCorners=max(1, int(max_corners or 64)),
        qualityLevel=max(1e-6, float(quality_level or 0.01)),
        minDistance=max(1.0, float(min_distance or 3.0)),
        mask=roi_mask,
    )
    metrics = {
        "seed_points": 0 if points is None else int(len(points)),
        "tracked_points": 0,
        "median_dx": 0.0,
        "median_dy": 0.0,
    }
    if points is None or len(points) < int(min_points or 1):
        return [], metrics
    next_points, status, _err = cv2.calcOpticalFlowPyrLK(ref, cur, points, None)
    if next_points is None or status is None:
        return [], metrics
    good_old = points[status.reshape(-1) == 1].reshape(-1, 2)
    good_new = next_points[status.reshape(-1) == 1].reshape(-1, 2)
    metrics["tracked_points"] = int(len(good_new))
    if len(good_new) < int(min_points or 1):
        return [], metrics
    displacement = good_new - good_old
    dx = float(np.median(displacement[:, 0]))
    dy = float(np.median(displacement[:, 1]))
    metrics["median_dx"] = dx
    metrics["median_dy"] = dy
    cur_h, cur_w = cur.shape[:2]
    new_box = _clip_box_xyxy([x1 + dx, y1 + dy, x2 + dx, y2 + dy], cur_w, cur_h)
    if new_box is None:
        return [], metrics
    score = min(1.0, len(good_new) / max(float(len(points)), 1.0))
    return [
        _item(
            source="target_track_klt",
            role="tracked_target",
            bbox=new_box,
            score=score,
            index=0,
            seed_points=int(len(points)),
            tracked_points=int(len(good_new)),
            dx=dx,
            dy=dy,
        )
    ], metrics


def _parse_bbox(item: Any) -> list[float] | None:
    if not isinstance(item, dict):
        return None
    raw = item.get("bbox") or item.get("box") or item.get("rect") or item.get("geometry")
    if isinstance(raw, dict):
        x = float(raw.get("x", raw.get("x1", 0)) or 0)
        y = float(raw.get("y", raw.get("y1", 0)) or 0)
        if "x2" in raw or "y2" in raw:
            return [x, y, float(raw.get("x2", x) or x), float(raw.get("y2", y) or y)]
        w = float(raw.get("width", raw.get("w", 0)) or 0)
        h = float(raw.get("height", raw.get("h", 0)) or 0)
        return [x, y, x + w, y + h]
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        values = [float(value or 0) for value in raw[:4]]
        return values
    return None


def assemble_ui_layout(
    img: np.ndarray,
    *,
    text_items: Iterable[Any] | None = None,
    max_items: int = 300,
) -> tuple[list[dict[str, Any]], np.ndarray, dict[str, Any]]:
    layout_items, rect_contours, mask, layout_metrics = line_rect_layout(img, max_items=max_items)
    shape_items, shape_metrics = analyze_shapes(
        img.shape[:2],
        rect_contours,
        area_min=4.0,
        max_items=max_items,
    )
    elements = list(layout_items)
    for item in shape_items:
        if not any(_bbox_iou(item.get("bbox") or (), existing.get("bbox") or ()) > 0.9 for existing in elements):
            elements.append(item)
    text_count = 0
    for raw in list(text_items or []):
        if not isinstance(raw, dict):
            continue
        box = _parse_bbox({"bbox": raw.get("bbox") or raw.get("box")})
        if box is None:
            continue
        elements.append(
            _item(
                source="ui_layout_parser_local",
                role="text",
                bbox=box,
                score=float(raw.get("conf", raw.get("score", 0.7)) or 0.7),
                index=len(elements),
                text=str(raw.get("text", "") or ""),
            )
        )
        text_count += 1
        if len(elements) >= int(max_items or 300):
            break
    elements = _nms(elements, 0.92, int(max_items or 300))
    for index, item in enumerate(elements):
        item["id"] = f"ui_layout_parser_local_{index:03d}"
        item["source"] = item.get("source") or "ui_layout_parser_local"
    mask = mask_from_boxes(img.shape[:2], [item["bbox"] for item in elements])
    metrics = {
        **layout_metrics,
        "shape_elements_count": int(shape_metrics.get("elements_count", 0) or 0),
        "text_elements_count": int(text_count),
        "elements_count": int(len(elements)),
    }
    return elements, mask, metrics


def dhash(image: np.ndarray, *, hash_size: int = 8) -> str:
    gray = _to_gray(image)
    resized = cv2.resize(gray, (int(hash_size) + 1, int(hash_size)), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    bits = 0
    for value in diff.flatten():
        bits = (bits << 1) | int(bool(value))
    return f"{bits:0{int(hash_size) * int(hash_size) // 4}x}"


def hamming_similarity(hash_a: str, hash_b: str) -> float:
    a = str(hash_a or "").strip().lower()
    b = str(hash_b or "").strip().lower()
    if not a or not b or len(a) != len(b):
        return 0.0
    try:
        ia = int(a, 16)
        ib = int(b, 16)
    except ValueError:
        return 0.0
    distance = int((ia ^ ib).bit_count())
    max_bits = max(1, len(a) * 4)
    return float(1.0 - min(distance / max_bits, 1.0))


def visual_reid_fingerprints(
    img: np.ndarray,
    *,
    candidates: Iterable[Any] | None = None,
    reference_hash: str = "",
    max_items: int = 200,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    src = _to_bgr(img)
    height, width = src.shape[:2]
    raw_candidates = list(candidates or [])
    if not raw_candidates:
        raw_candidates = [{"bbox": [0, 0, width, height], "role": "roi"}]
    elements: list[dict[str, Any]] = []
    for raw in raw_candidates:
        box = _parse_bbox(raw)
        if box is None:
            continue
        clipped = _clip_box_xyxy(box, width, height)
        if clipped is None:
            continue
        x1, y1, x2, y2 = clipped
        crop = src[y1:y2, x1:x2]
        if crop.size <= 0:
            continue
        fingerprint = dhash(crop)
        score = hamming_similarity(fingerprint, reference_hash) if reference_hash else 1.0
        elements.append(
            _item(
                source="visual_reid",
                role=str(raw.get("role") or raw.get("label") or "visual_candidate") if isinstance(raw, dict) else "visual_candidate",
                bbox=clipped,
                score=score,
                index=len(elements),
                visual_hash=fingerprint,
                reference_hash=str(reference_hash or ""),
            )
        )
        if len(elements) >= int(max_items or 200):
            break
    metrics = {
        "elements_count": int(len(elements)),
        "reference_hash_present": bool(str(reference_hash or "").strip()),
    }
    return elements, metrics
