from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

import numpy as np
from PySide6.QtCore import QCoreApplication
from utils.qt_threading import is_qt_gui_thread, require_qt_gui_thread

from ..core.nodes import ImageToTextMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult, CVResultStatus
from .gui import TextOCRParams, DEFAULT_OCR_BACKEND, DEFAULT_OCR_PREPROCESS
from ..runtime_dependency_ui import open_runtime_dependency_settings_from_panel
from .runner import run_text_ocr

logger = logging.getLogger(__name__)


def _ocr_error_status_and_code(error_text: str) -> tuple[CVResultStatus, str]:
    normalized = str(error_text or "").strip().lower()
    if "tesseract not found" in normalized:
        return CVResultStatus.USER_CONFIG_ERROR, "ocr_tesseract_unavailable"
    if "please select a region" in normalized:
        return CVResultStatus.USER_CONFIG_ERROR, "ocr_region_missing"
    if "region too small" in normalized:
        return CVResultStatus.USER_CONFIG_ERROR, "ocr_region_too_small"
    return CVResultStatus.RUNTIME_ERROR, "ocr_runtime_error"


def _ocr_result_from_payload(
    *,
    mask,
    contours,
    metrics: Dict[str, Any],
    preview,
    text_value: str = "",
    data: Dict[str, Any] | None = None,
    source: str = "text_ocr",
) -> CVResult:
    payload = dict(metrics or {})
    error_text = str(payload.get("error") or "").strip()
    if error_text:
        explicit_code = str(payload.get("error_code") or "")
        if explicit_code in {"ocr_backend_unavailable", "ocr_backend_invalid"}:
            status, code = CVResultStatus.USER_CONFIG_ERROR, explicit_code
        else:
            status, code = _ocr_error_status_and_code(error_text)
        return CVResult.failure(
            error_text,
            status=status,
            code=code,
            source=source,
            metrics=payload,
            mask=mask,
            contours=contours,
            text=text_value,
            preview_qimg=preview,
            data=dict(data or {}),
        )
    if not str(text_value or "").strip() and not bool(contours):
        return CVResult.empty(
            mask=mask,
            contours=contours,
            text=text_value,
            metrics=payload,
            preview_qimg=preview,
            data=dict(data or {}),
        )
    return CVResult(
        mask=mask,
        contours=contours,
        text=text_value,
        metrics=payload,
        preview_qimg=preview,
        data=dict(data or {}),
    )


