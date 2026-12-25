from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from utils.qt_threading import require_qt_gui_thread
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.segmentation import run_yolo_segmentation
from vision.cv_algorithms.detection_records import copy_detection_records

from ..core.mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from ..core.nodes import ImageToDetectionsMethod
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
)
from ..core.types import CVResult, CVResultStatus
from ..runtime_dependency_ui import open_runtime_dependency_settings_from_panel
from ...utils.roi import numpy_mask_to_qimage

logger = logging.getLogger(__name__)


def _open_yolo_models_tab(panel) -> None:
    if not require_qt_gui_thread("open YOLO models tab", logger):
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
            main_window = MainWindow()
        page_index = main_window._page_index_for_attr("yolo_models_tab")
        if page_index >= 0:
            main_window._select_page_index(page_index)
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
    except Exception:
        logger.exception("Failed to open YOLO models tab")


def yolo_error_action(panel, error_msg: str):
    """Return the button label and callback that lead to the fix of a YOLO error.

    CV runs in a worker thread, where the method cannot show its own dialog. The
    apply handler adds this action to its warning on the GUI thread.
    """
    error = str(error_msg or "").lower()
    if "ultralytics not installed" in error:
        return (
            QCoreApplication.translate("YoloSegCVMethod", "Открыть ML-зависимости"),
            lambda: open_runtime_dependency_settings_from_panel(panel, "ml.runtime"),
        )
    if "model file not found" in error:
        return (
            QCoreApplication.translate("YoloSegCVMethod", "Открыть настройки YOLO"),
            lambda: _open_yolo_models_tab(panel),
        )
    return None, None


