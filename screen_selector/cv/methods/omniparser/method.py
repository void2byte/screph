from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np
from PySide6.QtWidgets import QApplication, QMessageBox

from ..core.nodes import ImageToElementsMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param, simple_cut_param
from ..core.types import CVResult, MethodResult
from ...utils.roi import numpy_mask_to_qimage
from .runner import run_omniparser_method


def _open_omniparser_models_tab(panel) -> None:
    """Открывает вкладку «Модели OmniParser» в главном окне."""
    try:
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
        if hasattr(main_window, "tab_widget"):
            for i in range(main_window.tab_widget.count()):
                tab_text = main_window.tab_widget.tabText(i)
                if "Настройки CV" in tab_text or "cv" in tab_text.lower():
                    main_window.tab_widget.setCurrentIndex(i)
                    break
        cv_tab = getattr(main_window, "cv_settings_tab", None)
        if cv_tab and hasattr(cv_tab, "main_tabs"):
            for j in range(cv_tab.main_tabs.count()):
                tab_text = cv_tab.main_tabs.tabText(j)
                if "OmniParser" in tab_text or "omniparser" in tab_text.lower():
                    cv_tab.main_tabs.setCurrentIndex(j)
                    break
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
    except Exception:
        return


class OmniParserCVMethod(ImageToElementsMethod, OutputModePreviewMixin):
    name = "OmniParser"
    display_name = "OmniParser"
    step_type = "omniparser"
    category = "ai"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("confidence", "Confidence", "float", 0.3, 0.1, 0.9, 0.05),
            ParamDef("enable_captioning", "Captioning", "bool", True),
            ParamDef("interactable_only", "Interactable only", "bool", False),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        op_params = {
            "confidence": float(params.get("confidence", 0.3) or 0.3),
            "enable_captioning": bool(params.get("enable_captioning", True)),
            "interactable_only": bool(params.get("interactable_only", False)),
        }

        if hasattr(panel, "metrics_label"):
            try:
                panel.metrics_label.setText(panel.tr("OmniParser: детекция UI элементов..."))
                QApplication.processEvents()
            except Exception:
                pass

        contours, mask, extra_data = run_omniparser_method(roi_img, op_params, panel=panel)

        if isinstance(extra_data, dict) and extra_data.get("error"):
            error_msg = str(extra_data.get("error", "Unknown error") or "Unknown error")
            if "Model not found" in error_msg or "not downloaded" in error_msg.lower():
                msg_box = QMessageBox(panel)
                msg_box.setIcon(QMessageBox.Icon.Warning)
                msg_box.setWindowTitle(panel.tr("Модели OmniParser не найдены"))
                msg_box.setText(panel.tr("Для работы OmniParser необходимо скачать модели."))
                msg_box.setInformativeText(
                    panel.tr(
                        "Откройте вкладку «Модели OmniParser» и нажмите «Скачать».\n"
                        "Размер моделей ~550 МБ."
                    )
                )
                open_settings_btn = msg_box.addButton(
                    panel.tr("Открыть настройки"),
                    QMessageBox.ButtonRole.AcceptRole,
                )
                msg_box.addButton(panel.tr("Закрыть"), QMessageBox.ButtonRole.RejectRole)
                msg_box.setDefaultButton(open_settings_btn)
                msg_box.exec()
                if msg_box.clickedButton() == open_settings_btn:
                    _open_omniparser_models_tab(panel)
            else:
                msg = panel.tr(f"Ошибка OmniParser:\n{error_msg}")
                QMessageBox.warning(panel, panel.tr("Ошибка OmniParser"), msg)
            return MethodResult(mask=None, contours=None, metrics=dict(extra_data or {}), preview_qimg=None)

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
        return MethodResult(mask=mask, contours=contours, metrics=metrics, preview_qimg=preview)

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
