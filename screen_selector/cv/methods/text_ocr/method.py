from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from ..core.nodes import ImageToTextMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param, simple_cut_param
from ..core.types import CVResult, MethodResult
from .gui import TextOCRParams
from .runner import run_text_ocr


class TextOCRCVMethod(ImageToTextMethod, OutputModePreviewMixin):
    name = "Text / OCR"
    display_name = "Text / OCR"
    step_type = "text_ocr"
    category = "text"
    terminal_in_pipeline = True
    pipeline_param_exclude = ("save_image_to_results",)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("conf_min", "conf≥", "int", 40, 0, 100, 1),
            ParamDef("psm", "psm", "int", 6, 0, 13, 1),
            ParamDef("oem", "oem", "int", 3, 0, 3, 1),
            ParamDef("scale", "x", "int", 2, 1, 4, 1),
            ParamDef(
                "preprocess",
                "Preprocess",
                "choice",
                "otsu",
                choices=(Choice("none", "none"), Choice("otsu", "otsu"), Choice("adaptive", "adaptive")),
            ),
            ParamDef("invert", "Invert", "bool", False),
            ParamDef("dpi", "dpi", "int", 300, 70, 600, 10),
            ParamDef("language", "lang", "str", ""),
            ParamDef("save_image_to_results", "Сохранять ROI в результаты", "bool", False),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        ocr_params = TextOCRParams.from_dict(params)

        if hasattr(panel, "metrics_label"):
            try:
                panel.metrics_label.setText(panel.tr("Распознавание текста..."))
                QApplication.processEvents()
            except Exception:
                pass

        mask, contours, metrics, preview = run_text_ocr(roi_img, ocr_params, panel=panel)

        if isinstance(metrics, dict) and metrics.get("error") == "Tesseract not found":
            try:
                if hasattr(panel, "metrics_label"):
                    panel.metrics_label.setText(
                        panel.tr("Error: Tesseract not found. Check CV Settings → OCR")
                    )
            except Exception:
                pass

            error_shown = getattr(panel, "_ocr_error_shown", False) if panel is not None else False
            if panel is not None and not error_shown:
                panel._ocr_error_shown = True
                parent = panel.window() if panel else None
                try:
                    msg = QMessageBox(parent)
                    msg.setIcon(QMessageBox.Warning)
                    msg.setWindowTitle("Tesseract OCR не найден")
                    msg.setText("Для распознавания текста необходим Tesseract OCR.")
                    msg.setInformativeText(
                        "Скачать и установить его можно с официального сайта.\n\n"
                        "Если Tesseract уже установлен, укажите путь к tesseract.exe в настройках:\n"
                        "CV Settings → OCR и Распознавание текста"
                    )
                    download_btn = msg.addButton("Скачать Tesseract", QMessageBox.ActionRole)
                    settings_btn = msg.addButton("Настройки", QMessageBox.ActionRole)
                    msg.addButton("Отмена", QMessageBox.RejectRole)
                    msg.exec()
                    if msg.clickedButton() == download_btn:
                        QDesktopServices.openUrl(QUrl("https://github.com/UB-Mannheim/tesseract/wiki"))
                    elif msg.clickedButton() == settings_btn:
                        if hasattr(panel, "mw") and hasattr(panel.mw, "open_settings_tab"):
                            panel.mw.open_settings_tab("cv")
                except Exception:
                    pass

        preview = self._finalize_preview(roi_img, mask, preview, params)
        return MethodResult(mask=mask, contours=contours, metrics=dict(metrics or {}), preview_qimg=preview)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        ocr_params = TextOCRParams.from_dict(params)
        mask, contours, metrics, preview = run_text_ocr(img, ocr_params, panel=panel)
        preview = self._finalize_preview(img, mask, preview, params)
        payload = dict(metrics or {})
        text_value = str(payload.get("ocr_text", "") or "")
        return CVResult(
            mask=mask,
            contours=contours,
            text=text_value,
            metrics=payload,
            preview_qimg=preview,
            data={
                "text": text_value,
                "ocr_lines": list(payload.get("ocr_lines", []) or []),
                "ocr_data": list(payload.get("ocr_data", []) or []),
            },
        )
