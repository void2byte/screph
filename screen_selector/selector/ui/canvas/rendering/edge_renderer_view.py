# canvas_mvc/views/edge_renderer_view.py
from PySide6.QtGui import QPainter, QColor, QPen, QPolygonF, QBrush, QPainterPath
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtWidgets import QApplication
import math

# from ....core.data_models.screen_element import ScreenElement

from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.domain.dataset_relations import DATASET_MODEL_RELATION_KEY
from screen_selector.selector.ui.relation_type_presenter import relation_type_label
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.canvas.rendering import raster_layer
from screen_selector.selector.ui.canvas.rendering.edge_layout import EdgeLayoutEngine
from screen_selector.selector.ui.canvas.rendering.edge_routing import (
    ensure_min_edge_length,
    start_anchor,
    end_anchor,
    point_at_fraction,
)


class EdgeRendererView:
    def __init__(self):
        self.style = SelectionStyleSettings()
        self._layout_engine = EdgeLayoutEngine()
        self.base_edge_width = self.style.edge_width
        self.base_phantom_edge_width = self.style.highlight_width
        self.edge_color = QColor(self.style.edge_color)
        self.edge_pen = QPen(self.edge_color, self.base_edge_width)
        self.arrow_size = 10
        self.marker_radius = 5  # Visual radius of the marker for drawing
        self.source_marker_brush = QBrush(QColor("blue"))
        self.target_marker_brush = QBrush(QColor("green"))

        # Identifier of the edge whose midpoint is highlighted on hover
        self.hovered_mid_edge_id: str | None = None
        self.hovered_edge_id: str | None = None

        self._last_drawn_markers = []
        self._last_drawn_edges = []
        self._layer_cache = None
        self._layer_cache_key = None
        # Pane area the cached layers cover: the visible part with a margin.
        self._layer_rect = None
        self._layer_scale = None
        # Zoom-independent parts of a relation, reused by every zoom step:
        # routes are laid out in image space and strokes are cosmetic.
        self._smooth_paths = {}
        self._pens = {}
        self._pens_key = None
        self._static_layer = None
        self._static_layer_key = None
        self._static_hits = None

    def set_style(self, style: SelectionStyleSettings):
        self.style = style
        self.base_edge_width = style.edge_width
        self.base_phantom_edge_width = style.highlight_width
        self.edge_color = QColor(style.edge_color)
        self._layer_cache_key = None

    def set_hovered_mid_edge(self, edge_id: str | None):
        """Sets the edge whose midpoint is highlighted (an enlarged circle)."""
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

    def _smooth_path(
        self, points: list[QPointF], smoothness: float
    ) -> QPainterPath | None:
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
    ) -> QPen:
        # Relation strokes are screen-sized independently of frame styling.
        width = max(0.5, base_width)
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setStyle(style_line)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCosmetic(True)
        if dashed:
            dash_len = self.style.dash_len_ratio * width
            gap_len = self.style.dash_gap_ratio * width
            pen.setDashPattern([dash_len, gap_len])
        return pen

    def _create_arrowhead(
        self, p1: QPointF, p2: QPointF, scale_factor: float = 1.0
    ) -> QPolygonF:
        """Creates an arrowhead polygon at the end of the line from p1 to p2. Accounts for scale and Qt coordinates."""
        # Angle of the line direction (Qt: the Y axis points down, use the standard atan2(dy, dx))
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        angle = math.atan2(dy, dx)
        s = self.arrow_size / scale_factor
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

    def _pen_for_edge_type(self, edge_type_val) -> QPen:
        """Pen by edge type: a different color/style so that all types are readable."""
        et = (
            str(edge_type_val.value)
            if hasattr(edge_type_val, "value")
            else str(edge_type_val)
        )
        if et == EdgeType.DATASET_MODEL.value:
            return self._make_pen(
                QApplication.palette().link().color(),
                self.base_edge_width * 1.5,
                Qt.PenStyle.DashDotLine,
            )
        if et == EdgeType.HIERARCHY.value:
            return self._make_pen(
                QColor("#8A8A8A"),
                self.base_edge_width,
                Qt.PenStyle.DashLine,
                dashed=True,
            )
        elif et == EdgeType.ASSOCIATION.value:
            return self._make_pen(
                QColor("#2ECC71"),
                self.base_edge_width,
                Qt.PenStyle.DotLine,
                dashed=True,
            )
        else:
            return self._make_pen(
                self.edge_color,
                self.base_edge_width,
                Qt.PenStyle.SolidLine,
            )

    def _draw_dataset_label(self, painter, edge, midpoint, scale_factor):
        if edge.edge_type != EdgeType.DATASET_MODEL:
            return
        bindings = edge.properties[DATASET_MODEL_RELATION_KEY]["endpoints"]
        names = ", ".join(dict.fromkeys(item["name"] for item in bindings.values()))
        caption = relation_type_label(EdgeType.DATASET_MODEL)
        metrics = painter.fontMetrics()
        names = metrics.elidedText(
            names,
            Qt.TextElideMode.ElideRight,
            max(metrics.horizontalAdvance(caption), metrics.averageCharWidth() * 30),
        )
        text = caption + "\n" + names
        padding = metrics.averageCharWidth()
        width = (
            max(metrics.horizontalAdvance(caption), metrics.horizontalAdvance(names))
            + padding * 2
        )
        height = metrics.height() * 2 + padding
        rect = QRectF(
            -width / 2, -height - padding, width, height
        )
        painter.save()
        painter.translate(midpoint)
        painter.scale(1 / scale_factor, 1 / scale_factor)
        painter.setPen(QApplication.palette().link().color())
        painter.setBrush(QApplication.palette().window())
        painter.drawRoundedRect(rect, padding / 2, padding / 2)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _visual_edge_type_value(self, edge) -> str:
        properties = getattr(edge, "properties", {}) or {}
        if (
            isinstance(properties, dict)
            and str(properties.get("system_relation") or "") == "feature_owner"
        ):
            return EdgeType.HIERARCHY.value
        et = getattr(edge, "edge_type", None)
        if isinstance(et, EdgeType):
            return et.value
        if et is None:
            return ""
        return str(et)

    @staticmethod
    def _edge_is_interactive(edge) -> bool:
        properties = getattr(edge, "properties", None)
        return not (isinstance(properties, dict) and bool(properties.get("transient")))

    # Below this the vector path costs less than keeping a pane-sized bitmap.
    # One relation costs about 0.25 ms to build and stroke in Python, a cached
    # layer about 1-2 ms to composite, whatever the number of relations.
    LAYER_CACHE_MIN_EDGES = 8

    def draw_edges(
        self, painter, edges_to_draw, elements_map, features_map,
        edge_paths=None, scale_factor=1.0, viewport_rect=None, zoom_preview=False,
    ):
        """Reuse the visible relation layer while its geometry/style is unchanged."""
        from screen_selector.selector.ui.canvas.dataset_nodes import (
            DatasetCanvasNode,
            dataset_nodes_for_scale,
        )

        if any(
            isinstance(element, DatasetCanvasNode) and element.origin is not None
            for element in elements_map.values()
        ):
            elements_map = dataset_nodes_for_scale(elements_map, scale=scale_factor)
            # Shared paths may describe another pane's card bounds. The local
            # layout engine reuses matching geometry and keeps the layer cache.
            edge_paths = self._layout_engine.compute(
                edges_to_draw, elements_map, features_map, self.style, scale_factor
            ).edge_paths
        if (len(edges_to_draw) < self.LAYER_CACHE_MIN_EDGES or edge_paths is None
                or viewport_rect is None or viewport_rect.isEmpty()):
            self._layer_cache = None
            self._layer_cache_key = None
            self._layer_rect = self._layer_scale = None
            return self._draw_edges_uncached(painter, edges_to_draw, elements_map, features_map,
                                             edge_paths, scale_factor)
        ratio = painter.device().devicePixelRatioF()
        # Align to device pixels: a fractional DPI must preserve the pen phase.
        rect = raster_layer.device_aligned(viewport_rect, ratio)
        # Bound the pane cache; large export surfaces still use the vector path.
        if raster_layer.device_pixels(rect, ratio) > raster_layer.MAX_PIXELS:
            return self._draw_edges_uncached(painter, edges_to_draw, elements_map, features_map,
                                             edge_paths, scale_factor)
        paths = tuple(edge_paths.get(edge.id) for edge in edges_to_draw)
        # The visible rectangle is not part of the key: a layer drawn with a
        # margin serves a resized or scrolled pane while the pane stays inside it.
        base = (
            ratio, scale_factor, tuple(vars(self.style).items()),
            painter.font().key(), QApplication.palette().cacheKey(), int(painter.renderHints().value),
            relation_type_label(EdgeType.DATASET_MODEL),
        )
        identity = tuple(
            (edge.id, self._visual_edge_type_value(edge), self._edge_is_interactive(edge),
             repr(edge.properties.get(DATASET_MODEL_RELATION_KEY)))
            for edge in edges_to_draw
        )
        # Value copies: an in-place geometry edit must still differ.
        routes = tuple(tuple(point.toTuple() for point in (points or ())) for points in paths)
        key = (base, identity, routes)
        cached = self._layer_cache_key
        if (zoom_preview and self._layer_cache is not None and cached is not None
                and cached[0][0] == base[0] and cached[0][2:] == base[2:] and cached[1:] == key[1:]
                and raster_layer.can_preview(self._layer_rect, self._layer_scale, rect, scale_factor,
                                             self._routes_bounds(routes, scale_factor))):
            # A wheel spin: the same relations at another zoom. Routes live in
            # image space, so the rescaled layer keeps them and their hit targets.
            raster_layer.draw_rescaled(painter, self._layer_cache, self._layer_rect, self._layer_scale)
            return
        covered = self._layer_rect is not None and self._layer_rect.contains(rect)
        rerouted = (self._rerouted_edge_ids(key) if covered and key != self._layer_cache_key
                    else frozenset())
        if rerouted:
            self._draw_over_static_layer(
                painter, rect, ratio, edges_to_draw,
                elements_map, features_map, edge_paths, scale_factor, rerouted,
            )
        else:
            if key != self._layer_cache_key or not covered:
                # New content (a zoom step, a new projection) is drawn for the
                # visible part; the same content asked for another part means
                # the pane is being resized or scrolled: keep a margin.
                # Zooming out in a spin, the margin lets the next notches
                # rescale this layer instead of drawing again; zooming in needs none.
                zooming_out = (zoom_preview and self._layer_scale is not None
                               and scale_factor < self._layer_scale)
                layer_rect = (raster_layer.layer_bounds(rect, ratio)
                              if key == self._layer_cache_key or zooming_out else rect)
                self._layer_cache = self._render_layer(
                    painter, layer_rect, ratio, edges_to_draw,
                    elements_map, features_map, edge_paths, scale_factor,
                )
                self._layer_cache_key = key
                self._layer_rect = layer_rect
                self._layer_scale = scale_factor
                self._static_layer = self._static_layer_key = self._static_hits = None
            raster_layer.blit(painter, self._layer_cache, self._layer_rect, rect, ratio, scale_factor)
        hovered = [edge for edge in edges_to_draw
                   if edge.id in (self.hovered_edge_id, self.hovered_mid_edge_id)]
        if hovered:
            markers, segments = self._last_drawn_markers, self._last_drawn_edges
            self._last_drawn_markers, self._last_drawn_edges = [], []
            try:
                self._draw_edges_uncached(painter, hovered, elements_map, features_map,
                                          edge_paths, scale_factor)
            finally:
                self._last_drawn_markers, self._last_drawn_edges = markers, segments

    def _routes_bounds(self, routes, scale_factor) -> QRectF | None:
        """Image area of every route with its arrow and marker reach."""
        xs = [point[0] for route in routes for point in route or ()]
        ys = [point[1] for route in routes for point in route or ()]
        if not xs:
            return None
        reach = (self.arrow_size + self.marker_radius + 2.0 * self.base_edge_width + 4.0) / scale_factor
        return QRectF(min(xs) - reach, min(ys) - reach,
                      max(xs) - min(xs) + 2 * reach, max(ys) - min(ys) + 2 * reach)

    # Re-route a few relations over a bitmap of the others: a drag moves one
    # frame, and its relations alone must not repaint a hundred others.
    REROUTE_SHARE_LIMIT = 4

    def _rerouted_edge_ids(self, key) -> frozenset:
        """Relations whose route alone differs from the cached full layer."""
        cached = self._layer_cache_key
        if self._layer_cache is None or cached is None or cached[:2] != key[:2]:
            return frozenset()
        cached_routes, routes = cached[2], key[2]
        changed = [key[1][index][0] for index, route in enumerate(routes)
                   if route != cached_routes[index]]
        if not changed or len(changed) * self.REROUTE_SHARE_LIMIT > len(routes):
            return frozenset()
        return frozenset(changed)

    def _render_layer(self, painter, rect, ratio, edges, elements_map,
                      features_map, edge_paths, scale_factor):
        image, layer_painter = raster_layer.layer_painter(painter, rect, ratio, scale_factor)
        hovered_edge, hovered_mid = self.hovered_edge_id, self.hovered_mid_edge_id
        # Relations wholly outside the layer are not drawn: at a deep zoom Qt
        # builds every dash of a long line before it clips it.
        reach = (self.arrow_size + self.marker_radius + 2.0 * self.base_edge_width + 4.0) / scale_factor
        cull = QRectF(rect.x() / scale_factor - reach, rect.y() / scale_factor - reach,
                      rect.width() / scale_factor + 2 * reach, rect.height() / scale_factor + 2 * reach)
        try:
            self.hovered_edge_id = self.hovered_mid_edge_id = None
            self._draw_edges_uncached(layer_painter, edges, elements_map, features_map,
                                      edge_paths, scale_factor, cull_rect=cull)
        finally:
            layer_painter.end()
            self.hovered_edge_id, self.hovered_mid_edge_id = hovered_edge, hovered_mid
        return image

    def _draw_over_static_layer(self, painter, rect, ratio, edges,
                                elements_map, features_map, edge_paths, scale_factor, rerouted):
        """Cached unchanged relations, then the re-routed ones as vectors on top.

        Hit targets of both parts are kept, as a full layer keeps them all.
        """
        static_key = (id(self._layer_cache), rerouted)
        if static_key != self._static_layer_key:
            self._static_layer = self._render_layer(
                painter, self._layer_rect, ratio,
                [edge for edge in edges if edge.id not in rerouted],
                elements_map, features_map, edge_paths, scale_factor,
            )
            self._static_hits = (list(self._last_drawn_markers), list(self._last_drawn_edges))
            self._static_layer_key = static_key
        raster_layer.blit(painter, self._static_layer, self._layer_rect, rect, ratio, scale_factor)
        self._draw_edges_uncached(painter, [edge for edge in edges if edge.id in rerouted],
                                  elements_map, features_map, edge_paths, scale_factor)
        markers, segments = self._static_hits
        self._last_drawn_markers = markers + self._last_drawn_markers
        self._last_drawn_edges = segments + self._last_drawn_edges

    # Smoothed routes kept across paints; dropped whole past this many.
    SMOOTH_PATHS_LIMIT = 8192

    def _draw_edges_uncached(
        self,
        painter: QPainter,
        edges_to_draw: list,
        elements_map: dict,
        features_map: dict,
        edge_paths: dict[str, list[QPointF]] | None = None,
        scale_factor: float = 1.0,
        cull_rect: QRectF | None = None,
    ):
        """Draw image-space paths with screen-sized strokes and decorations.

        ``cull_rect`` (image coordinates) skips relations whose route lies
        wholly outside it; they get no hit targets either.
        """
        self._last_drawn_markers.clear()
        self._last_drawn_edges.clear()
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Draw hierarchical edges first, then logical ones (visual separation)
        hierarchy_edges = []
        logic_edges = []
        for edge in edges_to_draw:
            et_val = self._visual_edge_type_value(edge)
            if et_val == EdgeType.HIERARCHY.value:
                hierarchy_edges.append(edge)
            else:
                logic_edges.append(edge)

        ordered_edges = hierarchy_edges + logic_edges

        if edge_paths is None:
            edge_paths = self._layout_engine.compute(
                edges_to_draw, elements_map, features_map, self.style, scale_factor
            ).edge_paths

        smoothness = float(getattr(self.style, "edge_smoothness", 0.0))
        pens_key = (tuple(vars(self.style).items()), QApplication.palette().cacheKey(),
                    self.edge_color.rgba(), self.base_edge_width)
        if pens_key != self._pens_key:
            self._pens, self._pens_key = {}, pens_key
        if len(self._smooth_paths) > self.SMOOTH_PATHS_LIMIT:
            self._smooth_paths = {}
        base_min_len = float(getattr(self.style, "edge_min_length", 14.0))
        min_len = (
            base_min_len
            if self.style.fixed_thickness
            else base_min_len * float(scale_factor)
        )
        for edge in ordered_edges:
            source_id = edge.source.id
            target_id = edge.target.id
            edge_id = getattr(edge, "id", None)
            points = edge_paths.get(edge_id, None) if edge_id else None
            if not points:
                source_rect = _endpoint_rect(
                    edge.source, elements_map, features_map
                )
                target_rect = _endpoint_rect(
                    edge.target, elements_map, features_map
                )
                if source_rect is None or target_rect is None:
                    continue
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
                    )
                )
            else:
                edge_type = self._visual_edge_type_value(edge)
                pen = self._pens.get(edge_type)
                if pen is None:
                    pen = self._pens[edge_type] = self._pen_for_edge_type(edge_type)
                painter.setPen(pen)

            route = (tuple(point.toTuple() for point in points), smoothness)
            # Dataset relations carry a caption wider than the culling margin.
            if cull_rect is not None and self._visual_edge_type_value(edge) != EdgeType.DATASET_MODEL.value:
                xs = [point[0] for point in route[0]]
                ys = [point[1] for point in route[0]]
                if (max(xs) < cull_rect.left() or min(xs) > cull_rect.right()
                        or max(ys) < cull_rect.top() or min(ys) > cull_rect.bottom()):
                    continue
            smooth_path = self._smooth_paths.get(route, False)
            if smooth_path is False:
                smooth_path = self._smooth_paths[route] = self._smooth_path(points, smoothness)
            if smooth_path:
                painter.drawPath(smooth_path)
            elif len(points) == 2:
                painter.drawLine(points[0], points[1])
            else:
                painter.drawPolyline(QPolygonF(points))

            segments = []
            for i in range(len(points) - 1):
                segments.append((points[i], points[i + 1]))
            if self._edge_is_interactive(edge):
                self._last_drawn_edges.append(
                    {"segments": segments, "edge_id": edge_id}
                )

            self._draw_edge_decorations(painter, edge, points, scale_factor)

    def _draw_edge_decorations(self, painter, edge, points, scale_factor):
        arrow = self._create_arrowhead(points[-2], points[-1], scale_factor)
        edge_type = self._visual_edge_type_value(edge)
        if edge_type == EdgeType.HIERARCHY.value:
            arrow_color = QColor("#B0B0B0")
        elif edge_type == EdgeType.ASSOCIATION.value:
            arrow_color = QColor("#2ECC71")
        elif edge_type == EdgeType.DATASET_MODEL.value:
            arrow_color = QApplication.palette().link().color()
        else:
            arrow_color = self.edge_color
        painter.setBrush(arrow_color)
        painter.drawPolygon(arrow)

        marker_radius = self.marker_radius / scale_factor
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.source_marker_brush)
        if edge_type == EdgeType.HIERARCHY.value:
            painter.drawRect(QRectF(
                points[0].x() - marker_radius,
                points[0].y() - marker_radius,
                marker_radius * 2, marker_radius * 2,
            ))
        else:
            painter.drawEllipse(points[0], marker_radius, marker_radius)
        interactive = self._edge_is_interactive(edge)
        if interactive:
            self._last_drawn_markers.append({
                "pos": points[0], "type": "source",
                "source_id": edge.source.id, "target_id": edge.target.id,
            })

        if edge_type != EdgeType.HIERARCHY.value:
            painter.setBrush(self.target_marker_brush)
            painter.drawEllipse(points[-1], marker_radius, marker_radius)
            if interactive:
                self._last_drawn_markers.append({
                    "pos": points[-1], "type": "target",
                    "source_id": edge.source.id, "target_id": edge.target.id,
                })

        midpoint = point_at_fraction(points, 0.5)
        hovered = self.hovered_mid_edge_id == edge.id
        mid_radius = marker_radius * (1.6 if hovered else 1.0)
        painter.setBrush(QColor("#FFA500") if hovered else QColor("#808080"))
        painter.drawEllipse(midpoint, mid_radius, mid_radius)
        if interactive:
            self._last_drawn_markers.append({
                "pos": midpoint, "type": "mid", "edge_id": edge.id,
            })
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(self._pen_for_edge_type(edge_type))
        self._draw_dataset_label(painter, edge, midpoint, scale_factor)

    def draw_phantom_edge(
        self,
        painter: QPainter,
        start_pos: QPointF,
        current_pos: QPointF,
        scale_factor: float = 1.0,
    ):
        """Draw the pending relation with screen-sized stroke and arrowhead."""
        if not start_pos or not current_pos:
            return
        pen = self._make_pen(
            QColor(Qt.GlobalColor.red),
            self.base_phantom_edge_width,
            Qt.PenStyle.DashLine,
            dashed=True,
        )
        painter.setPen(pen)
        painter.drawLine(start_pos, current_pos)
        arrow = self._create_arrowhead(
            start_pos, current_pos, scale_factor=scale_factor
        )
        painter.setBrush(QColor(Qt.GlobalColor.red))
        painter.drawPolygon(arrow)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def get_marker_at_pos(self, point: QPointF, *, scale_factor: float) -> dict | None:
        """
        Checks whether the point is over any of the last drawn markers.
        This method may be called by the controller.
        """
        hit_radius_sq = ((self.marker_radius + 2) / scale_factor) ** 2
        px, py = float(point.x()), float(point.y())
        # Plain arithmetic: a QLineF per marker for some 300 markers, several
        # times per pointer move, was the largest part of a hover.
        for marker in self._last_drawn_markers:
            xy = marker.get("xy")
            if xy is None:
                pos = marker["pos"]
                xy = marker["xy"] = (float(pos.x()), float(pos.y()))
            dx, dy = px - xy[0], py - xy[1]
            if dx * dx + dy * dy <= hit_radius_sq:
                return marker
        return None

    def get_edge_at_pos(self, point: QPointF, hit_width: float) -> dict | None:
        hit_sq = float(hit_width) * float(hit_width)
        for edge in self._last_drawn_edges:
            segments = edge.get("segments") or []
            for seg in segments:
                if self._distance_sq_point_to_segment(point, seg[0], seg[1]) <= hit_sq:
                    return edge
        return None


def _endpoint_rect(endpoint, elements_map: dict, features_map: dict) -> QRectF | None:
    if endpoint.kind in {SelectionSubjectKind.ELEMENT, "dataset_model"}:
        element = elements_map.get(
            "dataset:" + endpoint.id
            if endpoint.kind == "dataset_model"
            else endpoint.id
        )
        if element is None:
            return None
        return QRectF(
            float(element.x1),
            float(element.y1),
            float(element.width),
            float(element.height),
        )
    if endpoint.kind != SelectionSubjectKind.FEATURE:
        return None
    feature = features_map.get(endpoint.id)
    if feature is None:
        return None
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return QRectF(
            float(geometry.x),
            float(geometry.y),
            max(1.0, float(geometry.w)),
            max(1.0, float(geometry.h)),
        )
    point = getattr(feature, "point", None) or getattr(feature, "target_point", None)
    if point is None:
        return None
    return QRectF(float(point.x) - 1.0, float(point.y) - 1.0, 2.0, 2.0)
