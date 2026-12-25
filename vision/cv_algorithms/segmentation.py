import threading
from pathlib import Path
from typing import Any, Tuple, Dict
import numpy as np
import cv2

# YOLO segmentation documentation: see vision/cv_algorithms/YOLO_SEGMENTATION.md


def _odd_kernel_size(value: int) -> int:
    k = max(0, int(value))
    if k <= 1:
        return 0
    if k % 2 == 0:
        k += 1
    return k


def run_grabcut(
    roi_img: np.ndarray,
    iterations: int = 5,
    rect_margin_pct: float = 10.0,
) -> Tuple[np.ndarray, Dict[str, float]]:
    h, w = roi_img.shape[:2]
    margin_pct = min(max(float(rect_margin_pct), 0.0), 45.0)
    inset_x = min(int(round(w * margin_pct / 100.0)), max(0, (w - 1) // 2))
    inset_y = min(int(round(h * margin_pct / 100.0)), max(0, (h - 1) // 2))
    rect = (
        inset_x,
        inset_y,
        max(1, w - inset_x * 2),
        max(1, h - inset_y * 2),
    )
    mask = np.zeros((h, w), np.uint8)
    bgdModel = np.zeros((1, 65), np.float64)
    fgdModel = np.zeros((1, 65), np.float64)
    iterations_value = max(1, int(iterations))
    cv2.grabCut(
        roi_img,
        mask,
        rect,
        bgdModel,
        fgdModel,
        iterations_value,
        cv2.GC_INIT_WITH_RECT,
    )
    result = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(
        np.uint8
    )
    metrics = {
        "fg_pixels": float(np.count_nonzero(result)),
        "iterations": float(iterations_value),
        "rect_margin_pct": float(margin_pct),
    }
    return result, metrics  # Return the binary mask result, not mask!


def run_watershed(
    roi_img: np.ndarray,
    blur_k: int = 5,
    opening_iterations: int = 1,
    background_iterations: int = 2,
    foreground_ratio: float = 0.4,
    invert: bool = False,
) -> Tuple[np.ndarray, Dict[str, float]]:
    bgr = roi_img
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blur_size = _odd_kernel_size(blur_k)
    blurred = (
        cv2.GaussianBlur(gray, (blur_size, blur_size), 0)
        if blur_size >= 3
        else gray
    )
    thresh_flag = cv2.THRESH_BINARY_INV if bool(invert) else cv2.THRESH_BINARY
    _, thr = cv2.threshold(blurred, 0, 255, thresh_flag + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    opening_iters = max(0, int(opening_iterations))
    if opening_iters > 0:
        opening = cv2.morphologyEx(
            thr, cv2.MORPH_OPEN, kernel, iterations=opening_iters
        )
    else:
        opening = thr
    background_iters = max(0, int(background_iterations))
    if background_iters > 0:
        sure_bg = cv2.dilate(opening, kernel, iterations=background_iters)
    else:
        sure_bg = opening.copy()
    dist = cv2.distanceTransform(opening, cv2.DIST_L2, 3)
    foreground_ratio_value = min(max(float(foreground_ratio), 0.05), 0.95)
    _, sure_fg = cv2.threshold(dist, foreground_ratio_value * dist.max(), 255, 0)
    sure_fg = np.uint8(sure_fg)
    unknown = cv2.subtract(sure_bg, sure_fg)
    _, markers = cv2.connectedComponents(sure_fg)
    markers = markers + 1
    markers[unknown == 255] = 0
    cv2.watershed(bgr, markers)
    labels = markers.copy()
    labels[labels == -1] = 0
    vals, counts = np.unique(labels, return_counts=True)
    object_mask = vals > 1
    if not np.any(object_mask):
        mask = np.zeros_like(gray)
        selected_label = 0
    else:
        object_vals = vals[object_mask]
        object_counts = counts[object_mask]
        selected_label = int(object_vals[int(np.argmax(object_counts))])
        mask = (labels == selected_label).astype(np.uint8) * 255
    metrics = {
        "label": float(selected_label),
        "markers": float(int(np.count_nonzero(object_mask))),
        "fg_pixels": float(np.count_nonzero(mask)),
        "blur_k": float(blur_size),
        "opening_iterations": float(opening_iters),
        "background_iterations": float(background_iters),
        "foreground_ratio": float(foreground_ratio_value),
        "invert": float(bool(invert)),
    }
    return mask, metrics


def run_slic_superpixels(
    roi_img: np.ndarray,
    algorithm: str = "SLICO",
    region_size: int = 20,
    ruler: float = 10.0,
    iterations: int = 10,
    pick: str = "center",
) -> Tuple[np.ndarray, Dict[str, float]]:
    h, w = roi_img.shape[:2]
    ximg = getattr(cv2, "ximgproc", None)
    if ximg is None or not hasattr(ximg, "createSuperpixelSLIC"):
        raise RuntimeError("OpenCV ximgproc SuperpixelSLIC is unavailable")
    rs = max(5, int(region_size))
    algorithm_key = str(algorithm or "SLICO").strip().upper()
    algorithm_map = {
        "SLIC": getattr(ximg, "SLIC", None),
        "SLICO": getattr(ximg, "SLICO", None),
        "MSLIC": getattr(ximg, "MSLIC", None),
    }
    algorithm_value = algorithm_map.get(algorithm_key)
    if algorithm_value is None:
        algorithm_key = "SLICO"
        algorithm_value = getattr(ximg, "SLICO")
    sp = ximg.createSuperpixelSLIC(roi_img, algorithm_value, rs, float(ruler))
    sp.iterate(max(1, int(iterations)))
    labels = sp.getLabels()
    if labels is None:
        raise RuntimeError("OpenCV SuperpixelSLIC returned no labels")
    pick_key = str(pick or "center").strip().lower()
    if pick_key == "center":
        cx, cy = w // 2, h // 2
        chosen = int(labels[cy, cx])
    else:
        vals, counts = np.unique(labels, return_counts=True)
        chosen = int(vals[np.argmax(counts)])
    mask = (labels == chosen).astype(np.uint8) * 255
    return mask, {
        "superpixels": float(sp.getNumberOfSuperpixels()),
        "iterations": float(max(1, int(iterations))),
        "algorithm": algorithm_key,
    }


# ============== YOLO Segmentation ==============

# Cache for YOLO models (avoid reloading)
_yolo_model_cache: dict[tuple, object] = {}
_yolo_model_lock = threading.RLock()


def _predict_yolo_segmentation(
    roi_img, model_path, confidence, class_filter, device, custom_classes,
):
    # Require a local checkpoint before entering SDK constructors, which also
    # accept model names and may otherwise start an implicit network download.
    checkpoint = Path(model_path).expanduser().resolve()
    if not checkpoint.is_file():
        raise FileNotFoundError(f"Model file not found: {checkpoint}")
    vocabulary = tuple(c.strip() for c in (custom_classes or ()) if c.strip())
    is_fastsam = "fastsam" in checkpoint.name.lower()
    if is_fastsam and vocabulary:
        raise RuntimeError(
            "FastSAM text prompts require a managed CLIP model; "
            "this runtime has no configured CLIP asset."
        )

    from ultralytics import YOLO

    stat = checkpoint.stat()
    key = (str(checkpoint), stat.st_mtime_ns, stat.st_size, device, vocabulary)
    with _yolo_model_lock:
        model = _yolo_model_cache.get(key)
        if model is None:
            _yolo_model_cache.clear()
            model = YOLO(str(checkpoint))
            model.to(device)
            if vocabulary:
                if not callable(getattr(model, "set_classes", None)):
                    raise RuntimeError("The selected YOLO model does not support custom classes")
                model.set_classes(list(vocabulary))
            # Keep one variant in memory. A changed device, checkpoint or
            # vocabulary starts with a fresh model instead of mutating a model
            # used by another request or retaining every GPU variant forever.
            _yolo_model_cache[key] = model

        if is_fastsam:
            return model(
                roi_img, device=device, retina_masks=True,
                imgsz=max(roi_img.shape[:2]), conf=float(confidence), verbose=False,
            )
        kwargs = {"conf": float(confidence), "verbose": False, "retina_masks": True}
        if class_filter and not vocabulary:
            kwargs["classes"] = class_filter
        return model.predict(roi_img, **kwargs)


def run_yolo_segmentation(
    roi_img: np.ndarray,
    model_path: str = "yolov8n-seg.pt",
    confidence: float = 0.5,
    pick_strategy: str = "all",
    class_filter: list[int] | None = None,
    device: str | None = None,
    custom_classes: list[str] | None = None,
    settings_manager=None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """
    YOLO Instance Segmentation - object segmentation.
    """
    h, w = roi_img.shape[:2]
    empty_mask = np.zeros((h, w), dtype=np.uint8)
    empty_metrics = {"objects": 0, "classes": 0, "class_names": [],
                     "detections": [], "instance_contours": []}

    try:
        if pick_strategy not in {"all", "center", "largest"}:
            raise ValueError("Unknown YOLO object selection strategy.")
        if device is None:
            from .yolo_config import get_yolo_config

            device = get_yolo_config(settings_manager=settings_manager).get_device()
        results = _predict_yolo_segmentation(
            roi_img, model_path, confidence, class_filter, device, custom_classes,
        )

        if not results or len(results) == 0:
            return empty_mask, empty_metrics

        from .yolo_instances import segmentation_instances

        return segmentation_instances(results[0], roi_img.shape, pick_strategy)

    except ModuleNotFoundError as e:
        error = "ultralytics not installed" if e.name == "ultralytics" else str(e)
        return empty_mask, {**empty_metrics, "error": error}
    except Exception as e:
        return empty_mask, {**empty_metrics, "error": str(e)}


def clear_yolo_cache():
    """Clear the YOLO model cache to free memory."""
    with _yolo_model_lock:
        _yolo_model_cache.clear()
