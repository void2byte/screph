"""
Улучшенная пипетка HSV.

Содержит классы для выбора цветовых диапазонов HSV
с поддержкой множественного выбора и live-превью.
"""

from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from enum import Enum
import numpy as np

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from ..utils import get_logger

logger = get_logger(__name__)


class PipetteMode(Enum):
    """Режимы работы пипетки."""

    SINGLE = "single"  # Одиночный выбор (сброс предыдущего)
    ADDITIVE = "additive"  # Добавление к диапазону (Shift+Click)
    SUBTRACTIVE = "subtractive"  # Вычитание из диапазона (Ctrl+Click)


@dataclass
class HSVPoint:
    """Точка в пространстве HSV."""

    h: int
    s: int
    v: int
    x: int = 0  # Координата на изображении
    y: int = 0

    def as_tuple(self) -> Tuple[int, int, int]:
        return (self.h, self.s, self.v)


@dataclass
class HSVRange:
    """Диапазон HSV с поддержкой разрывов по H."""

    h_min: int = 0
    h_max: int = 180
    s_min: int = 0
    s_max: int = 255
    v_min: int = 0
    v_max: int = 255

    # Допуски для расширения диапазона
    dh: int = 10
    ds: int = 50
    dv: int = 50

    def expand_with_point(self, point: HSVPoint) -> "HSVRange":
        """Расширить диапазон с учётом новой точки."""
        new_range = HSVRange(
            h_min=min(self.h_min, max(0, point.h - self.dh)),
            h_max=max(self.h_max, min(180, point.h + self.dh)),
            s_min=min(self.s_min, max(0, point.s - self.ds)),
            s_max=max(self.s_max, min(255, point.s + self.ds)),
            v_min=min(self.v_min, max(0, point.v - self.dv)),
            v_max=max(self.v_max, min(255, point.v + self.dv)),
            dh=self.dh,
            ds=self.ds,
            dv=self.dv,
        )
        return new_range

    def contains(self, point: HSVPoint) -> bool:
        """Проверить, входит ли точка в диапазон."""
        return (
            self.h_min <= point.h <= self.h_max
            and self.s_min <= point.s <= self.s_max
            and self.v_min <= point.v <= self.v_max
        )

    @classmethod
    def from_point(
        cls, point: HSVPoint, dh: int = 10, ds: int = 50, dv: int = 50
    ) -> "HSVRange":
        """Создать диапазон из одной точки."""
        return cls(
            h_min=max(0, point.h - dh),
            h_max=min(180, point.h + dh),
            s_min=max(0, point.s - ds),
            s_max=min(255, point.s + ds),
            v_min=max(0, point.v - dv),
            v_max=min(255, point.v + dv),
            dh=dh,
            ds=ds,
            dv=dv,
        )


