from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

import numpy as np
from PySide6.QtCore import QCoreApplication
from utils.qt_threading import is_qt_gui_thread, require_qt_gui_thread

from ..core.nodes import ImageToElementsMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult
from ..runtime_dependency_ui import open_runtime_dependency_settings_from_panel
from ...utils.roi import numpy_mask_to_qimage
from .runner import run_omniparser_method

logger = logging.getLogger(__name__)


def _open_omniparser_models_tab(panel) -> None:
    """Opens the "OmniParser models" tab in the main window."""
    if not require_qt_gui_thread("open OmniParser models tab", logger):
        return
    try:
        from PySide6.QtWidgets import QApplication
        from gui.main_window import MainWindow

        app = QApplication.instance()
        main_window = None
        if app:
            for widget in app.topLevelWidgets():
                if isinstance(widget, MainWindow):
                    main_window = widget
                    break
        if main_window is None:
            return
        page_index_for_attr = getattr(main_window, "_page_index_for_attr", None)
        select_page_index = getattr(main_window, "_select_page_index", None)
        if callable(page_index_for_attr) and callable(select_page_index):
            page_index = page_index_for_attr("cv_settings_tab")
            if page_index >= 0:
                select_page_index(page_index)
        cv_tab = getattr(main_window, "cv_settings_tab", None)
        if cv_tab is None:
            page_widget_for_attr = getattr(main_window, "_page_widget_for_attr", None)
            if callable(page_widget_for_attr):
                cv_tab = page_widget_for_attr("cv_settings_tab", create=True)
        if cv_tab is None:
            return
        # The subpage is created on first selection inside its own container.
        cv_tab.select_settings_subpage("omniparser_tab")
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
    except Exception:
        logger.exception("Failed to open OmniParser models tab")


def _is_omniparser_runtime_dependency_error(error_msg: str) -> bool:
    normalized = str(error_msg or "").lower()
    if "out of memory" in normalized:
        # The PyTorch message names the library, but the runtime is installed.
        return False
    runtime_markers = (
        "ml.runtime",
        "ultralytics",
        "torch",
        "transformers",
        "huggingface_hub",
        "module named",
        "not installed",
        "is unavailable",
        "недоступ",
        "не установлен",
    )
    return any(marker in normalized for marker in runtime_markers)


def _is_omniparser_model_missing_error(error_msg: str) -> bool:
    """Match the missing-model errors of vision.cv_algorithms.omniparser."""
    normalized = str(error_msg or "").lower()
    return "icon_detect не найдена" in normalized or "its model is missing" in normalized


def omniparser_error_action(panel, error_msg: str):
    """Return the button label and callback that lead to the fix of an error.

    CV runs in a worker thread, where the method cannot show its own dialog. The
    apply handler adds this action to its warning on the GUI thread.
    """
    if _is_omniparser_runtime_dependency_error(error_msg):
        return (
            QCoreApplication.translate("OmniParserCVMethod", "Открыть ML-зависимости"),
            lambda: open_runtime_dependency_settings_from_panel(panel, "ml.runtime"),
        )
    if _is_omniparser_model_missing_error(error_msg):
        return (
            QCoreApplication.translate("OmniParserCVMethod", "Открыть настройки"),
            lambda: _open_omniparser_models_tab(panel),
        )
    return None, None


