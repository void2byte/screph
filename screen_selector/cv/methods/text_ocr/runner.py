from typing import Tuple, Dict, Any, List, Optional

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ...utils.roi import numpy_mask_to_qimage
from .gui import TextOCRParams


def _build_tesseract_config(params: TextOCRParams) -> str:
    parts = [f"--oem {int(params.oem)}", f"--psm {int(params.psm)}"]
    if params.dpi:
        parts.append(f"-c user_defined_dpi={int(params.dpi)}")
    return " ".join(parts)


def _resolve_tesseract_languages(
    params: TextOCRParams,
    settings_manager=None,
) -> str:
    explicit = str(getattr(params, "language", "") or "").strip()
    if explicit:
        return explicit.replace(",", "+")

    configured = ""
    if settings_manager is not None:
        try:
            configured = str(settings_manager.get_setting("ocr_language", "eng") or "").strip()
        except Exception:
            configured = ""
    if configured:
        return configured.replace(",", "+")
    return "eng"


def _group_text_from_data(
    data: Dict[str, Any], conf_min: int, scale: int
) -> tuple[str, list[str]]:
    n = len(data.get("text", []))
    lines_map: Dict[tuple[int, int, int], list[tuple[int, int, str]]] = {}

    for i in range(n):
        try:
            text = str(data.get("text", [])[i]).strip()
        except Exception:
            continue
        if not text:
            continue
        try:
            conf = float(data.get("conf", [])[i])
        except Exception:
            continue
        if conf < conf_min:
            continue

        try:
            block_num = int(data.get("block_num", [])[i])
        except Exception:
            block_num = 0
        try:
            par_num = int(data.get("par_num", [])[i])
        except Exception:
            par_num = 0
        try:
            line_num = int(data.get("line_num", [])[i])
        except Exception:
            line_num = 0

        try:
            left = int(data.get("left", [])[i])
        except Exception:
            left = 0
        if scale and scale > 1:
            left = int(left / scale)

        try:
            word_num = int(data.get("word_num", [])[i])
        except Exception:
            word_num = i

        key = (block_num, par_num, line_num)
        lines_map.setdefault(key, []).append((left, word_num, text))

    ordered_keys = sorted(lines_map.keys())
    lines_out: list[str] = []
    last_block: Optional[int] = None

    for block_num, par_num, line_num in ordered_keys:
        if last_block is not None and block_num != last_block:
            if lines_out and lines_out[-1] != "":
                lines_out.append("")
        last_block = block_num

        words = sorted(
            lines_map[(block_num, par_num, line_num)], key=lambda t: (t[0], t[1])
        )
        line_text = " ".join([w[2] for w in words]).strip()
        if line_text:
            lines_out.append(line_text)

    full = "\n".join(lines_out).strip()
    return full, lines_out


def _preprocess_for_ocr(roi_img: np.ndarray, params: TextOCRParams) -> np.ndarray:
    img = roi_img
    if params.scale and int(params.scale) > 1:
        s = int(params.scale)
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)

    if img.ndim == 3 and img.shape[2] == 3:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    elif img.ndim == 3 and img.shape[2] == 4:
        gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
    else:
        gray = img.copy()

    if params.invert:
        gray = cv2.bitwise_not(gray)

    mode = str(params.preprocess or "none")
    if mode == "otsu":
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        return bw
    if mode == "adaptive":
        bw = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 9
        )
        return bw
    return gray


