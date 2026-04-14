from typing import Tuple, Dict
import numpy as np
import cv2

# Документация по YOLO сегментации: см. vision/cv_algorithms/YOLO_SEGMENTATION.md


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
    return result, metrics  # Возвращаем бинарную маску result, а не mask!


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
    try:
        ximg = cv2.ximgproc
    except Exception:
        ximg = None
    if ximg is None or not hasattr(ximg, "createSuperpixelSLIC"):
        return np.zeros((h, w), dtype=np.uint8), {"superpixels": 0.0}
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
        return np.zeros((h, w), dtype=np.uint8), {"superpixels": 0.0}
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

# Кэш для моделей YOLO (избегаем повторной загрузки)
_yolo_model_cache: Dict[str, object] = {}


def run_yolo_segmentation(
    roi_img: np.ndarray,
    model_path: str = "yolov8n-seg.pt",
    confidence: float = 0.5,
    pick_strategy: str = "all",
    class_filter: list = None,
    device: str = None,
    custom_classes: list = None,  # Список строк для YOLO World
) -> Tuple[np.ndarray, Dict[str, float]]:
    """
    YOLO Instance Segmentation - сегментация объектов.
    """
    global _yolo_model_cache

    h, w = roi_img.shape[:2]
    empty_mask = np.zeros((h, w), dtype=np.uint8)
    empty_metrics = {"objects": 0.0, "classes": 0.0, "class_names": []}

    try:
        from ultralytics import YOLO
    except ImportError:
        return empty_mask, {**empty_metrics, "error": "ultralytics not installed"}

    # Определение устройства
    if device is None:
        try:
            from .yolo_config import get_yolo_config

            device = get_yolo_config().get_device()
        except ImportError:
            device = "cpu"

    # Загрузка модели с кэшированием
    try:
        cache_key = f"{model_path}_{device}"
        if cache_key not in _yolo_model_cache:
            import os

            is_local_path = os.path.sep in model_path or model_path.startswith(".")

            if is_local_path and not os.path.exists(model_path):
                return empty_mask, {
                    **empty_metrics,
                    "error": f"Model file not found: {model_path}",
                }

            try:
                model = YOLO(model_path)
                model.to(device)
                _yolo_model_cache[cache_key] = model
            except Exception as load_error:
                error_str = str(load_error).lower()
                if "unable to load" in error_str or "not found" in error_str:
                    return empty_mask, {
                        **empty_metrics,
                        "error": f"Unable to load YOLO model: {model_path}. Download it via Settings → YOLO Models.",
                    }
                raise
        model = _yolo_model_cache[cache_key]

        # Настройка классов для YOLO World
        if custom_classes and hasattr(model, "set_classes"):
            try:
                # Фильтруем пустые строки
                classes_to_set = [c.strip() for c in custom_classes if c.strip()]
                if classes_to_set:
                    model.set_classes(classes_to_set)
            except Exception as e:
                # Игнорируем ошибки установки классов для обычных моделей
                pass

    except Exception as e:
        return empty_mask, {**empty_metrics, "error": str(e)}

    # Конвертация BGR -> RGB для YOLO
    rgb_img = cv2.cvtColor(roi_img, cv2.COLOR_BGR2RGB)

    try:
        # Запуск сегментации
        if "FastSAM" in model_path:
            # === FastSAM (Zero-Shot Segmentation) Logic ===
            # FastSAM сначала сегментирует всё, потом фильтрует
            results = model(
                rgb_img,
                device=device,
                retina_masks=True,
                imgsz=max(h, w),
                conf=confidence,
                verbose=False,
            )

            if custom_classes:
                try:
                    # Фильтрация по тексту через FastSAMPrompt
                    from ultralytics.models.fastsam import FastSAMPrompt

                    prompt_process = FastSAMPrompt(rgb_img, results, device=device)
                    text_prompt = ", ".join([c for c in custom_classes if c.strip()])
                    if text_prompt:
                        results = prompt_process.text_prompt(text=text_prompt)
                except Exception as e:
                    # Если промптинг не сработал, продолжаем с исходными результатами (или можно логировать ошибку)
                    pass
        else:
            # === Standard YOLO / YOLO-World Logic ===
            predict_kwargs = {
                "conf": float(confidence),
                "verbose": False,
                "retina_masks": True,
            }
            # class_filter (int IDs) применяется только если это не custom_classes
            if class_filter and not custom_classes:
                predict_kwargs["classes"] = class_filter

            results = model.predict(rgb_img, **predict_kwargs)

        if not results or len(results) == 0:
            return empty_mask, empty_metrics

        result = results[0]

        # Проверка наличия масок
        if result.masks is None or len(result.masks) == 0:
            return empty_mask, empty_metrics

        # Извлечение данных
        masks_data = result.masks.data.cpu().numpy()
        boxes = result.boxes.xyxy.cpu().numpy() if result.boxes is not None else []
        classes = (
            result.boxes.cls.cpu().numpy().astype(int)
            if result.boxes is not None
            else []
        )
        class_names_map = result.names if hasattr(result, "names") else {}

        num_objects = len(masks_data)
        unique_classes = list(set(classes.tolist())) if len(classes) > 0 else []
        class_names_list = [
            class_names_map.get(c, f"class_{c}") for c in unique_classes
        ]

        # Создание комбинированной маски
        combined_mask = np.zeros((h, w), dtype=np.uint8)
        instance_contours = []  # Контуры каждого объекта отдельно для выбора кликом

        if pick_strategy == "all":
            for mask in masks_data:
                mask_resized = cv2.resize(
                    mask.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR
                )
                binary_mask = (mask_resized > 0.5).astype(np.uint8) * 255
                combined_mask = np.maximum(combined_mask, binary_mask)
                # Извлекаем контур этого конкретного объекта
                contours_raw, _ = cv2.findContours(
                    binary_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                if contours_raw:
                    # Берём самый большой контур для этого объекта
                    largest = max(contours_raw, key=cv2.contourArea)
                    instance_contours.append(largest)

        elif pick_strategy == "center":
            if len(boxes) > 0:
                cx, cy = w / 2, h / 2
                min_dist = float("inf")
                best_idx = 0
                for i, box in enumerate(boxes):
                    bx = (box[0] + box[2]) / 2
                    by = (box[1] + box[3]) / 2
                    dist = np.sqrt((bx - cx) ** 2 + (by - cy) ** 2)
                    if dist < min_dist:
                        min_dist = dist
                        best_idx = i
                mask_resized = cv2.resize(
                    masks_data[best_idx].astype(np.float32),
                    (w, h),
                    interpolation=cv2.INTER_LINEAR,
                )
                combined_mask = (mask_resized > 0.5).astype(np.uint8) * 255
                contours_raw, _ = cv2.findContours(
                    combined_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                instance_contours = list(contours_raw) if contours_raw else []
                num_objects = 1
                unique_classes = (
                    [int(classes[best_idx])] if len(classes) > best_idx else []
                )
                class_names_list = (
                    [class_names_map.get(unique_classes[0], "")]
                    if unique_classes
                    else []
                )

        elif pick_strategy == "largest":
            if len(boxes) > 0:
                max_area = 0
                best_idx = 0
                for i, box in enumerate(boxes):
                    area = (box[2] - box[0]) * (box[3] - box[1])
                    if area > max_area:
                        max_area = area
                        best_idx = i
                mask_resized = cv2.resize(
                    masks_data[best_idx].astype(np.float32),
                    (w, h),
                    interpolation=cv2.INTER_LINEAR,
                )
                combined_mask = (mask_resized > 0.5).astype(np.uint8) * 255
                contours_raw, _ = cv2.findContours(
                    combined_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                instance_contours = list(contours_raw) if contours_raw else []
                num_objects = 1
                unique_classes = (
                    [int(classes[best_idx])] if len(classes) > best_idx else []
                )
                class_names_list = (
                    [class_names_map.get(unique_classes[0], "")]
                    if unique_classes
                    else []
                )

        metrics = {
            "objects": float(num_objects),
            "classes": float(len(unique_classes)),
            "class_names": class_names_list,
            "instance_contours": instance_contours,  # Контуры каждого объекта для выбора кликом
        }

        return combined_mask, metrics

    except Exception as e:
        return empty_mask, {**empty_metrics, "error": str(e)}


def clear_yolo_cache():
    """Очистить кэш моделей YOLO для освобождения памяти."""
    global _yolo_model_cache
    _yolo_model_cache.clear()
