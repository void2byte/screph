from __future__ import annotations

from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication, QMessageBox
from vision.cv_algorithms.contours import extract_contours
from vision.cv_algorithms.segmentation import run_yolo_segmentation

from ..core.mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from ..core.nodes import ImageToDetectionsMethod
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
    simple_cut_param,
)
from ..core.types import CVResult, MethodResult
from ...utils.roi import numpy_mask_to_qimage


def _open_yolo_models_tab(panel) -> None:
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
            main_window = MainWindow()
        if hasattr(main_window, "tab_widget"):
            for i in range(main_window.tab_widget.count()):
                tab_text = main_window.tab_widget.tabText(i)
                if "YOLO" in tab_text or "yolo" in tab_text.lower():
                    main_window.tab_widget.setCurrentIndex(i)
                    break
        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
    except Exception:
        return


def _get_active_yolo_model(panel, model_type: str = "segment") -> str:
    try:
        from gui.main_window import MainWindow

        app = QApplication.instance()
        if app:
            for widget in app.topLevelWidgets():
                if isinstance(widget, MainWindow):
                    if hasattr(widget, "yolo_models_tab"):
                        yolo_tab = widget.yolo_models_tab
                        if model_type == "segment":
                            return yolo_tab.get_active_segment_model()
                        if model_type == "detect":
                            return yolo_tab.get_active_detect_model()
                        if model_type == "pose":
                            return yolo_tab.get_active_pose_model()
                    break
    except Exception:
        pass
    defaults = {
        "segment": "yolov8n-seg.pt",
        "detect": "yolov8n.pt",
        "pose": "yolov8n-pose.pt",
    }
    return defaults.get(model_type, "yolov8n-seg.pt")


class YoloSegCVMethod(
    ImageToDetectionsMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    name = "Seg-YOLO"
    display_name = "Segmentation (YOLO)"
    step_type = "yolo_seg"
    category = "segmentation"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("model_path", "Model", "str", "yolov8n-seg.pt"),
            ParamDef("confidence", "Confidence", "float", 0.5, 0.0, 1.0, 0.05),
            ParamDef(
                "pick_strategy",
                "Pick strategy",
                "choice",
                "all",
                choices=(
                    Choice("all", "all"),
                    Choice("center", "center"),
                    Choice("largest", "largest"),
                ),
            ),
            ParamDef("custom_classes", "Classes (comma-separated)", "str", ""),
            *morphology_params(),
            *contour_filter_params(),
            simple_cut_param(False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _show_error(self, panel, model_path: str, error_msg: str) -> None:
        if panel is None:
            return
        if "ultralytics not installed" in error_msg:
            msg = panel.tr(
                "Библиотека ultralytics не установлена.\n\n"
                "Установите её командой:\n"
                "pip install ultralytics"
            )
            QMessageBox.warning(panel, panel.tr("Ошибка YOLO"), msg)
            return

        if (
            "unable to load" in error_msg.lower()
            or "not found" in error_msg.lower()
            or "no such file" in error_msg.lower()
        ):
            msg_box = QMessageBox(panel)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle(panel.tr("Модель YOLO не найдена"))
            msg_box.setText(panel.tr("Не удалось загрузить модель YOLO:"))
            msg_box.setInformativeText(f"{model_path}")
            msg_box.setDetailedText(
                panel.tr(
                    "Для работы режима Seg-YOLO необходимо:\n"
                    "1. Открыть настройки YOLO\n"
                    "2. Выбрать модель сегментации из списка\n"
                    "3. Нажать кнопку 'Загрузить'\n"
                    "4. Выбрать загруженную модель как активную"
                )
            )
            open_settings_btn = msg_box.addButton(
                panel.tr("Открыть настройки YOLO"),
                QMessageBox.ButtonRole.AcceptRole,
            )
            msg_box.addButton(panel.tr("Закрыть"), QMessageBox.ButtonRole.RejectRole)
            msg_box.setDefaultButton(open_settings_btn)
            msg_box.exec()
            if msg_box.clickedButton() == open_settings_btn:
                _open_yolo_models_tab(panel)
            return

        msg = panel.tr(f"Ошибка YOLO сегментации:\n{error_msg}")
        QMessageBox.warning(panel, panel.tr("Ошибка YOLO"), msg)

    def _run_core(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        show_errors: bool,
    ) -> tuple[np.ndarray | None, Any, Dict[str, Any], Any]:
        model_path = str(params.get("model_path", "") or "").strip()
        if not model_path or model_path == "yolov8n-seg.pt":
            model_path = _get_active_yolo_model(panel, "segment")

        confidence = float(params.get("confidence", 0.5) or 0.5)
        pick_strategy = str(params.get("pick_strategy", "all") or "all")
        raw_classes = str(params.get("custom_classes", "") or "").strip()
        custom_classes: List[str] = [c.strip() for c in raw_classes.split(",") if c.strip()] if raw_classes else []

        mask, raw_metrics = run_yolo_segmentation(
            roi_img,
            model_path=model_path,
            confidence=confidence,
            pick_strategy=pick_strategy,
            custom_classes=custom_classes,
        )

        if isinstance(raw_metrics, dict) and raw_metrics.get("error"):
            if show_errors:
                self._show_error(panel, model_path, str(raw_metrics.get("error") or "Unknown error"))
            return None, None, dict(raw_metrics or {}), None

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
                circularity = 4 * np.pi * area / (perimeter * perimeter) if perimeter > 0 else 0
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
                key: value for key, value in raw_metrics.items() if key != "instance_contours"
            }

        metrics: Dict[str, Any] = {}
        metrics.update(metrics_clean)
        if isinstance(stats, dict):
            metrics.update(stats)

        return mask, contours, metrics, preview

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        mask, contours, metrics, preview = self._run_core(
            panel,
            roi_img,
            params,
            show_errors=True,
        )
        return MethodResult(mask=mask, contours=contours, metrics=metrics, preview_qimg=preview)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        mask, contours, metrics, preview = self._run_core(
            panel,
            img,
            params,
            show_errors=False,
        )
        payload = dict(metrics or {})
        detections = {
            "objects": int(payload.get("objects", 0) or 0),
            "classes": int(payload.get("classes", 0) or 0),
            "class_names": list(payload.get("class_names", []) or []),
        }
        return CVResult(
            mask=mask,
            contours=contours,
            detections=detections,
            metrics=payload,
            preview_qimg=preview,
            data={"detections": detections},
        )