class YoloSegCVMethod(
    ImageToDetectionsMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    name = "Seg-YOLO"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Segmentation (YOLO)")
    step_type = "yolo_seg"
    presentation_support = "exact_mask"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("model_path", QCoreApplication.translate("CVParameterLabels", "Model"), "str", "yolov8n-seg.pt"),
            ParamDef("confidence", QCoreApplication.translate("CVParameterLabels", "Confidence"), "float", 0.5, 0.0, 1.0, 0.05),
            ParamDef(
                "pick_strategy",
                QCoreApplication.translate("CVParameterLabels", "Pick strategy"),
                "choice",
                "all",
                choices=(
                    Choice("all", QCoreApplication.translate("CVParameterLabels", "all")),
                    Choice("center", QCoreApplication.translate("CVParameterLabels", "center")),
                    Choice("largest", QCoreApplication.translate("CVParameterLabels", "largest")),
                ),
            ),
            ParamDef("custom_classes", QCoreApplication.translate("CVParameterLabels", "Classes (comma-separated)"), "str", ""),
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _show_error(self, panel, model_path: str, error_msg: str) -> None:
        if panel is None:
            return
        if not require_qt_gui_thread("show YOLO error dialog", logger):
            return
        from PySide6.QtWidgets import QMessageBox
        from ui_common import notifications
        from ui_common.non_blocking_dialogs import show_non_blocking_action_message
        if "ultralytics not installed" in error_msg:
            msg_box = QMessageBox(panel)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle(
                QCoreApplication.translate("YoloSegCVMethod", "Ошибка YOLO")
            )
            msg_box.setText(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Библиотека ultralytics недоступна для выбранного runtime.",
                )
            )
            msg_box.setInformativeText(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Установите или почините ML runtime через общий менеджер "
                    "зависимостей Screph. Ручной pip в системный Python не "
                    "используется как путь по умолчанию.",
                )
            )
            open_btn = msg_box.addButton(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Открыть ML-зависимости",
                ),
                QMessageBox.ActionRole,
            )
            msg_box.addButton(
                QCoreApplication.translate("YoloSegCVMethod", "Закрыть"),
                QMessageBox.RejectRole,
            )
            show_non_blocking_action_message(
                msg_box,
                {open_btn: lambda: open_runtime_dependency_settings_from_panel(panel, "ml.runtime")},
            )
            return

        if (
            "unable to load" in error_msg.lower()
            or "not found" in error_msg.lower()
            or "no such file" in error_msg.lower()
        ):
            msg_box = QMessageBox(panel)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle(
                QCoreApplication.translate("YoloSegCVMethod", "Модель YOLO не найдена")
            )
            msg_box.setText(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Не удалось загрузить модель YOLO:",
                )
            )
            msg_box.setInformativeText(f"{model_path}")
            msg_box.setDetailedText(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Для работы режима Seg-YOLO необходимо:\n"
                    "1. Открыть настройки YOLO\n"
                    "2. Выбрать модель сегментации из списка\n"
                    "3. Нажать кнопку 'Загрузить'\n"
                    "4. Выбрать загруженную модель как активную",
                )
            )
            open_settings_btn = msg_box.addButton(
                QCoreApplication.translate(
                    "YoloSegCVMethod",
                    "Открыть настройки YOLO",
                ),
                QMessageBox.ButtonRole.AcceptRole,
            )
            msg_box.addButton(
                QCoreApplication.translate("YoloSegCVMethod", "Закрыть"),
                QMessageBox.ButtonRole.RejectRole,
            )
            msg_box.setDefaultButton(open_settings_btn)
            show_non_blocking_action_message(
                msg_box, {open_settings_btn: lambda: _open_yolo_models_tab(panel)}
            )
            return

        msg = QCoreApplication.translate(
            "YoloSegCVMethod",
            "Ошибка YOLO сегментации:\n{}",
        ).format(error_msg)
        notifications.warning(
            panel,
            QCoreApplication.translate("YoloSegCVMethod", "Ошибка YOLO"),
            msg,
        )

    def _run_core(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        show_errors: bool,
    ) -> tuple[np.ndarray | None, Any, Any, Dict[str, Any], Any]:
        settings_manager = getattr(
            getattr(panel, "mw", None),
            "settings_manager",
            None,
        )
        from vision.model_settings_access import load_yolo_runtime_settings

        runtime_settings = load_yolo_runtime_settings(
            settings_manager,
            context="YoloSegCVMethod",
            report_missing_backend=panel is not None,
        )
        model_path = str(params.get("model_path", "") or "").strip()
        if not model_path or model_path == "yolov8n-seg.pt":
            model_path = (
                runtime_settings.get_loaded_model("segment") or "yolov8n-seg.pt"
            )
        model_path = str(runtime_settings.checkpoint_path(model_path))

        confidence = float(params.get("confidence", 0.5))
        pick_strategy = str(params.get("pick_strategy", "all") or "all")
        raw_classes = str(params.get("custom_classes", "") or "").strip()
        custom_classes: List[str] = (
            [c.strip() for c in raw_classes.split(",") if c.strip()]
            if raw_classes
            else []
        )
        device = None
        try:
            if runtime_settings.use_gpu:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            else:
                device = "cpu"
        except ImportError:
            device = "cpu"

        mask, raw_metrics = run_yolo_segmentation(
            roi_img,
            model_path=model_path,
            confidence=confidence,
            pick_strategy=pick_strategy,
            custom_classes=custom_classes,
            device=device,
            settings_manager=settings_manager,
        )

        if isinstance(raw_metrics, dict) and raw_metrics.get("error"):
            if show_errors:
                self._show_error(
                    panel, model_path, str(raw_metrics.get("error") or "Unknown error")
                )
            return None, None, None, dict(raw_metrics or {}), None

        try:
            detections = copy_detection_records(raw_metrics.get("detections"))
        except (AttributeError, ValueError) as exc:
            return None, None, None, {"error": str(exc)}, None

        mask = self._apply_morph_ops(params, mask)

        instance_contours = []
        if isinstance(raw_metrics, dict):
            try:
                instance_contours = raw_metrics.get("instance_contours", []) or []
            except Exception:
                instance_contours = []

        stats: Dict[str, Any] = {}
        contours = None
        if instance_contours:
            area_min = float(params.get("contour_area_min", 0.0) or 0.0)
            area_max = float(params.get("contour_area_max", 999999.0) or 999999.0)
            circ_min = float(params.get("contour_circ_min", 0.0) or 0.0)
            filtered = []
            for contour in instance_contours:
                area = cv2.contourArea(contour)
                if area < area_min or area > area_max:
                    continue
                perimeter = cv2.arcLength(contour, True)
                circularity = (
                    4 * np.pi * area / (perimeter * perimeter) if perimeter > 0 else 0
                )
                if circularity >= circ_min:
                    filtered.append(contour)
            contours = filtered
            stats = {"contours_count": len(filtered)}
        else:
            filters = self._get_contour_filters(params, default_area_min=0.0)
            contours, stats = extract_contours(mask, filters)

        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)

        metrics_clean: Dict[str, Any] = {}
        if isinstance(raw_metrics, dict):
            metrics_clean = {
                key: value
                for key, value in raw_metrics.items()
                if key not in {"instance_contours", "detections"}
            }

        metrics: Dict[str, Any] = {}
        metrics.update(metrics_clean)
        if isinstance(stats, dict):
            metrics.update(stats)

        return mask, contours, detections, metrics, preview

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        mask, contours, detections, metrics, preview = self._run_core(
            panel,
            roi_img,
            params,
            show_errors=True,
        )
        if isinstance(metrics, dict) and metrics.get("error"):
            return CVResult.failure(
                str(metrics.get("error") or "Unknown YOLO error"),
                code="yolo_runtime_error",
                source=self.step_type,
                metrics=metrics,
            )
        return CVResult(
            mask=mask, contours=contours, detections=detections, metrics=metrics, preview_qimg=preview,
            status=CVResultStatus.OK if detections else CVResultStatus.OK_EMPTY,
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        mask, contours, detections, metrics, preview = self._run_core(
            panel,
            img,
            params,
            show_errors=False,
        )
        payload = dict(metrics or {})
        if payload.get("error"):
            return CVResult.failure(
                str(payload.get("error") or "Unknown YOLO error"),
                code="yolo_runtime_error",
                source=self.step_type,
                metrics=payload,
            )
        return CVResult(
            mask=mask,
            contours=contours,
            detections=detections,
            metrics=payload,
            preview_qimg=preview,
            status=CVResultStatus.OK if detections else CVResultStatus.OK_EMPTY,
        )
