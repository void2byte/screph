"""
ZoomManager: вынос логики масштабирования (включая зум к курсору) из MainWindow.
Работает с CanvasWidgetView и QScrollArea, оставляя MainWindow тонким.
"""

from typing import Optional
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QScrollArea


class ZoomManager:
    """Сервис для управления масштабом CanvasWidgetView.

    Методы принимают ссылки на canvas_view и scroll_area, не хранят состояние.
    Возвращают итоговый масштаб для отображения статуса.
    """

    def zoom_in(self, canvas_view, step: float = 1.2, max_scale: float = 6.0) -> float:
        old_scale = getattr(canvas_view, "scale_factor", 1.0)
        new_scale = min(old_scale * step, max_scale)
        canvas_view.set_scale_factor(new_scale)
        return new_scale

    def zoom_out(self, canvas_view, step: float = 1.2, min_scale: float = 0.2) -> float:
        old_scale = getattr(canvas_view, "scale_factor", 1.0)
        new_scale = max(old_scale / step, min_scale)
        canvas_view.set_scale_factor(new_scale)
        return new_scale

    def reset_zoom(self, canvas_view) -> float:
        canvas_view.set_scale_factor(1.0)
        # Панорамирование внутри CanvasWidgetView отключено; сбросим смещение для совместимости
        if hasattr(canvas_view, "set_pan_offset"):
            canvas_view.set_pan_offset(QPointF(0.0, 0.0))
        return 1.0

    def apply_zoom_with_anchor(
        self,
        canvas_view,
        scroll_area: Optional[QScrollArea],
        new_scale: float,
        anchor_widget_pos: QPointF,
    ) -> float:
        """Применяет масштаб с сохранением точки под курсором на месте.

        Требует корректно настроенный QScrollArea, в котором canvas_view является контентом.
        """
        if scroll_area is None:
            # Fallback: просто применяем масштаб
            canvas_view.set_scale_factor(new_scale)
            return new_scale

        old_scale = getattr(canvas_view, "scale_factor", 1.0)
        if abs(new_scale - old_scale) < 1e-6:
            return old_scale

        hbar = scroll_area.horizontalScrollBar()
        vbar = scroll_area.verticalScrollBar()
        old_h = hbar.value()
        old_v = vbar.value()

        ratio = new_scale / old_scale
        ax = float(anchor_widget_pos.x())
        ay = float(anchor_widget_pos.y())

        target_h = int(round(old_h + ax * (ratio - 1.0)))
        target_v = int(round(old_v + ay * (ratio - 1.0)))

        # Применяем масштаб до установки скроллов, чтобы диапазоны обновились
        canvas_view.set_scale_factor(new_scale)

        # Ограничиваем значения по новым диапазонам
        target_h = max(hbar.minimum(), min(hbar.maximum(), target_h))
        target_v = max(vbar.minimum(), min(vbar.maximum(), target_v))
        hbar.setValue(target_h)
        vbar.setValue(target_v)

        return new_scale

    def zoom_in_at(
        self,
        canvas_view,
        scroll_area: Optional[QScrollArea],
        anchor_widget_pos: QPointF,
        step: float = 1.2,
        max_scale: float = 6.0,
    ) -> float:
        old_scale = getattr(canvas_view, "scale_factor", 1.0)
        new_scale = min(old_scale * step, max_scale)
        return self.apply_zoom_with_anchor(
            canvas_view, scroll_area, new_scale, anchor_widget_pos
        )

    def zoom_out_at(
        self,
        canvas_view,
        scroll_area: Optional[QScrollArea],
        anchor_widget_pos: QPointF,
        step: float = 1.2,
        min_scale: float = 0.2,
    ) -> float:
        old_scale = getattr(canvas_view, "scale_factor", 1.0)
        new_scale = max(old_scale / step, min_scale)
        return self.apply_zoom_with_anchor(
            canvas_view, scroll_area, new_scale, anchor_widget_pos
        )