class OmniParserCVMethod(ImageToElementsMethod, OutputModePreviewMixin):
    name = "OmniParser"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "OmniParser")
    step_type = "omniparser"
    presentation_support = "exact_mask"
    category = "ai"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("confidence", QCoreApplication.translate("CVParameterLabels", "Confidence"), "float", 0.3, 0.1, 0.9, 0.05),
            ParamDef("enable_captioning", QCoreApplication.translate("CVParameterLabels", "Captioning"), "bool", True),
            ParamDef("interactable_only", QCoreApplication.translate("CVParameterLabels", "Interactable only"), "bool", False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        op_params = {
            "confidence": float(params.get("confidence", 0.3) or 0.3),
            "enable_captioning": bool(params.get("enable_captioning", True)),
            "interactable_only": bool(params.get("interactable_only", False)),
        }

        if hasattr(panel, "metrics_label") and is_qt_gui_thread():
            try:
                from PySide6.QtWidgets import QApplication
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "OmniParser: детекция UI элементов...",
                    )
                )
                QApplication.processEvents()
            except Exception:
                logger.exception("Failed to update OmniParser metrics label")
        elif hasattr(panel, "metrics_label"):
            logger.error("Refusing to update OmniParser metrics label from non-GUI thread")

        contours, mask, extra_data = run_omniparser_method(roi_img, op_params, panel=panel)

        if isinstance(extra_data, dict) and extra_data.get("error"):
            error_msg = str(extra_data.get("error", "Unknown error") or "Unknown error")
            can_show_dialog = panel is not None and require_qt_gui_thread(
                "show OmniParser error dialog",
                logger,
            )
            if can_show_dialog:
                from PySide6.QtWidgets import QMessageBox
                from ui_common import notifications
                from ui_common.non_blocking_dialogs import show_non_blocking_action_message
            if not can_show_dialog:
                logger.error("OmniParser error requires user attention: %s", error_msg)
            elif _is_omniparser_runtime_dependency_error(error_msg):
                msg_box = QMessageBox(panel)
                msg_box.setIcon(QMessageBox.Icon.Warning)
                msg_box.setWindowTitle(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "ML runtime недоступен",
                    )
                )
                msg_box.setText(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "OmniParser runtime-зависимость недоступна.",
                    )
                )
                msg_box.setInformativeText(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Установите или почините ML runtime через общий "
                        "раздел «Компоненты и среды» Screph.\n\n{}",
                    ).format(error_msg)
                )
                open_btn = msg_box.addButton(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Открыть ML-зависимости",
                    ),
                    QMessageBox.ButtonRole.AcceptRole,
                )
                msg_box.addButton(
                    QCoreApplication.translate("OmniParserCVMethod", "Закрыть"),
                    QMessageBox.ButtonRole.RejectRole,
                )
                msg_box.setDefaultButton(open_btn)
                show_non_blocking_action_message(
                    msg_box,
                    {open_btn: lambda: open_runtime_dependency_settings_from_panel(panel, "ml.runtime")},
                )
            elif _is_omniparser_model_missing_error(error_msg):
                msg_box = QMessageBox(panel)
                msg_box.setIcon(QMessageBox.Icon.Warning)
                msg_box.setWindowTitle(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Модели OmniParser не найдены",
                    )
                )
                msg_box.setText(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Для работы OmniParser необходимо скачать модели.",
                    )
                )
                msg_box.setInformativeText(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Откройте вкладку «Модели OmniParser» и нажмите «Скачать».\n"
                        "Размер моделей ~550 МБ."
                    )
                )
                open_settings_btn = msg_box.addButton(
                    QCoreApplication.translate(
                        "OmniParserCVMethod",
                        "Открыть настройки",
                    ),
                    QMessageBox.ButtonRole.AcceptRole,
                )
                msg_box.addButton(
                    QCoreApplication.translate("OmniParserCVMethod", "Закрыть"),
                    QMessageBox.ButtonRole.RejectRole,
                )
                msg_box.setDefaultButton(open_settings_btn)
                show_non_blocking_action_message(
                    msg_box, {open_settings_btn: lambda: _open_omniparser_models_tab(panel)}
                )
            else:
                msg = QCoreApplication.translate(
                    "OmniParserCVMethod",
                    "Ошибка OmniParser:\n{}",
                ).format(error_msg)
                notifications.warning(
                    panel,
                    QCoreApplication.translate("OmniParserCVMethod", "Ошибка OmniParser"),
                    msg,
                )
            return CVResult.failure(
                error_msg,
                code="omniparser_runtime_error",
                source=self.step_type,
                metrics=dict(extra_data or {}),
            )

        preview = numpy_mask_to_qimage(mask) if mask is not None else None

        metrics: Dict[str, Any] = {
            "count": (extra_data or {}).get("count", 0) if isinstance(extra_data, dict) else 0,
            "elements": (extra_data or {}).get("elements", []) if isinstance(extra_data, dict) else [],
            "labels": (extra_data or {}).get("labels", []) if isinstance(extra_data, dict) else [],
            "confidences": (extra_data or {}).get("confidences", []) if isinstance(extra_data, dict) else [],
            "bboxes": (extra_data or {}).get("bboxes", []) if isinstance(extra_data, dict) else [],
        }
        if metrics.get("count", 0) > 0:
            labels_preview = ", ".join(list(metrics.get("labels", []))[:5])
            if metrics["count"] > 5:
                labels_preview += f" (+{metrics['count'] - 5})"
            metrics["labels_preview"] = labels_preview

        preview = self._finalize_preview(roi_img, mask, preview, params)
        return CVResult(mask=mask, contours=contours, metrics=metrics, preview_qimg=preview)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        op_params = {
            "confidence": float(params.get("confidence", 0.3) or 0.3),
            "enable_captioning": bool(params.get("enable_captioning", True)),
            "interactable_only": bool(params.get("interactable_only", False)),
        }
        contours, mask, extra_data = run_omniparser_method(img, op_params, panel=panel)
        payload = dict(extra_data or {})
        if payload.get("error"):
            return CVResult.failure(
                str(payload.get("error") or "Unknown OmniParser error"),
                code="omniparser_runtime_error",
                source=self.step_type,
                metrics=payload,
                data={"elements": []},
            )
        preview = numpy_mask_to_qimage(mask) if mask is not None else None
        preview = self._finalize_preview(img, mask, preview, params)
        return CVResult(
            mask=mask,
            contours=contours,
            elements=list(payload.get("elements", []) or []),
            metrics=payload,
            preview_qimg=preview,
            data={"elements": list(payload.get("elements", []) or [])},
        )
