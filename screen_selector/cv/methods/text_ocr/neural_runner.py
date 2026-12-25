"""Adapt the managed neural OCR process to Text/OCR's existing result contract."""

import numpy as np
from PySide6.QtCore import QCoreApplication

from runtime.dependencies.service import RuntimeDependencyServiceError
from vision.ocr_neural import (COMPONENT_ID, NeuralOCRConfigurationError, recognize_neural,
                              neural_ocr_failure_details, neural_ocr_failure_message)
from ...utils.roi import numpy_mask_to_qimage
from .neural_records import neural_records
from .presentation import render_ocr_words
from .settings_access import (neural_ocr_command_for_panel, neural_ocr_execution_for_panel,
                              neural_ocr_remote_for_panel)


def run_neural_ocr(image, params, panel, *, timeout_sec=30.0, recognizer=None):
    from .runner import _preprocess_for_ocr

    height, width = image.shape[:2]
    try:
        command = neural_ocr_command_for_panel(panel)
        # Threads and device are machine settings; a recognizer bound to a model
        # loaded another way must reject them rather than ignore them.
        execution = neural_ocr_execution_for_panel(panel)
        local = recognizer or recognize_neural
        # The operator may send recognition to another PC of the LAN. ``local``
        # (an application-bound client included) stays this computer's recognizer and is
        # what the explicit fallback policy runs when the server cannot answer.
        remote = neural_ocr_remote_for_panel(panel)
        prepared = _preprocess_for_ocr(image, params)
        if remote is None:
            report = local(prepared, backend=params.backend, command=command,
                           timeout_sec=timeout_sec, execution=execution)
        else:
            report = remote.recognize(prepared, backend=params.backend, command=command,
                                      timeout_sec=timeout_sec, execution=execution, local=local)
        words, lines, texts = neural_records(report, width=width, height=height,
                                             scale=params.scale, conf_min=params.conf_min)
    except Exception as exc:
        unavailable = isinstance(exc, (NeuralOCRConfigurationError, RuntimeDependencyServiceError))
        mask = np.zeros((height, width), dtype=np.uint8)
        message = QCoreApplication.translate("TextOCRCVMethod", "OCR: {reason}").format(
            reason=neural_ocr_failure_message(exc))
        return mask, [], {"error": message,
            "error_code": "ocr_backend_unavailable" if unavailable else "ocr_runtime_error",
            "ocr_failure": neural_ocr_failure_details(exc),
            "ocr_dependency": COMPONENT_ID, "ocr_backend": params.backend}, numpy_mask_to_qimage(mask)
    mask, contours, preview = render_ocr_words(image, words, lines)
    metrics = {
        "words_count": len(words),
        "avg_conf": float(np.mean([word["conf"] for word in words])) if words else 0.0,
        "text_preview": " ".join(texts)[:160], "ocr_data": words, "ocr_line_data": lines,
        "ocr_text": "\n".join(texts), "ocr_lines": texts,
        "ocr_backend": params.backend, "ocr_engine": "rapidocr",
        "ocr_engine_version": report["rapidocr_version"],
        "ocr_runtime_version": report["onnxruntime_version"],
        "ocr_model_assets": report["model_assets"], "ocr_device": report["device"],
        "ocr_detector_sha256": report["model_assets"][0]["sha256"],
        "ocr_recognizer_sha256": report["model_assets"][1]["sha256"],
        "ocr_elapsed_ms": report["elapsed_ms"], "ocr_inference_ms": report["inference_ms"],
        "ocr_scale": params.scale, "ocr_preprocess": params.preprocess, "ocr_conf_min": params.conf_min,
        # "local" or the address of the recognition server that produced the report.
        "ocr_recognition_host": report.get("recognition_host", "local"),
        "ocr_word_geometry": "ctc_character_alignment_envelope",
        "ocr_line_geometry": "native_detector_quadrilateral_envelope",
    }
    if report.get("remote_fallback"):
        # The server could not answer and the operator's policy recognized here.
        metrics["ocr_remote_fallback"] = report["remote_fallback"]
    return mask, contours, metrics, preview