class TextOCRCVMethod(ImageToTextMethod, OutputModePreviewMixin):
    name = "Text / OCR"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Text / OCR")
    step_type = "text_ocr"
    presentation_support = "exact_mask"
    category = "text"
    terminal_in_pipeline = True
    pipeline_param_exclude = ("save_image_to_results",)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "backend",
                QCoreApplication.translate("CVParameterLabels", "Движок и модель"),
                "choice",
                DEFAULT_OCR_BACKEND,
                choices=(
                    Choice("tesseract", QCoreApplication.translate("CVParameterLabels", "Tesseract")),
                    Choice("rapidocr_ppocrv6_tiny", QCoreApplication.translate("CVParameterLabels", "RapidOCR · PP-OCRv6 tiny · EN · CPU")),
                    Choice("rapidocr_ppocrv6_small", QCoreApplication.translate("CVParameterLabels", "RapidOCR · PP-OCRv6 small · EN · CPU")),
                    Choice("rapidocr_ppocrv5_cyrillic", QCoreApplication.translate("CVParameterLabels", "RapidOCR · PP-OCRv5 Cyrillic · RU/EN · CPU")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Выбор сохраняется в параметрах операции и схеме обработки. RapidOCR устанавливается отдельно через «Компоненты и среды» или по запросу агенту."),
            ),
            ParamDef("conf_min", QCoreApplication.translate("CVParameterLabels", "conf≥"), "int", 40, 0, 100, 1),
            ParamDef("psm", QCoreApplication.translate("CVParameterLabels", "psm"), "int", 6, 0, 13, 1, help=QCoreApplication.translate("CVParameterLabels", "Только Tesseract; RapidOCR использует выбранный профиль модели.")),
            ParamDef("oem", QCoreApplication.translate("CVParameterLabels", "oem"), "int", 3, 0, 3, 1, help=QCoreApplication.translate("CVParameterLabels", "Только Tesseract; RapidOCR использует выбранный профиль модели.")),
            ParamDef("scale", QCoreApplication.translate("CVParameterLabels", "x"), "int", 2, 1, 4, 1),
            ParamDef(
                "preprocess",
                QCoreApplication.translate("CVParameterLabels", "Preprocess"),
                "choice",
                DEFAULT_OCR_PREPROCESS,
                choices=(Choice("none", QCoreApplication.translate("CVParameterLabels", "none")), Choice("otsu", QCoreApplication.translate("CVParameterLabels", "otsu")), Choice("adaptive", QCoreApplication.translate("CVParameterLabels", "adaptive"))),
            ),
            ParamDef("invert", QCoreApplication.translate("CVParameterLabels", "Invert"), "bool", False),
            ParamDef("dpi", QCoreApplication.translate("CVParameterLabels", "dpi"), "int", 300, 70, 600, 10, help=QCoreApplication.translate("CVParameterLabels", "Только Tesseract; RapidOCR использует выбранный профиль модели.")),
            ParamDef("language", QCoreApplication.translate("CVParameterLabels", "lang"), "str", "", help=QCoreApplication.translate("CVParameterLabels", "Только Tesseract: коды языков или auto. Языки RapidOCR определяются выбранной моделью.")),
            ParamDef("save_image_to_results", QCoreApplication.translate("CVParameterLabels", "Сохранять ROI в результаты"), "bool", False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        if panel is None:
            return defaults_from_schema(self.get_params_schema(None))
        from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel

        mode = cv_method_catalog_mode_for_panel(panel, context="TextOCR.authoring_defaults")
        if mode is None:
            raise ValueError("OCR authoring requires an available CV mode")
        return self.get_authoring_defaults(panel, cv_mode=mode)

    def get_authoring_defaults(self, panel, *, cv_mode, explicit_params=None) -> Dict[str, Any]:
        from .settings_access import ocr_backend_preference_for_panel

        defaults = defaults_from_schema(self.get_params_schema(None))
        explicit = dict(explicit_params or {})
        backend = (explicit["backend"] if "backend" in explicit else
                   ocr_backend_preference_for_panel(panel, cv_mode=cv_mode, default=DEFAULT_OCR_BACKEND))
        self._validate_authoring_backend(backend)
        defaults.update(explicit)
        defaults["backend"] = backend
        return defaults

    def remember_authoring_params(self, panel, params: Dict[str, Any], *, cv_mode) -> None:
        if "backend" not in params:
            return
        from .settings_access import remember_ocr_backend_for_panel

        self._validate_authoring_backend(params["backend"])
        remember_ocr_backend_for_panel(panel, params["backend"], cv_mode=cv_mode)

    def _validate_authoring_backend(self, backend) -> None:
        backend_param = next(param for param in self.get_params_schema(None) if param.name == "backend")
        if backend not in tuple(choice.value for choice in backend_param.choices):
            raise ValueError(QCoreApplication.translate(
                "TextOCRCVMethod", "Неизвестный движок OCR: {}. Выберите поддерживаемый движок и модель."
            ).format(backend))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        ocr_params = TextOCRParams.from_dict(params)

        if hasattr(panel, "metrics_label") and is_qt_gui_thread():
            try:
                from PySide6.QtWidgets import QApplication
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "TextOCRCVMethod",
                        "Распознавание текста...",
                    )
                )
                QApplication.processEvents()
            except Exception:
                logger.exception("Failed to update OCR metrics label")
        elif hasattr(panel, "metrics_label"):
            logger.error("Refusing to update OCR metrics label from non-GUI thread")

        mask, contours, metrics, preview = run_text_ocr(roi_img, ocr_params, panel=panel)

        payload = dict(metrics or {})
        if payload.get("error") and (
            payload.get("error_code") in {"ocr_backend_unavailable", "ocr_backend_invalid"}
            or payload.get("error") == "Tesseract not found"
        ):
            self._show_backend_error(panel, payload)

        preview = self._finalize_preview(roi_img, mask, preview, params)
        payload = dict(metrics or {})
        text_value = str(payload.get("ocr_text", "") or "")
        return _ocr_result_from_payload(
            mask=mask,
            contours=contours,
            metrics=payload,
            text_value=text_value,
            preview=preview,
        )

    def _show_backend_error(self, panel, metrics: Dict[str, Any]) -> None:
        if panel is None or getattr(panel, "_ocr_error_shown", False):
            return
        if not require_qt_gui_thread("show OCR setup dialog", logger):
            return
        from PySide6.QtWidgets import QMessageBox
        from ui_common.non_blocking_dialogs import show_non_blocking_action_message

        panel._ocr_error_shown = True
        dependency = str(metrics.get("ocr_dependency") or "ocr.runtime")
        msg = QMessageBox(panel.window())
        msg.setIcon(QMessageBox.Warning)
        msg.setWindowTitle(QCoreApplication.translate("TextOCRCVMethod", "OCR недоступен"))
        msg.setText(str(metrics.get("error") or ""))
        if metrics.get("error_code") == "ocr_backend_invalid":
            instruction = QCoreApplication.translate(
                "TextOCRCVMethod", "Выберите поддерживаемый вариант «Движок и модель» в параметрах операции Text / OCR."
            )
        else:
            instruction = QCoreApplication.translate(
                "TextOCRCVMethod", "Установите или почините компонент {} в разделе «Компоненты и среды», затем повторите распознавание."
            ).format(dependency)
        msg.setInformativeText(instruction)
        dependencies_btn = msg.addButton(
            QCoreApplication.translate("TextOCRCVMethod", "Открыть зависимости"), QMessageBox.ActionRole
        )
        msg.addButton(QCoreApplication.translate("TextOCRCVMethod", "Закрыть"), QMessageBox.RejectRole)
        show_non_blocking_action_message(
            msg,
            {dependencies_btn: lambda: open_runtime_dependency_settings_from_panel(
                panel, dependency, fallback_settings_key="cv"
            )},
        )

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
        data = {
            "text": text_value,
            "ocr_lines": list(payload.get("ocr_lines", []) or []),
            "ocr_data": list(payload.get("ocr_data", []) or []),
        }
        return _ocr_result_from_payload(
            mask=mask,
            contours=contours,
            metrics=payload,
            text_value=text_value,
            preview=preview,
            data=data,
        )
