"""
Обработка изображений для CV Panel.

Содержит:
- ImageProcessor: класс для работы с полными масками и вырезками
- format_metrics_label: форматирование метрик алгоритмов
"""

import logging
from typing import Optional, Tuple, List
import cv2
import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtCore import QRectF

logger = logging.getLogger(__name__)


class ImageProcessor:
    """
    Обрабатывает логику применения алгоритмов к изображениям.

    Управляет полной маской и позволяет вырезать области из неё.
    Создаёт превью результатов.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Ссылка на CVPanel для доступа к данным и UI
        """
        self.panel = panel

    def extract_roi_from_full_mask(self, roi_rect) -> Tuple[Optional[np.ndarray], List]:
        """
        Вырезает область из полной маски.

        Args:
            roi_rect: QRectF с координатами области

        Returns:
            Tuple[mask, contours]: Вырезанная маска и найденные в ней контуры
        """
        full_mask = self.panel._full_image_mask
        if full_mask is None:
            return None, None

        x = int(roi_rect.x())
        y = int(roi_rect.y())
        w = int(roi_rect.width())
        h = int(roi_rect.height())

        # Проверяем границы
        full_h, full_w = full_mask.shape[:2]
        x = max(0, min(x, full_w - 1))
        y = max(0, min(y, full_h - 1))
        w = min(w, full_w - x)
        h = min(h, full_h - y)

        if w <= 0 or h <= 0:
            return None, None

        # Вырезаем область
        roi_mask = full_mask[y : y + h, x : x + w].copy()

        # Находим контуры в вырезанной области
        try:
            contours_raw, _ = cv2.findContours(
                roi_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            contours = list(contours_raw) if contours_raw else []
        except Exception as e:
            logger.warning(f"ImageProcessor: Ошибка поиска контуров: {e}")
            contours = []

        return roi_mask, contours

    def create_preview_from_mask(
        self, roi_img: np.ndarray, mask: np.ndarray
    ) -> Optional[QImage]:
        """
        Создаёт QImage превью из маски.

        Args:
            roi_img: Изображение области (numpy array BGR)
            mask: Маска области

        Returns:
            QImage или None
        """
        try:
            # Создаём визуализацию: оригинал с overlay маски
            if roi_img.ndim == 2:
                vis = cv2.cvtColor(roi_img, cv2.COLOR_GRAY2BGR)
            else:
                vis = roi_img.copy()

            # Накладываем маску зелёным цветом
            overlay = vis.copy()
            overlay[mask > 0] = [0, 255, 0]
            result = cv2.addWeighted(vis, 0.7, overlay, 0.3, 0)

            # Конвертируем в QImage
            h, w = result.shape[:2]
            rgb = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
            qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
            return qimg.copy()
        except Exception as e:
            logger.warning(f"ImageProcessor: Ошибка создания превью: {e}")
            return None

    def clear_data(self):
        """Очищает сохранённые данные полной маски."""
        self.panel._full_image_mask = None
        self.panel._full_image_contours = None
        self.panel._full_image_mode = None

    def has_full_mask(self) -> bool:
        """Проверяет, есть ли сохранённая полная маска."""
        return self.panel._full_image_mask is not None

    def store_full_mask(self, mask: np.ndarray, contours: List, mode: str):
        """
        Сохраняет полную маску для последующей вырезки.

        Args:
            mask: Маска всего изображения
            contours: Контуры
            mode: Имя режима алгоритма
        """
        self.panel._full_image_mask = mask.copy() if mask is not None else None
        self.panel._full_image_contours = contours
        self.panel._full_image_mode = mode
        logger.info(f"ImageProcessor: Полная маска сохранена для режима '{mode}'")


def format_metrics_label(panel, mode: str) -> str:
    """
    Форматирует метку с метриками для заданного режима.

    Args:
        panel: CVPanel
        mode: Название режима алгоритма

    Returns:
        Отформатированная строка метрик
    """
    metrics = panel.last_metrics or {}
    label = ""

    if mode == "Edges":
        label = panel.tr(
            f"Edges: {int(metrics.get('edges_count', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Color":
        label = panel.tr(
            f"Mask: {int(metrics.get('mask_pixels', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode in ("Seg-GrabCut", "Seg-Watershed"):
        label = panel.tr(
            f"FG px: {int(metrics.get('fg_pixels', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Seg-YOLO":
        objects = int(metrics.get("objects", 0))
        classes = int(metrics.get("classes", 0))
        class_names = metrics.get("class_names", [])
        names_str = ", ".join(class_names[:3]) + ("..." if len(class_names) > 3 else "")
        label = panel.tr(
            f"Objects: {objects}; Classes: {classes}; [{names_str}]; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Color-KMeans":
        k = metrics.get("k", metrics.get("cluster_pixels", 0))
        label = panel.tr(
            f"K={int(k)}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Hough-Lines":
        label = panel.tr(
            f"Lines: {int(metrics.get('lines', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Hough-Circles":
        label = panel.tr(
            f"Circles: {int(metrics.get('circles', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "MSER":
        label = panel.tr(
            f"Regions: {int(metrics.get('regions', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Connected-Components":
        label = panel.tr(
            f"Components: {int(metrics.get('components', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Contours":
        label = panel.tr(f"Contours: {int(metrics.get('contours_count', 0))}")
    elif mode == "Seg-Superpixels":
        label = panel.tr(
            f"Superpixels: {int(metrics.get('superpixels', 0))}; Contours: {int(metrics.get('contours_count', 0))}"
        )
    elif mode == "Pipeline":
        err = metrics.get("error", None)
        if err:
            label = panel.tr(f"Pipeline error: {str(err)}")
        else:
            warn = metrics.get("warning", None)
            cnt = int(metrics.get("contours_count", 0) or 0)
            steps = metrics.get("pipeline_steps", [])
            total_ms = 0.0
            try:
                for s in steps or []:
                    total_ms += float((s or {}).get("ms", 0.0) or 0.0)
            except Exception:
                total_ms = 0.0
            if warn:
                label = panel.tr(f"Pipeline: {str(warn)}; Contours: {cnt}")
            else:
                label = panel.tr(
                    f"Pipeline: steps={int(len(steps or []))}; {int(total_ms)}ms; Contours: {cnt}"
                )
    else:
        cnt = metrics.get("contours_count", 0)
        if cnt:
            label = panel.tr(f"Contours: {int(cnt)}")

    return label


def apply_output_mode_rgba(rgba: np.ndarray, mode: Optional[str]) -> np.ndarray:
    if rgba is None:
        return None
    if mode == "binary":
        alpha = rgba[:, :, 3]
        img = cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGRA)
        b, g, r, a = cv2.split(img)
        return cv2.merge([r, g, b, a])
    if mode == "grayscale":
        rgb = rgba[:, :, :3]
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        alpha = rgba[:, :, 3]
        return cv2.merge([gray, gray, gray, alpha])
    return rgba