class EnhancedPipette(QObject):
    """
    Улучшенная пипетка с множественным выбором.

    Signals:
        range_changed: Диапазон изменился (HSVRange)
        point_added: Добавлена точка (HSVPoint)
        preview_updated: Обновлён превью маски (QImage)
        activated: Пипетка активирована
        deactivated: Пипетка деактивирована
    """

    range_changed = Signal(object)  # HSVRange
    point_added = Signal(object)  # HSVPoint
    preview_updated = Signal(object)  # QImage
    activated = Signal()
    deactivated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self._mode = PipetteMode.SINGLE
        self._points: List[HSVPoint] = []
        self._current_range: Optional[HSVRange] = None
        self._source_image: Optional[np.ndarray] = None  # BGR

        # Допуски по умолчанию
        self._dh = 10
        self._ds = 50
        self._dv = 50

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def current_range(self) -> Optional[HSVRange]:
        return self._current_range

    @property
    def points(self) -> List[HSVPoint]:
        return self._points.copy()

    def activate(self) -> None:
        """Активировать пипетку."""
        self._active = True
        logger.debug("Pipette activated")
        self.activated.emit()

    def deactivate(self) -> None:
        """Деактивировать пипетку."""
        self._active = False
        logger.debug("Pipette deactivated")
        self.deactivated.emit()

    def set_tolerances(self, dh: int, ds: int, dv: int) -> None:
        """Установить допуски."""
        self._dh = dh
        self._ds = ds
        self._dv = dv

    def set_source_image(self, image_bgr: np.ndarray) -> None:
        """Установить исходное изображение для превью."""
        self._source_image = image_bgr.copy()

    def reset(self) -> None:
        """Сбросить выбор."""
        self._points.clear()
        self._current_range = None
        logger.debug("Pipette reset")

    def pick_color(
        self,
        x: int,
        y: int,
        image_bgr: np.ndarray,
        shift_pressed: bool = False,
        ctrl_pressed: bool = False,
    ) -> Optional[HSVRange]:
        """
        Выбрать цвет в точке.

        Args:
            x, y: Координаты на изображении
            image_bgr: BGR изображение
            shift_pressed: Shift удерживается (additive)
            ctrl_pressed: Ctrl удерживается (subtractive)

        Returns:
            Обновлённый диапазон HSV
        """
        import cv2

        if not self._active:
            return None

        # Проверить границы
        h, w = image_bgr.shape[:2]
        if not (0 <= x < w and 0 <= y < h):
            logger.warning(f"Point ({x}, {y}) out of bounds ({w}x{h})")
            return None

        # Получить цвет пикселя
        bgr = image_bgr[y, x]
        pixel_bgr = np.uint8([[bgr]])
        pixel_hsv = cv2.cvtColor(pixel_bgr, cv2.COLOR_BGR2HSV)[0, 0]

        point = HSVPoint(
            h=int(pixel_hsv[0]), s=int(pixel_hsv[1]), v=int(pixel_hsv[2]), x=x, y=y
        )

        # Определить режим
        if ctrl_pressed:
            self._mode = PipetteMode.SUBTRACTIVE
        elif shift_pressed:
            self._mode = PipetteMode.ADDITIVE
        else:
            self._mode = PipetteMode.SINGLE

        # Обновить диапазон
        if self._mode == PipetteMode.SINGLE:
            self._points = [point]
            self._current_range = HSVRange.from_point(
                point, self._dh, self._ds, self._dv
            )
        elif self._mode == PipetteMode.ADDITIVE:
            self._points.append(point)
            if self._current_range is None:
                self._current_range = HSVRange.from_point(
                    point, self._dh, self._ds, self._dv
                )
            else:
                self._current_range = self._current_range.expand_with_point(point)
        # SUBTRACTIVE пока не реализован полностью

        logger.debug(
            f"Picked color at ({x}, {y}): H={point.h}, S={point.s}, V={point.v}"
        )

        self.point_added.emit(point)
        self.range_changed.emit(self._current_range)

        # Обновить превью
        if self._source_image is not None:
            preview = self.create_mask_preview(self._source_image)
            self.preview_updated.emit(preview)

        return self._current_range

    def create_mask_preview(self, image_bgr: np.ndarray) -> Optional[QImage]:
        """
        Создать превью маски на основе текущего диапазона.

        Args:
            image_bgr: BGR изображение

        Returns:
            QImage с маской
        """
        import cv2

        if self._current_range is None:
            return None

        # Конвертировать в HSV
        hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)

        # Создать маску
        lower = np.array(
            [
                self._current_range.h_min,
                self._current_range.s_min,
                self._current_range.v_min,
            ]
        )
        upper = np.array(
            [
                self._current_range.h_max,
                self._current_range.s_max,
                self._current_range.v_max,
            ]
        )

        mask = cv2.inRange(hsv, lower, upper)

        # Создать визуализацию
        result = image_bgr.copy()
        result[mask == 0] = result[mask == 0] // 3  # Затемнить невыделенное

        # Добавить маркеры выбранных точек
        for point in self._points:
            cv2.circle(result, (point.x, point.y), 5, (0, 255, 0), 2)

        # Конвертировать в QImage
        h, w = result.shape[:2]
        rgb = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
        return QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()

    def apply_to_widgets(self, panel) -> None:
        """
        Применить текущий диапазон к виджетам панели.

        Args:
            panel: CVPanel
        """
        if self._current_range is None:
            return

        editor = getattr(panel, "method_params_editor", None)
        if editor:
            try:
                editor.set_mode("Color")
                editor.update_params(
                    {
                        "h_min": self._current_range.h_min,
                        "h_max": self._current_range.h_max,
                        "s_min": self._current_range.s_min,
                        "s_max": self._current_range.s_max,
                        "v_min": self._current_range.v_min,
                        "v_max": self._current_range.v_max,
                    }
                )
            except Exception:
                pass

        logger.debug(
            f"Applied range to panel: H={self._current_range.h_min}-{self._current_range.h_max}"
        )
