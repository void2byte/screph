# canvas_mvc/views/edge_renderer_view.py
from PySide6.QtGui import QPainter, QColor, QPen, QPolygonF, QBrush, QPainterPath
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF, QSizeF
import math

# from ....core.data_models.screen_element import ScreenElement

import logging

logger = logging.getLogger(__name__)  # или 'canvas_mvc.view.edge_renderer'
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.ui.canvas.views.edge_routing import (
    apply_parallel_offset,
    apply_anchor_offset,
    anchor_key,
    ensure_min_edge_length,
    start_anchor,
    end_anchor,
    polyline_segments,
    segment_distance_sq,
    point_at_fraction,
    arc_points,
)


class EdgeRendererView:
    def __init__(self):
        self.style = SelectionStyleSettings()
        self.base_edge_width = self.style.edge_width
        self.base_phantom_edge_width = self.style.highlight_width
        self.edge_color = QColor(self.style.edge_color)
        self.edge_pen = QPen(self.edge_color, self.base_edge_width)
        self.arrow_size = 10
        self.marker_radius = 5  # Визуальный радиус маркера для отрисовки
        self.marker_hit_radius_sq = (self.marker_radius + 2) ** 2
        self.source_marker_brush = QBrush(QColor("blue"))
        self.target_marker_brush = QBrush(QColor("green"))

        # Идентификатор ребра, середина которого подсвечена при наведении
        self.hovered_mid_edge_id: str | None = None
        self.hovered_edge_id: str | None = None

        self._last_drawn_markers = []
        self._last_drawn_edges = []

    def set_style(self, style: SelectionStyleSettings):
        self.style = style
        self.base_edge_width = style.edge_width
        self.base_phantom_edge_width = style.highlight_width
        self.edge_color = QColor(style.edge_color)

    def set_hovered_mid_edge(self, edge_id: str | None):
        """Устанавливает ребро, чья середина подсвечивается (увеличенный кружок)."""
        self.hovered_mid_edge_id = edge_id

    def set_hovered_edge(self, edge_id: str | None):
        self.hovered_edge_id = edge_id

    def _distance_sq_point_to_segment(
        self, point: QPointF, a: QPointF, b: QPointF
    ) -> float:
        ax = a.x()
        ay = a.y()
        bx = b.x()
        by = b.y()
        px = point.x()
        py = point.y()
        dx = bx - ax
        dy = by - ay
        if dx == 0.0 and dy == 0.0:
            vx = px - ax
            vy = py - ay
            return vx * vx + vy * vy
        t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        cx = ax + t * dx
        cy = ay + t * dy
        vx = px - cx
        vy = py - cy
        return vx * vx + vy * vy

    def _smooth_path(self, points: list[QPointF], smoothness: float) -> QPainterPath | None:
        if smoothness <= 0.0 or len(points) < 2:
            return None
        s = max(0.0, min(1.0, smoothness))
        path = QPainterPath(points[0])
        if len(points) == 2:
            path.lineTo(points[1])
            return path
        for i in range(1, len(points) - 1):
            p0 = points[i - 1]
            p1 = points[i]
            p2 = points[i + 1]
            v1x = p0.x() - p1.x()
            v1y = p0.y() - p1.y()
            v2x = p2.x() - p1.x()
            v2y = p2.y() - p1.y()
            len1 = math.hypot(v1x, v1y)
            len2 = math.hypot(v2x, v2y)
            if len1 == 0.0 or len2 == 0.0:
                path.lineTo(p1)
                continue
            r = min(len1, len2) * 0.5 * s
            sx = p1.x() + (v1x / len1) * r
            sy = p1.y() + (v1y / len1) * r
            ex = p1.x() + (v2x / len2) * r
            ey = p1.y() + (v2y / len2) * r
            path.lineTo(QPointF(sx, sy))
            path.quadTo(p1, QPointF(ex, ey))
        path.lineTo(points[-1])
        return path

    def _make_pen(
        self,
        color: QColor,
        base_width: float,
        style_line: Qt.PenStyle,
        dashed: bool = False,
        scale_factor: float = 1.0,
    ) -> QPen:
        # Фиксированная толщина в пикселах экрана: косметическое перо либо масштабируемая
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
            dash_len = self.style.dash_len_ratio * width
            gap_len = self.style.dash_gap_ratio * width
            pen.setDashPattern([dash_len, gap_len])
        return pen

    def _create_arrowhead(
        self, p1: QPointF, p2: QPointF, scale_factor: float = 1.0
    ) -> QPolygonF:
        """Создает полигон стрелки на конце линии от p1 к p2. Учитывает масштаб и координаты Qt."""
        # Угол направления линии (Qt: ось Y направлена вниз, используем стандартный atan2(dy, dx))
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        angle = math.atan2(dy, dx)
        s = self.arrow_size * (
            1.0 if self.style.fixed_thickness else float(scale_factor)
        )
        arrow_p1 = QPointF(
            p2.x() - math.cos(angle + math.pi / 6) * s,
            p2.y() - math.sin(angle + math.pi / 6) * s,
        )
        arrow_p2 = QPointF(
            p2.x() - math.cos(angle - math.pi / 6) * s,
            p2.y() - math.sin(angle - math.pi / 6) * s,
        )
        arrow_head = QPolygonF([p2, arrow_p1, arrow_p2])
        return arrow_head


    def _pen_for_edge_type(self, edge_type_val, scale_factor: float) -> QPen:
        """Перо по типу ребра: разный цвет/стиль для читабельности всех типов."""
        et = (
            str(edge_type_val.value)
            if hasattr(edge_type_val, "value")
            else str(edge_type_val)
        )
        if et == EdgeType.HIERARCHY.value:
            return self._make_pen(
                QColor("#8A8A8A"),
                self.base_edge_width,
                Qt.PenStyle.DashLine,
                dashed=True,
                scale_factor=scale_factor,
            )
        elif et == EdgeType.FLOW.value:
            return self._make_pen(
                QColor("#1E90FF"),
                self.base_edge_width * 1.2,
                Qt.PenStyle.SolidLine,
                scale_factor=scale_factor,
            )
        elif et == EdgeType.ASSOCIATION.value:
            return self._make_pen(
                QColor("#2ECC71"),
                self.base_edge_width,
                Qt.PenStyle.DotLine,
                dashed=True,
                scale_factor=scale_factor,
            )
        elif et == EdgeType.GENERIC_RELATIONSHIP.value:
            return self._make_pen(
                QColor("#FFD700"),
                self.base_edge_width,
                Qt.PenStyle.SolidLine,
                scale_factor=scale_factor,
            )
        else:
            return self._make_pen(
                self.edge_color,
                self.base_edge_width,
                Qt.PenStyle.SolidLine,
                scale_factor=scale_factor,
            )

    def draw_edges(
        self,
        painter: QPainter,
        edges_to_draw: list,
        elements_map: dict,
        edge_paths: dict[str, list[QPointF]] | None = None,
        scale_factor: float = 1.0,
    ):
        """
        Отрисовывает все ребра.
        Толщина линии ребра масштабируется по scale_factor.
        """
        self._last_drawn_markers.clear()
        self._last_drawn_edges.clear()
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Сначала рисуем иерархические ребра, затем логические (визуальное разнесение)
        hierarchy_edges = []
        logic_edges = []
        for edge in edges_to_draw:
            et = getattr(edge, "edge_type", None)
            if isinstance(et, EdgeType):
                et_val = et.value
            elif et is None:
                et_val = ""
            else:
                et_val = str(et)
            if et_val == EdgeType.HIERARCHY.value:
                hierarchy_edges.append(edge)
            else:
                logic_edges.append(edge)

        ordered_edges = hierarchy_edges + logic_edges

        if edge_paths is not None:
            smoothness = float(getattr(self.style, "edge_smoothness", 0.0))
            base_min_len = float(getattr(self.style, "edge_min_length", 14.0))
            min_len = (
                base_min_len
                if self.style.fixed_thickness
                else base_min_len * float(scale_factor)
            )
            for edge in ordered_edges:
                source_id = edge.source_element_id
                target_id = edge.target_element_id
                edge_id = getattr(edge, "id", None)
                points = edge_paths.get(edge_id, None) if edge_id else None
                if not points:
                    source_elem = elements_map.get(source_id)
                    target_elem = elements_map.get(target_id)
                    if not source_elem or not target_elem:
                        continue
                    source_rect = QRectF(
                        float(source_elem.x1),
                        float(source_elem.y1),
                        float(source_elem.width),
                        float(source_elem.height),
                    )
                    target_rect = QRectF(
                        float(target_elem.x1),
                        float(target_elem.y1),
                        float(target_elem.width),
                        float(target_elem.height),
                    )
                    p1 = start_anchor(source_rect)
                    p2 = end_anchor(target_rect)
                    p1, p2 = ensure_min_edge_length(p1, p2, min_len=min_len)
                    points = [p1, p2]

                is_hovered_edge = self.hovered_edge_id == edge_id
                if is_hovered_edge:
                    painter.setPen(
                        self._make_pen(
                            QColor(self.style.highlight_color),
                            self.base_edge_width * 1.6,
                            Qt.PenStyle.SolidLine,
                            scale_factor=scale_factor,
                        )
                    )
                else:
                    painter.setPen(
                        self._pen_for_edge_type(
                            getattr(edge, "edge_type", EdgeType.GENERIC_RELATIONSHIP),
                            scale_factor,
                        )
                    )

                smooth_path = self._smooth_path(points, smoothness)
                if smooth_path:
                    painter.drawPath(smooth_path)
                elif len(points) == 2:
                    painter.drawLine(points[0], points[1])
                else:
                    painter.drawPolyline(QPolygonF(points))

                segments = []
                for i in range(len(points) - 1):
                    segments.append((points[i], points[i + 1]))
                self._last_drawn_edges.append({"segments": segments, "edge_id": edge_id})

                arrow = self._create_arrowhead(points[-2], points[-1], scale_factor=scale_factor)
                et = getattr(edge, "edge_type", None)
                if isinstance(et, EdgeType):
                    et_val = et.value
                elif et is None:
                    et_val = ""
                else:
                    et_val = str(et)
                if et_val == EdgeType.HIERARCHY.value:
                    arrow_color = QColor("#B0B0B0")
                elif et_val == EdgeType.FLOW.value:
                    arrow_color = QColor("#1E90FF")
                elif et_val == EdgeType.ASSOCIATION.value:
                    arrow_color = QColor("#2ECC71")
                elif et_val == EdgeType.GENERIC_RELATIONSHIP.value:
                    arrow_color = QColor("#FFD700")
                else:
                    arrow_color = self.edge_color
                painter.setBrush(arrow_color)
                painter.drawPolygon(arrow)
                painter.setBrush(Qt.BrushStyle.NoBrush)

                painter.setBrush(self.source_marker_brush)
                painter.setPen(Qt.PenStyle.NoPen)
                if et_val == EdgeType.HIERARCHY.value:
                    size = self.marker_radius * 2.0
                    painter.drawRect(
                        points[0].x() - self.marker_radius,
                        points[0].y() - self.marker_radius,
                        size,
                        size,
                    )
                else:
                    painter.drawEllipse(points[0], self.marker_radius, self.marker_radius)
                self._last_drawn_markers.append(
                    {
                        "pos": points[0],
                        "type": "source",
                        "source_id": source_id,
                        "target_id": target_id,
                    }
                )

                if et_val != EdgeType.HIERARCHY.value:
                    painter.setBrush(self.target_marker_brush)
                    painter.drawEllipse(points[-1], self.marker_radius, self.marker_radius)
                    self._last_drawn_markers.append(
                        {
                            "pos": points[-1],
                            "type": "target",
                            "source_id": source_id,
                            "target_id": target_id,
                        }
                    )

                mid_pt = point_at_fraction(points, 0.5)
                is_hovered_mid = self.hovered_mid_edge_id == getattr(edge, "id", None)
                mid_radius = self.marker_radius * (1.6 if is_hovered_mid else 1.0)
                painter.setBrush(
                    QBrush(QColor("#FFA500") if is_hovered_mid else QColor("#808080"))
                )
                painter.drawEllipse(mid_pt, mid_radius, mid_radius)
                self._last_drawn_markers.append(
                    {"pos": mid_pt, "type": "mid", "edge_id": getattr(edge, "id", None)}
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(
                    self._pen_for_edge_type(
                        getattr(edge, "edge_type", EdgeType.GENERIC_RELATIONSHIP),
                        scale_factor,
                    )
                )

            return

        edge_groups: dict[tuple[str, str], list] = {}
        start_groups: dict[tuple[float, float], list] = {}
        end_groups: dict[tuple[float, float], list] = {}
        for edge in ordered_edges:
            key = tuple(sorted([edge.source_element_id, edge.target_element_id]))
            edge_groups.setdefault(key, []).append(edge)
        edge_offsets = {}
        start_offsets = {}
        end_offsets = {}
        for group in edge_groups.values():
            count = len(group)
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if edge_id:
                    edge_offsets[edge_id] = (idx, count)
        for edge in ordered_edges:
            source_id = edge.source_element_id
            target_id = edge.target_element_id
            source_elem = elements_map.get(source_id)
            target_elem = elements_map.get(target_id)
            if not source_elem or not target_elem:
                continue
            source_rect = QRectF(
                float(source_elem.x1),
                float(source_elem.y1),
                float(source_elem.width),
                float(source_elem.height),
            )
            target_rect = QRectF(
                float(target_elem.x1),
                float(target_elem.y1),
                float(target_elem.width),
                float(target_elem.height),
            )
            start_pt = start_anchor(source_rect)
            end_pt = end_anchor(target_rect)
            start_groups.setdefault(anchor_key(start_pt), []).append(edge)
            end_groups.setdefault(anchor_key(end_pt), []).append(edge)
        for group in start_groups.values():
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if edge_id:
                    start_offsets[edge_id] = (idx, len(group))
        for group in end_groups.values():
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if edge_id:
                    end_offsets[edge_id] = (idx, len(group))
        routing_style = getattr(self.style, "edge_routing", "straight")
        base_offset = getattr(self.style, "edge_parallel_offset", 8.0)
        base_min_len = getattr(self.style, "edge_min_length", 14.0)
        base_endpoint_offset = getattr(self.style, "edge_endpoint_offset", 6.0)
        smoothness = float(getattr(self.style, "edge_smoothness", 0.0))
        base_repulsion_distance = float(
            getattr(self.style, "edge_repulsion_distance", 18.0)
        )
        base_repulsion_strength = float(
            getattr(self.style, "edge_repulsion_strength", 10.0)
        )

        edge_data = []
        for edge in ordered_edges:
            source_id = edge.source_element_id
            target_id = edge.target_element_id

            source_elem = elements_map.get(source_id)
            target_elem = elements_map.get(target_id)

            if not source_elem or not target_elem:
                logger.warning(f"Не найден элемент для ребра {source_id}-{target_id}")
                continue

            source_rect = QRectF(
                float(source_elem.x1),
                float(source_elem.y1),
                float(source_elem.width),
                float(source_elem.height),
            )
            target_rect = QRectF(
                float(target_elem.x1),
                float(target_elem.y1),
                float(target_elem.width),
                float(target_elem.height),
            )

            p1 = start_anchor(source_rect)
            p2 = end_anchor(target_rect)

            edge_id = getattr(edge, "id", None)
            min_len = (
                base_min_len
                if self.style.fixed_thickness
                else base_min_len * float(scale_factor)
            )
            p1, p2 = ensure_min_edge_length(p1, p2, min_len=min_len)
            if edge_id in edge_offsets:
                idx, count = edge_offsets[edge_id]
                if count > 1:
                    step = (
                        base_offset
                        if self.style.fixed_thickness
                        else base_offset * float(scale_factor)
                    )
                    offset = (idx - (count - 1) / 2.0) * step
                    if offset != 0.0:
                        p1, p2 = apply_parallel_offset(p1, p2, offset)
            if edge_id in start_offsets:
                sidx, scount = start_offsets[edge_id]
                step = (
                    base_endpoint_offset
                    if self.style.fixed_thickness
                    else base_endpoint_offset * float(scale_factor)
                )
                p1 = apply_anchor_offset(p1, sidx, scount, step)
            if edge_id in end_offsets:
                tidx, tcount = end_offsets[edge_id]
                step = (
                    base_endpoint_offset
                    if self.style.fixed_thickness
                    else base_endpoint_offset * float(scale_factor)
                )
                p2 = apply_anchor_offset(p2, tidx, tcount, step)
            points = [p1, p2]
            edge_data.append(
                {
                    "edge": edge,
                    "edge_id": edge_id,
                    "source_id": source_id,
                    "target_id": target_id,
                    "p1": p1,
                    "p2": p2,
                    "points": points,
                }
            )

        repulsion_distance = (
            base_repulsion_distance
            if self.style.fixed_thickness
            else base_repulsion_distance * float(scale_factor)
        )
        repulsion_strength = (
            base_repulsion_strength
            if self.style.fixed_thickness
            else base_repulsion_strength * float(scale_factor)
        )
        repulsion_distance_sq = repulsion_distance * repulsion_distance
        repulsion_vectors = [QPointF(0.0, 0.0) for _ in edge_data]
        neighbor_counts = [0 for _ in edge_data]

        for i in range(len(edge_data)):
            a_points = edge_data[i]["points"]
            a_segments = polyline_segments(a_points)
            a_mid = point_at_fraction(a_points, 0.5)
            a_dir = QPointF(edge_data[i]["p2"].x() - edge_data[i]["p1"].x(), edge_data[i]["p2"].y() - edge_data[i]["p1"].y())
            a_len = math.hypot(a_dir.x(), a_dir.y())
            if a_len == 0.0:
                continue
            a_nx = -a_dir.y() / a_len
            a_ny = a_dir.x() / a_len
            for j in range(i + 1, len(edge_data)):
                b_points = edge_data[j]["points"]
                b_segments = polyline_segments(b_points)
                min_dist_sq = None
                for s1 in a_segments:
                    for s2 in b_segments:
                        d = segment_distance_sq(s1[0], s1[1], s2[0], s2[1])
                        if min_dist_sq is None or d < min_dist_sq:
                            min_dist_sq = d
                if min_dist_sq is None or min_dist_sq >= repulsion_distance_sq:
                    continue
                dist = math.sqrt(min_dist_sq)
                influence = (repulsion_distance - dist) / repulsion_distance
                strength = repulsion_strength * influence
                b_mid = point_at_fraction(b_points, 0.5)
                vx = a_mid.x() - b_mid.x()
                vy = a_mid.y() - b_mid.y()
                sign_a = 1.0 if (a_nx * vx + a_ny * vy) >= 0 else -1.0
                repulsion_vectors[i] = QPointF(
                    repulsion_vectors[i].x() + a_nx * strength * sign_a,
                    repulsion_vectors[i].y() + a_ny * strength * sign_a,
                )
                b_dir = QPointF(edge_data[j]["p2"].x() - edge_data[j]["p1"].x(), edge_data[j]["p2"].y() - edge_data[j]["p1"].y())
                b_len = math.hypot(b_dir.x(), b_dir.y())
                if b_len > 0.0:
                    b_nx = -b_dir.y() / b_len
                    b_ny = b_dir.x() / b_len
                    sign_b = 1.0 if (b_nx * -vx + b_ny * -vy) >= 0 else -1.0
                    repulsion_vectors[j] = QPointF(
                        repulsion_vectors[j].x() + b_nx * strength * sign_b,
                        repulsion_vectors[j].y() + b_ny * strength * sign_b,
                    )
                neighbor_counts[i] += 1
                neighbor_counts[j] += 1

        for idx, data in enumerate(edge_data):
            edge = data["edge"]
            edge_id = data["edge_id"]
            source_id = data["source_id"]
            target_id = data["target_id"]
            p1 = data["p1"]
            p2 = data["p2"]
            points = data["points"]
            rep_vec = repulsion_vectors[idx]
            if neighbor_counts[idx] > 0:
                dx = p2.x() - p1.x()
                dy = p2.y() - p1.y()
                length = math.hypot(dx, dy)
                if length > 0.0:
                    nx = -dy / length
                    ny = dx / length
                    amplitude = nx * rep_vec.x() + ny * rep_vec.y()
                    if amplitude == 0.0:
                        sign = 1.0
                        if edge_id:
                            sign = 1.0 if sum(ord(c) for c in str(edge_id)) % 2 == 0 else -1.0
                        amplitude = repulsion_strength * 0.5 * sign
                    points = arc_points(p1, p2, amplitude)
            if routing_style == "orthogonal" and neighbor_counts[idx] == 0:
                points = [p1, p2]
            is_hovered_edge = self.hovered_edge_id == edge_id
            if is_hovered_edge:
                painter.setPen(
                    self._make_pen(
                        QColor(self.style.highlight_color),
                        self.base_edge_width * 1.6,
                        Qt.PenStyle.SolidLine,
                        scale_factor=scale_factor,
                    )
                )
            else:
                painter.setPen(
                    self._pen_for_edge_type(
                        getattr(edge, "edge_type", EdgeType.GENERIC_RELATIONSHIP),
                        scale_factor,
                    )
                )
            smooth_path = self._smooth_path(points, smoothness)
            if smooth_path:
                painter.drawPath(smooth_path)
            elif len(points) == 2:
                painter.drawLine(points[0], points[1])
            else:
                painter.drawPolyline(QPolygonF(points))
            segments = []
            for i in range(len(points) - 1):
                segments.append((points[i], points[i + 1]))
            self._last_drawn_edges.append(
                {"segments": segments, "edge_id": edge_id}
            )

            arrow = self._create_arrowhead(
                points[-2], points[-1], scale_factor=scale_factor
            )
            # Цвет стрелки: иерархические — серые, логические — золотой
            et = getattr(edge, "edge_type", None)
            if isinstance(et, EdgeType):
                et_val = et.value
            elif et is None:
                et_val = ""
            else:
                et_val = str(et)
            if et_val == EdgeType.HIERARCHY.value:
                arrow_color = QColor("#B0B0B0")
            elif et_val == EdgeType.FLOW.value:
                arrow_color = QColor("#1E90FF")
            elif et_val == EdgeType.ASSOCIATION.value:
                arrow_color = QColor("#2ECC71")
            elif et_val == EdgeType.GENERIC_RELATIONSHIP.value:
                arrow_color = QColor("#FFD700")
            else:
                arrow_color = self.edge_color
            painter.setBrush(arrow_color)
            painter.drawPolygon(arrow)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            painter.setBrush(self.source_marker_brush)
            painter.setPen(Qt.PenStyle.NoPen)
            if et_val == EdgeType.HIERARCHY.value:
                size = self.marker_radius * 2.0
                painter.drawRect(
                    points[0].x() - self.marker_radius,
                    points[0].y() - self.marker_radius,
                    size,
                    size,
                )
            else:
                painter.drawEllipse(points[0], self.marker_radius, self.marker_radius)
            self._last_drawn_markers.append(
                {
                    "pos": points[0],
                    "type": "source",
                    "source_id": source_id,
                    "target_id": target_id,
                }
            )

            if et_val != EdgeType.HIERARCHY.value:
                painter.setBrush(self.target_marker_brush)
                painter.drawEllipse(points[-1], self.marker_radius, self.marker_radius)
                self._last_drawn_markers.append(
                    {
                        "pos": points[-1],
                        "type": "target",
                        "source_id": source_id,
                        "target_id": target_id,
                    }
                )

            mid_pt = point_at_fraction(points, 0.5)
            is_hovered_mid = self.hovered_mid_edge_id == getattr(edge, "id", None)
            mid_radius = self.marker_radius * (1.6 if is_hovered_mid else 1.0)
            painter.setBrush(
                QBrush(QColor("#FFA500") if is_hovered_mid else QColor("#808080"))
            )
            painter.drawEllipse(mid_pt, mid_radius, mid_radius)
            self._last_drawn_markers.append(
                {"pos": mid_pt, "type": "mid", "edge_id": getattr(edge, "id", None)}
            )

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(
                self._pen_for_edge_type(
                    getattr(edge, "edge_type", EdgeType.GENERIC_RELATIONSHIP),
                    scale_factor,
                )
            )

    def draw_phantom_edge(
        self,
        painter: QPainter,
        start_pos: QPointF,
        current_pos: QPointF,
        scale_factor: float = 1.0,
    ):
        """Отрисовывает "фантомное" ребро при перетаскивании. Пунктир и толщина масштабируются."""
        if not start_pos or not current_pos:
            return
        pen = self._make_pen(
            QColor(Qt.GlobalColor.red),
            self.base_phantom_edge_width,
            Qt.PenStyle.DashLine,
            dashed=True,
            scale_factor=scale_factor,
        )
        painter.setPen(pen)
        painter.drawLine(start_pos, current_pos)
        arrow = self._create_arrowhead(
            start_pos, current_pos, scale_factor=scale_factor
        )
        painter.setBrush(QColor(Qt.GlobalColor.red))
        painter.drawPolygon(arrow)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def get_marker_at_pos(self, point: QPointF) -> dict | None:
        """
        Проверяет, находится ли точка над каким-либо из последний отрисованных маркеров.
        Этот метод может вызываться контроллером.
        """
        for marker in self._last_drawn_markers:
            # Проверка расстояния до центра маркера (в квадратах для эффективности)
            if QLineF(point, marker["pos"]).length() ** 2 <= self.marker_hit_radius_sq:
                return marker
        return None

    def get_edge_at_pos(self, point: QPointF, hit_width: float) -> dict | None:
        hit_sq = float(hit_width) * float(hit_width)
        for edge in self._last_drawn_edges:
            segments = edge.get("segments") or []
            for seg in segments:
                if (
                    self._distance_sq_point_to_segment(point, seg[0], seg[1])
                    <= hit_sq
                ):
                    return edge
        return None
