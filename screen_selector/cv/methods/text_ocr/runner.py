from typing import Tuple, Dict, Any, List, Optional
import math

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ...utils.roi import numpy_mask_to_qimage
from .gui import TextOCRParams
from .settings_access import TextOCRSettings, text_ocr_settings_for_panel
from .records import ocr_records
from .presentation import render_ocr_words


def _build_tesseract_config(params: TextOCRParams) -> str:
    parts = [f"--oem {int(params.oem)}", f"--psm {int(params.psm)}"]
    if params.dpi:
        parts.append(f"-c user_defined_dpi={int(params.dpi)}")
    return " ".join(parts)


def _resolve_tesseract_languages(
    params: TextOCRParams,
    settings_manager=None,
    settings: TextOCRSettings | None = None,
) -> str:
    explicit = str(getattr(params, "language", "") or "").strip()
    if explicit:
        return explicit.replace(",", "+")

    if settings is None:
        settings = TextOCRSettings.load(settings_manager, context="TextOCRRunner")
    configured = str(settings.language or "").strip()
    if configured:
        return configured.replace(",", "+")
    return "eng"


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
    *,
    timeout_sec: float = 30.0,
    neural_recognizer=None,
    service_recognizer=None,
) -> Tuple[np.ndarray, List[np.ndarray], Dict[str, Any], QImage]:
    timeout_sec = float(timeout_sec)
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ValueError("OCR timeout must be a positive finite number of seconds")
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

    if params.backend != "tesseract":
        from vision.ocr_neural import PROFILES
        if params.backend not in PROFILES:
            mask = np.zeros((h, w), dtype=np.uint8)
            return mask, [], {"error": f"Unknown OCR backend: {params.backend}",
                              "error_code": "ocr_backend_invalid"}, numpy_mask_to_qimage(mask)
        from .neural_runner import run_neural_ocr
        if service_recognizer is not None and (panel is not None or neural_recognizer is not None):
            raise ValueError("A service recognizer owns its own OCR settings")
        return run_neural_ocr(roi_img, params, panel, timeout_sec=timeout_sec, recognizer=neural_recognizer,
                              service_recognizer=service_recognizer)

    ocr_settings = text_ocr_settings_for_panel(panel)
    tesseract_path = ocr_settings.tesseract_path
    langs = _resolve_tesseract_languages(params, settings=ocr_settings)
    if not tesseract_path:
        last_mask = np.zeros((h, w), dtype=np.uint8)
        metrics: Dict[str, Any] = {"error": "Tesseract not found"}
        if ocr_settings.tesseract_dependency_error:
            metrics["tesseract_dependency_error"] = (
                ocr_settings.tesseract_dependency_error
            )
        metrics["tesseract_source"] = ocr_settings.tesseract_source
        return (
            last_mask,
            [],
            metrics,
            numpy_mask_to_qimage(last_mask),
        )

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
            panel._ocr_recognizer = TextRecognizer(tesseract_path)
            panel._ocr_last_path = tesseract_path
        ocr = panel._ocr_recognizer
    else:
        ocr = TextRecognizer(tesseract_path)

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
    data = ocr.get_data(prepped, lang=resolved_langs, config=config, timeout_sec=timeout_sec)

    if "error" in data:
        last_mask = np.zeros((h, w), dtype=np.uint8)
        return last_mask, [], {"error": data["error"]}, numpy_mask_to_qimage(last_mask)

    scale = int(params.scale) if params.scale else 1
    conf_min = int(params.conf_min)
    ocr_data_list, ocr_line_data, ocr_lines = ocr_records(
        data, width=w, height=h, scale=scale, conf_min=conf_min)
    mask, contour_list, preview_qimg = render_ocr_words(roi_img, ocr_data_list)
    confidences = [word["conf"] for word in ocr_data_list]
    texts = [word["text"] for word in ocr_data_list]
    ocr_text = "\n".join(ocr_lines).strip()

    last_metrics: Dict[str, Any] = {
        "ocr_backend": "tesseract",
        "ocr_engine": "tesseract",
        "ocr_engine_version": ocr.engine_version,
        "words_count": int(len(texts)),
        "avg_conf": float(np.mean(confidences)) if confidences else 0.0,
        "text_preview": (" ".join(texts[:5]) + "...") if texts else "",
        "ocr_data": ocr_data_list,
        "ocr_line_data": ocr_line_data,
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