def run_text_ocr(
    roi_img: np.ndarray,
    params: TextOCRParams,
    panel=None,
) -> Tuple[np.ndarray, List[np.ndarray], Dict[str, Any], QImage]:
    if roi_img is None or roi_img.size == 0:
        h, w = 100, 100
        last_mask = np.zeros((h, w), dtype=np.uint8)
        return (
            last_mask,
            [],
            {"error": "Please select a region for OCR"},
            numpy_mask_to_qimage(last_mask),
        )

    h, w = roi_img.shape[:2]
    if h < 10 or w < 10:
        last_mask = np.zeros((h, w), dtype=np.uint8)
        return (
            last_mask,
            [],
            {"error": f"Region too small for OCR: {w}x{h} (minimum 10x10)"},
            numpy_mask_to_qimage(last_mask),
        )

    try:
        settings_manager = (
            getattr(getattr(panel, "mw", None), "settings_manager", None)
            if panel
            else None
        )
        tesseract_path = (
            settings_manager.get_setting("ocr_tesseract_path", "")
            if settings_manager
            else ""
        )
        langs = _resolve_tesseract_languages(params, settings_manager)
    except Exception:
        tesseract_path = ""
        langs = _resolve_tesseract_languages(params)

    from vision.text_recognition import TextRecognizer

    if panel is not None:
        settings_changed = bool(getattr(panel, "_ocr_settings_changed", False))
        if settings_changed:
            panel._ocr_settings_changed = False
        needs_init = (
            not hasattr(panel, "_ocr_recognizer")
            or settings_changed
            or getattr(panel, "_ocr_last_path", None) != tesseract_path
            or (
                hasattr(panel, "_ocr_recognizer")
                and not panel._ocr_recognizer.is_available()
            )
        )
        if needs_init:
            panel._ocr_recognizer = TextRecognizer(
                tesseract_path if tesseract_path else None
            )
            panel._ocr_last_path = tesseract_path
        ocr = panel._ocr_recognizer
    else:
        ocr = TextRecognizer(tesseract_path if tesseract_path else None)

    if not ocr.is_available():
        last_mask = np.zeros((h, w), dtype=np.uint8)
        return (
            last_mask,
            [],
            {"error": "Tesseract not found"},
            numpy_mask_to_qimage(last_mask),
        )

    prepped = _preprocess_for_ocr(roi_img, params)
    config = _build_tesseract_config(params)
    requested_langs = str(langs or "").strip() or "eng"
    resolved_langs = requested_langs
    ocr_osd: Dict[str, Any] = {}
    if requested_langs.lower() == "auto":
        resolved_langs, ocr_osd = ocr.detect_language_hint(roi_img, fallback="eng")
    data = ocr.get_data(prepped, lang=resolved_langs, config=config)

    if "error" in data:
        last_mask = np.zeros((h, w), dtype=np.uint8)
        return last_mask, [], {"error": data["error"]}, numpy_mask_to_qimage(last_mask)

    if roi_img.ndim == 3:
        rgb = cv2.cvtColor(roi_img, cv2.COLOR_BGR2RGB)
        format_ = QImage.Format.Format_RGB888
    else:
        rgb = cv2.cvtColor(roi_img, cv2.COLOR_GRAY2RGB)
        format_ = QImage.Format.Format_RGB888
    preview_qimg = QImage(rgb.data, w, h, rgb.strides[0], format_).copy()

    from PySide6.QtGui import QPainter, QPen, QColor

    painter = QPainter(preview_qimg)
    painter.setPen(QPen(QColor(0, 255, 0), 2))

    boxes: List[List[int]] = []
    confidences: List[float] = []
    texts: List[str] = []
    scale = int(params.scale) if params.scale else 1

    n_boxes = len(data.get("text", []))
    conf_min = int(params.conf_min)
    for i in range(n_boxes):
        conf_raw = data.get("conf", [])[i] if i < len(data.get("conf", [])) else -1
        try:
            conf = float(conf_raw)
        except Exception:
            continue
        if conf < conf_min:
            continue
        text = data.get("text", [])[i].strip() if i < len(data.get("text", [])) else ""
        if not text:
            continue

        x = int(data.get("left", [])[i])
        y = int(data.get("top", [])[i])
        bw = int(data.get("width", [])[i])
        bh = int(data.get("height", [])[i])
        if scale > 1:
            x = int(x / scale)
            y = int(y / scale)
            bw = max(1, int(bw / scale))
            bh = max(1, int(bh / scale))
        if bw <= 0 or bh <= 0:
            continue

        painter.drawRect(x, y, bw, bh)
        painter.drawText(x, max(0, y - 5), text)

        boxes.append([x, y, bw, bh])
        confidences.append(conf)
        texts.append(text)

    painter.end()

    mask = np.zeros((h, w), dtype=np.uint8)
    contour_list: List[np.ndarray] = []
    ocr_data_list: List[Dict[str, Any]] = []
    for i, b in enumerate(boxes):
        x, y, bw, bh = b
        cv2.rectangle(mask, (x, y), (x + bw, y + bh), 255, -1)
        contour_list.append(
            np.array(
                [[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]], dtype=np.int32
            )
        )
        ocr_data_list.append(
            {"text": texts[i], "box": b, "conf": float(confidences[i])}
        )

    ocr_text, ocr_lines = _group_text_from_data(data, conf_min=conf_min, scale=scale)

    last_metrics: Dict[str, Any] = {
        "words_count": int(len(texts)),
        "avg_conf": float(np.mean(confidences)) if confidences else 0.0,
        "text_preview": (" ".join(texts[:5]) + "...") if texts else "",
        "ocr_data": ocr_data_list,
        "ocr_text": ocr_text,
        "ocr_lines": ocr_lines,
        "ocr_config": config,
        "ocr_preprocess": str(params.preprocess),
        "ocr_scale": int(params.scale),
        "ocr_conf_min": conf_min,
        "ocr_lang_requested": requested_langs,
        "ocr_lang": resolved_langs,
    }
    if ocr_osd:
        last_metrics["ocr_osd"] = dict(ocr_osd)
    return mask, contour_list, last_metrics, preview_qimg
