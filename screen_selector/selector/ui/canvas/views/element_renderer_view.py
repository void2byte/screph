# canvas_mvc/views/element_renderer_view.py
from PySide6.QtGui import QPainter, QColor, QPen, QBrush, QFont, QPolygonF, QPainterPath
from PySide6.QtCore import Qt, QRectF, QPointF

# from ....core.data_models.screen_element import ScreenElement # Если понадобится типизация

import logging

logger = logging.getLogger(__name__)  # или 'canvas_mvc.view.element_renderer'
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)


class ElementRendererView:
    def __init__(self):
        # Инициализация стилем по умолчанию
        self.style = SelectionStyleSettings()
        # Базовые стили (толщины задаем как базовые значения до масштабирования)
        self.base_default_width = self.style.default_width
        self.base_selected_width = self.style.selected_width
        self.base_highlight_width = self.style.highlight_width
        self.base_phantom_width = self.style.highlight_width
        self.handle_base_width = 1.0
        self.default_color = QColor(self.style.default_color)
        self.selected_color = QColor(self.style.selected_color)
        self.highlight_color = QColor(self.style.highlight_color)
        self.phantom_color = QColor(255, 255, 0, 150)
        self.edge_color = (
            QColor(self.style.edge_color)
            if hasattr(self.style, "edge_color")
            else QColor("#FFD700")
        )
        self.dash_len_ratio = self.style.dash_len_ratio
        self.dash_gap_ratio = self.style.dash_gap_ratio
        self.default_brush = QBrush(QColor(100, 100, 100, 120))  # Полупрозрачный серый
        self.font = QFont("Arial", 8)

    def set_style(self, style: SelectionStyleSettings):
        """Применяет стиль выделения к рендереру."""
        self.style = style
        self.base_default_width = style.default_width
        self.base_selected_width = style.selected_width
        self.base_highlight_width = style.highlight_width
        self.base_phantom_width = style.highlight_width
        self.default_color = QColor(style.default_color)
        self.selected_color = QColor(style.selected_color)
        self.highlight_color = QColor(style.highlight_color)
        self.edge_color = QColor(style.edge_color)
        self.dash_len_ratio = style.dash_len_ratio
        self.dash_gap_ratio = style.dash_gap_ratio

    def _make_pen(
        self,
        color: QColor,
        base_width: float,
        style_line: Qt.PenStyle,
        dashed: bool = False,
        scale_factor: float = 1.0,
    ) -> QPen:
        # Фиксированная толщина в пикселах экрана или зависящая от масштаба
        width = max(
            0.5,
            (
                base_width
                if self.style.fixed_thickness
                else base_width * float(scale_factor)
            ),
        )
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setStyle(style_line)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCosmetic(self.style.fixed_thickness)
        if dashed:
            # Паттерн фиксированный или пропорциональный текущей толщине
            dash_len = self.dash_len_ratio * width
            gap_len = self.dash_gap_ratio * width
            pen.setDashPattern([dash_len, gap_len])
        return pen

    def draw_elements(
        self,
        painter: QPainter,
        elements_map: dict,
        selected_element_id: str = None,
        highlighted_element_ids: set = None,
        scale_factor: float = 1.0,
    ):
        """
        Отрисовывает все элементы из elements_map.

        Толщина рамок и параметр пунктиров масштабируются вручную по scale_factor,
        а геометрия масштабируется трансформацией painter.
        """
        if highlighted_element_ids is None:
            highlighted_element_ids = set()

        painter.setFont(self.font)

        # Формируем пера с учетом scale_factor
        default_pen = self._make_pen(
            self.default_color,
            self.base_default_width,
            Qt.PenStyle.SolidLine,
            scale_factor=scale_factor,
        )
        selected_pen = self._make_pen(
            self.selected_color,
            self.base_selected_width,
            Qt.PenStyle.SolidLine,
            scale_factor=scale_factor,
        )
        highlight_pen = self._make_pen(
            self.highlight_color,
            self.base_highlight_width,
            Qt.PenStyle.DashLine,
            dashed=True,
            scale_factor=scale_factor,
        )

        for element_id, element in elements_map.items():
            rect = QRectF(
                float(element.x1),
                float(element.y1),
                float(element.width),
                float(element.height),
            )

            current_pen = default_pen
            if element_id == selected_element_id:
                current_pen = selected_pen
            elif element_id in highlighted_element_ids:
                current_pen = highlight_pen

            painter.setPen(current_pen)
            painter.setBrush(self.default_brush)

            gtype = getattr(element, "geometry_type", "rect")
            if gtype == "ellipse":
                painter.drawEllipse(rect)
            elif gtype == "polygon":
                pts = [
                    QPointF(float(x), float(y))
                    for (x, y) in getattr(element, "geometry_data", [])
                ]
                if pts:
                    painter.drawPolygon(QPolygonF(pts))
            elif gtype == "path":
                pts = getattr(element, "geometry_data", [])
                if pts:
                    path = QPainterPath(QPointF(float(pts[0][0]), float(pts[0][1])))
                    for x, y in pts[1:]:
                        path.lineTo(QPointF(float(x), float(y)))
                    painter.drawPath(path)
            else:
                painter.drawRect(rect)

            # Отрисовка ID элемента
            painter.setPen(QColor("#FFFFFF"))  # Белый цвет для текста
            text_rect = rect.adjusted(2, 2, -2, -2)

            display_text = (
                getattr(element, "display_id", None)
                or getattr(element, "name", None)
                or getattr(element, "label", None)
            )
            if not display_text and hasattr(element, "id") and element.id:
                display_text = str(element.id)[:8]
            if not display_text:
                display_text = "?"

            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                display_text,
            )

    def draw_phantom_element(
        self, painter: QPainter, phantom, scale_factor: float = 1.0
    ):
        """
        Отрисовывает "фантом" (временную) геометрию при создании элемента.
        phantom может быть QRectF (старый режим) или dict с ключами:
        {"type": "rect"|"ellipse"|"polygon", "rect": QRectF, "points": [QPointF,...], "preview": QPointF}
        """
        if not phantom:
            return
        pen = self._make_pen(
            self.phantom_color,
            self.base_phantom_width,
            Qt.PenStyle.DashLine,
            dashed=True,
            scale_factor=scale_factor,
        )
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if isinstance(phantom, QRectF):
            painter.drawRect(phantom)
            return
        ptype = phantom.get("type") if isinstance(phantom, dict) else None
        if ptype == "ellipse":
            rect = phantom.get("rect")
            if rect:
                painter.drawEllipse(rect)
        elif ptype == "rect":
            rect = phantom.get("rect")
            if rect:
                painter.drawRect(rect)
        elif ptype == "polygon":
            pts = phantom.get("points") or []
            preview = phantom.get("preview")
            qp = [
                (
                    QPointF(p.x(), p.y())
                    if hasattr(p, "x")
                    else QPointF(float(p[0]), float(p[1]))
                )
                for p in pts
            ]
            if preview:
                qp.append(preview)
            if qp:
                painter.drawPolyline(QPolygonF(qp))
        elif ptype == "path":
            pts = phantom.get("points") or []
            qp = [
                (
                    QPointF(p.x(), p.y())
                    if hasattr(p, "x")
                    else QPointF(float(p[0]), float(p[1]))
                )
                for p in pts
            ]
            if qp:
                painter.drawPolyline(QPolygonF(qp))
            # Индикатор замыкания: кружок в стартовой точке при подсказке
            if isinstance(phantom, dict) and phantom.get("closure_hint"):
                hp = phantom.get("hint_point")
                if hp is not None:
                    hint_pt = (
                        hp if hasattr(hp, "x") else QPointF(float(hp[0]), float(hp[1]))
                    )
                    hint_pen = self._make_pen(
                        self.highlight_color,
                        self.base_phantom_width,
                        Qt.PenStyle.SolidLine,
                        scale_factor=scale_factor,
                    )
                    painter.setPen(hint_pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    r = 6.0 if self.style.fixed_thickness else 6.0 * float(scale_factor)
                    painter.drawEllipse(
                        QRectF(hint_pt.x() - r, hint_pt.y() - r, 2 * r, 2 * r)
                    )

    def draw_resize_handles(
        self, painter: QPainter, handles_rects: dict, scale_factor: float = 1.0
    ):
        """
        Отрисовывает маркеры изменения размера для элемента.
        Толщина контуров маркеров масштабируется вручную по scale_factor.
        """
        if not handles_rects:
            return

        handle_pen = self._make_pen(
            QColor("#000000"),
            self.handle_base_width,
            Qt.PenStyle.SolidLine,
            scale_factor=scale_factor,
        )
        painter.setPen(handle_pen)

        for handle_type, rect in handles_rects.items():
            # Цвет ручек: вершины полигона/пути — жёлтым, активная вершина — оранжевым, рамочные — белым
            if isinstance(handle_type, tuple) and handle_type:
                if handle_type[0] == "vertex_active":
                    painter.setBrush(QBrush(QColor("#FFA500")))
                elif handle_type[0] == "vertex":
                    painter.setBrush(QBrush(QColor("#FFD700")))
                else:
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
            else:
                painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.drawRect(rect)
