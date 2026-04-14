"""
Обработчик выбора сегмента кликом.

Управляет режимом выбора сегментов на canvas и поиском контура по клику.
"""

import logging
from typing import Optional, Tuple, List
import cv2
import numpy as np

logger = logging.getLogger(__name__)


class SegmentClickHandler:
    """
    Обработчик выбора сегмента кликом на canvas.

    Для сегментационных алгоритмов (Seg-GrabCut, Seg-Watershed, Seg-Superpixels, Seg-YOLO)
    при включённом режиме "Всё изображение" пользователь может кликнуть на объект
    для его вырезки вместо выделения ROI.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Ссылка на CVPanel для доступа к UI и данным
        """
        self.panel = panel
        self._is_active = False
        self._selected_idx = None
        self._selected_indices: List[int] = []  # Для множественного выбора (Ctrl+Click)
        self._hover_idx = None

    @property
    def is_active(self) -> bool:
        """Активен ли режим выбора сегмента кликом."""
        return self._is_active and self.panel._full_image_contours is not None

    @property
    def selected_segment_idx(self) -> Optional[int]:
        """Индекс выбранного сегмента (последний выбранный)."""
        return self._selected_idx

    @property
    def selected_segment_indices(self) -> List[int]:
        """Список индексов выбранных сегментов (для множественного выбора)."""
        return self._selected_indices.copy()

    def enable(self):
        """Включает режим выбора сегмента кликом."""
        from PySide6.QtCore import Qt

        self._is_active = True
        self._selected_idx = None
        self._selected_indices = []  # Очищаем множественный выбор

        # Устанавливаем курсор "указатель" на canvas
        try:
            self.panel.mw.canvas_view.setCursor(Qt.CursorShape.PointingHandCursor)
        except Exception:
            pass

        logger.info(
            "Режим выбора сегмента включён. Кликните на объект (Ctrl+клик для множественного выбора)."
        )

    def disable(self):
        """Выключает режим выбора сегмента кликом."""
        from PySide6.QtCore import Qt

        self._is_active = False
        self._selected_idx = None
        self._selected_indices = []  # Очищаем множественный выбор

        # Восстанавливаем курсор
        try:
            self.panel.mw.canvas_view.setCursor(Qt.CursorShape.ArrowCursor)
        except Exception:
            pass

    def clear_selection(self):
        """Очищает выбор сегментов без отключения режима."""
        self._selected_idx = None
        self._selected_indices = []
        logger.debug("SegmentClickHandler: Выбор очищен")

    def find_contour_at_point(
        self, pos_x: int, pos_y: int, max_radius: float = 50.0
    ) -> Optional[int]:
        """
        Находит контур по координатам клика.

        Стратегия поиска (унифицированная):
        1. Точное попадание внутрь контура (pointPolygonTest >= 0)
        2. Ближайший контур в пределах max_radius

        Args:
            pos_x, pos_y: Координаты точки
            max_radius: Максимальный радиус поиска (по умолчанию 50px)

        Returns:
            Индекс найденного контура или None
        """
        contours = self.panel._full_image_contours
        if contours is None or len(contours) == 0:
            logger.warning(
                "SegmentClickHandler.find_contour_at_point: Нет контуров для режима '%s' (pos=%s,%s)",
                getattr(self.panel, "_full_image_mode", "unknown"),
                pos_x,
                pos_y,
            )
            return None

        try:
            # Единая стратегия: используем _find_contour_in_radius который
            # сначала проверяет точное попадание, потом ближайший в радиусе
            idx = self._find_contour_in_radius(pos_x, pos_y, max_radius=max_radius)
            if idx is not None:
                return idx

            logger.debug(
                "SegmentClickHandler.find_contour_at_point: Контур не найден в радиусе %.0fpx (pos=%s,%s, mode=%s)",
                max_radius,
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
            )
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.find_contour_at_point: Ошибка поиска контура (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
        return None

    def handle_click(self, pos_x: int, pos_y: int, ctrl_pressed: bool = False) -> bool:
        """
        Обрабатывает клик на canvas.

        Args:
            pos_x, pos_y: Координаты клика
            ctrl_pressed: True если Ctrl зажат (множественный выбор)

        Returns:
            bool: True если сегмент найден
        """
        if not self.is_active:
            logger.warning(
                "SegmentClickHandler.handle_click: Режим не активен или нет контуров (pos=%s,%s, mode=%s)",
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
            )
            return False
        try:
            logger.debug(
                "SegmentClickHandler.handle_click: Клик по изображению (pos=%s,%s, mode=%s, ctrl=%s)",
                pos_x,
                pos_y,
                getattr(self.panel, "_full_image_mode", "unknown"),
                ctrl_pressed,
            )
            clicked_idx = self.find_contour_at_point(pos_x, pos_y)
            if clicked_idx is None:
                logger.info(
                    "SegmentClickHandler: Клик (%s,%s) не попал ни в один контур (mode=%s)",
                    pos_x,
                    pos_y,
                    getattr(self.panel, "_full_image_mode", "unknown"),
                )
                return False

            # Обработка множественного выбора (Ctrl+Click)
            if ctrl_pressed:
                if clicked_idx in self._selected_indices:
                    # Снимаем выбор с сегмента
                    self._selected_indices.remove(clicked_idx)
                    logger.info(
                        "SegmentClickHandler: Сегмент #%s убран из выбора (всего: %s)",
                        clicked_idx,
                        len(self._selected_indices),
                    )
                else:
                    # Добавляем сегмент к выбору
                    self._selected_indices.append(clicked_idx)
                    logger.info(
                        "SegmentClickHandler: Сегмент #%s добавлен к выбору (всего: %s)",
                        clicked_idx,
                        len(self._selected_indices),
                    )
                # Устанавливаем последний выбранный как текущий
                self._selected_idx = clicked_idx if self._selected_indices else None
            else:
                # Обычный клик — одиночный выбор
                logger.info("SegmentClickHandler: Выбран сегмент #%s", clicked_idx)
                self._selected_idx = clicked_idx
                self._selected_indices = [clicked_idx]

            return True
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.handle_click: Ошибка обработки клика (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
            return False

    def _find_contour_in_radius(
        self, pos_x: int, pos_y: int, max_radius: float = 50.0
    ) -> Optional[int]:
        """
        Находит контур в пределах заданного радиуса от точки.

        Сначала проверяет точное попадание (внутрь контура),
        затем ищет ближайший контур по расстоянию до границы.

        Args:
            pos_x, pos_y: Координаты точки
            max_radius: Максимальный радиус поиска (в пикселях)

        Returns:
            Индекс найденного контура или None
        """
        contours = self.panel._full_image_contours
        if contours is None or len(contours) == 0:
            return None

        best_idx = None
        best_dist = float("inf")

        for idx, contour in enumerate(contours):
            # pointPolygonTest возвращает:
            # > 0: точка внутри контура
            # = 0: точка на границе
            # < 0: точка снаружи (абсолютное значение = расстояние до границы)
            dist = cv2.pointPolygonTest(contour, (float(pos_x), float(pos_y)), True)

            if dist >= 0:
                # Точка внутри или на границе — сразу возвращаем
                return idx

            # Точка снаружи — проверяем расстояние
            abs_dist = abs(dist)
            if abs_dist < best_dist and abs_dist <= max_radius:
                best_dist = abs_dist
                best_idx = idx

        return best_idx

    def handle_hover(self, pos_x: int, pos_y: int) -> Optional[int]:
        """
        Обрабатывает наведение курсора — подсвечивает контур под курсором.

        Использует ту же логику поиска, что и handle_click:
        1. Сначала ищет точное попадание внутрь контура
        2. Если не попали — ищет ближайший контур в радиусе 50px

        Args:
            pos_x, pos_y: Координаты курсора (в координатах изображения)

        Returns:
            Индекс контура под курсором или None
        """
        if not self.is_active:
            return None
        try:
            # Используем унифицированную логику поиска (как в click)
            idx = self._find_contour_in_radius(pos_x, pos_y, max_radius=50.0)

            # Если индекс не изменился — не обновляем UI
            if idx == self._hover_idx:
                return idx

            self._hover_idx = idx

            # Обновляем подсветку
            try:
                if hasattr(self.panel, "set_hover_segment"):
                    self.panel.set_hover_segment(idx)
            except Exception as e:
                logger.exception(
                    "SegmentClickHandler.handle_hover: Ошибка подсветки сегмента #%s (pos=%s,%s): %s",
                    idx,
                    pos_x,
                    pos_y,
                    e,
                )
            return idx
        except Exception as e:
            logger.exception(
                "SegmentClickHandler.handle_hover: Ошибка обработки наведения (pos=%s,%s): %s",
                pos_x,
                pos_y,
                e,
            )
            return None

    def get_contour_info(self, contour_idx: int) -> Optional[dict]:
        """
        Возвращает информацию о контуре.

        Args:
            contour_idx: Индекс контура

        Returns:
            dict с информацией: bbox, area, center и т.д.
        """
        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            return None

        contour = contours[contour_idx]
        x, y, w, h = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)

        # Центр масс
        M = cv2.moments(contour)
        if M["m00"] != 0:
            cx = int(M["m10"] / M["m00"])
            cy = int(M["m01"] / M["m00"])
        else:
            cx, cy = x + w // 2, y + h // 2

        return {
            "index": contour_idx,
            "bbox": (x, y, w, h),
            "area": area,
            "center": (cx, cy),
            "contour": contour,
        }
