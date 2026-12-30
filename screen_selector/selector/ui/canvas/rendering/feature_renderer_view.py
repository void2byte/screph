from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QBrush

from screen_selector.selector.application.agent_region_review import awaits_review
from screen_selector.selector.domain.features import (
    FeatureKind,
    FeatureMatch,
    ImagePrimitiveFeature,
)
from screen_selector.selector.ui.canvas.geometry_qt_adapter import (
    geometry_to_painter_path,
)
from screen_selector.selector.ui.canvas.rendering.frame_fill import fill_frame_path
from screen_selector.selector.ui.canvas.rendering.screen_space import screen_space
from ui_common.agent_glow import draw_unreviewed_dot


class FeatureRendererView:
    def _pen(self, color: QColor, width: float, *, dashed: bool = False) -> QPen:
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        return pen

    def draw_features(
        self,
        painter: QPainter,
        features_map: dict[str, ImagePrimitiveFeature],
        selected_feature_id: str | None = None,
        hover_feature_id: str | None = None,
        *,
        multi_selected_feature_ids: set | None = None,
        feature_statuses: dict[str, dict] | None = None,
        feature_semantics: dict[str, dict] | None = None,
        scale_factor: float = 1.0,
        reveal_path: QPainterPath | None = None,
    ) -> None:
        multi_selected_feature_ids = set(multi_selected_feature_ids or [])
        status_map = dict(feature_statuses or {})
        semantic_map = dict(feature_semantics or {})
        for feature_id, feature in features_map.items():
            selected = feature_id == selected_feature_id
            hovered = feature_id == hover_feature_id
            multi_selected = feature_id in multi_selected_feature_ids
            self._draw_feature(
                painter,
                feature,
                selected=selected,
                hovered=hovered,
                multi_selected=multi_selected,
                status_payload=status_map.get(str(feature_id), {}),
                semantic_payload=semantic_map.get(str(feature_id), {}),
                scale_factor=scale_factor,
                reveal_path=reveal_path,
            )

    def draw_feature_matches(
        self,
        painter: QPainter,
        matches_map: dict[str, FeatureMatch] | None,
        features_map: dict[str, ImagePrimitiveFeature] | None,
        *,
        selected_feature_id: str | None = None,
        selected_match_id: str | None = None,
        scale_factor: float = 1.0,
    ) -> None:
        _ = scale_factor
        if not isinstance(matches_map, Mapping) or not matches_map:
            return
        feature_ids = (
            set(features_map.keys()) if isinstance(features_map, Mapping) else set()
        )
        for match_id, match in matches_map.items():
            if not isinstance(match, FeatureMatch):
                continue
            feature_id = str(match.feature_id or "")
            if feature_ids and feature_id not in feature_ids:
                continue
            bbox = dict(match.bbox or {})
            width = float(bbox.get("w", 0) or 0)
            height = float(bbox.get("h", 0) or 0)
            if width <= 0 or height <= 0:
                continue
            is_selected = match_id == selected_match_id
            is_active_feature = feature_id == selected_feature_id
            self._draw_match(
                painter,
                match,
                selected=is_selected,
                active_feature=is_active_feature,
            )

    def _draw_feature(
        self,
        painter: QPainter,
        feature: ImagePrimitiveFeature,
        *,
        selected: bool,
        hovered: bool,
        multi_selected: bool,
        status_payload: dict | None = None,
        semantic_payload: dict | None = None,
        scale_factor: float = 1.0,
        reveal_path: QPainterPath | None = None,
    ) -> None:
        kind = (
            feature.kind
            if isinstance(feature.kind, FeatureKind)
            else FeatureKind.from_string(str(feature.kind))
        )
        drawn = False
        if kind == FeatureKind.PIXEL and feature.point is not None:
            self._draw_pixel(
                painter,
                feature,
                selected=selected,
                hovered=hovered,
                multi_selected=multi_selected,
            )
            drawn = True
        elif feature.geometry is not None:
            self._draw_geometry(
                painter,
                feature,
                selected=selected,
                hovered=hovered,
                multi_selected=multi_selected,
                reveal_path=reveal_path,
            )
            drawn = True
        if feature.target_point is not None:
            self._draw_target(
                painter,
                feature.target_point.x,
                feature.target_point.y,
            )
            drawn = True
        if drawn:
            if selected or hovered:
                self._draw_semantic_badges(
                    painter,
                    feature,
                    semantic_payload or {},
                    scale_factor=scale_factor,
                )
            self._draw_status_badge(
                painter,
                feature,
                status_payload or {},
                scale_factor=scale_factor,
            )
            if awaits_review(feature):
                with screen_space(painter) as transform:
                    draw_unreviewed_dot(painter, transform.map(self._feature_badge_anchor(feature)))

    def _draw_semantic_badges(
        self,
        painter: QPainter,
        feature: ImagePrimitiveFeature,
        semantic_payload: dict,
        *,
        scale_factor: float,
    ) -> None:
        origin = self._feature_badge_origin(feature)
        if origin is None:
            return
        labels = self._semantic_badge_labels(semantic_payload)
        if not labels:
            return
        with screen_space(painter) as transform:
            origin = transform.map(origin)
            padding_x, gap, height = 3.0, 2.0, 14.0
            x = origin.x()
            y = max(0.0, origin.y() - height - gap)
            font = QFont(painter.font())
            font.setBold(True)
            font.setPointSizeF(7.0)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            for label, fill in labels:
                width = float(metrics.horizontalAdvance(label)) + padding_x * 2.0
                rect = QRectF(x, y, width, height)
                painter.setBrush(QBrush(fill))
                painter.setPen(self._pen(QColor(20, 24, 32, 225), 0.8))
                painter.drawRect(rect)
                painter.setPen(self._pen(QColor(255, 255, 255, 245), 0.8))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
                x += width + gap

    @staticmethod
    def _semantic_badge_labels(
        semantic_payload: dict,
    ) -> list[tuple[str, QColor]]:
        labels: list[tuple[str, QColor]] = []
        kind_badge = str(semantic_payload.get("feature_kind_badge") or "").strip()
        display_id = str(semantic_payload.get("display_id") or "").strip()
        owner_label = str(semantic_payload.get("feature_owner_label") or "").strip()
        relation_count = int(semantic_payload.get("feature_relation_count") or 0)
        mode_badge = str(semantic_payload.get("feature_mode_badge") or "").strip()
        mode_scope = str(semantic_payload.get("feature_mode_scope") or "").strip()
        if kind_badge:
            labels.append((kind_badge, QColor(8, 145, 178, 235)))
        if display_id:
            labels.append((f"#{display_id}", QColor(71, 85, 105, 235)))
        if owner_label:
            labels.append((f"@{owner_label[:12]}", QColor(22, 163, 74, 235)))
        if relation_count > 0:
            labels.append((f"L{relation_count}", QColor(147, 51, 234, 235)))
        if mode_badge:
            mode_color = QColor(37, 99, 235, 235)
            if mode_scope == "foreign":
                mode_color = QColor(217, 119, 6, 235)
            elif mode_scope == "unscoped":
                mode_color = QColor(100, 116, 139, 235)
            labels.append((mode_badge, mode_color))
        return labels

    def _feature_badge_origin(
        self,
        feature: ImagePrimitiveFeature,
    ) -> QPointF | None:
        geometry = getattr(feature, "geometry", None)
        if geometry is not None:
            points = self._qpoints(getattr(geometry, "points", []) or [])
            if points:
                return QPointF(
                    min(point.x() for point in points),
                    min(point.y() for point in points),
                )
            return QPointF(
                float(getattr(geometry, "x", 0) or 0),
                float(getattr(geometry, "y", 0) or 0),
            )
        point = getattr(feature, "point", None) or getattr(
            feature,
            "target_point",
            None,
        )
        if point is None:
            return None
        return QPointF(float(point.x), float(point.y))

    def _draw_pixel(
        self,
        painter: QPainter,
        feature: ImagePrimitiveFeature,
        *,
        selected: bool,
        hovered: bool,
        multi_selected: bool,
    ) -> None:
        point = feature.point
        if point is None:
            return
        color = QColor(255, 220, 64) if selected else QColor(64, 210, 255)
        if multi_selected and not selected:
            color = QColor(56, 189, 248)
        if hovered and not selected:
            color = QColor(80, 255, 180)
        with screen_space(painter) as transform:
            center = transform.map(QPointF(float(point.x), float(point.y)))
            x, y = center.x(), center.y()
            painter.setPen(self._pen(color, 1.5))
            painter.drawLine(QPointF(x - 6, y), QPointF(x + 6, y))
            painter.drawLine(QPointF(x, y - 6), QPointF(x, y + 6))
            hex_color = str((feature.color or {}).get("hex") or "")
            if hex_color:
                painter.setPen(self._pen(QColor(20, 20, 20, 220), 1.0))
                painter.setBrush(QBrush(QColor(hex_color)))
                painter.drawRect(QRectF(x + 7, y - 5, 10, 10))

    def _draw_geometry(
        self,
        painter: QPainter,
        feature: ImagePrimitiveFeature,
        *,
        selected: bool,
        hovered: bool,
        multi_selected: bool,
        reveal_path: QPainterPath | None,
    ) -> None:
        geometry = feature.geometry
        if geometry is None:
            return
        rect = QRectF(
            float(geometry.x), float(geometry.y), float(geometry.w), float(geometry.h)
        )
        kind = (
            feature.kind
            if isinstance(feature.kind, FeatureKind)
            else FeatureKind.from_string(str(feature.kind))
        )
        color = QColor(0, 210, 190, 230)
        dashed = False
        if kind == FeatureKind.PATTERN:
            color = QColor(255, 190, 60, 230)
            dashed = True
        elif kind == FeatureKind.REGION_GRID:
            color = QColor(120, 170, 255, 230)
        elif kind == FeatureKind.STATIC_DIFF:
            color = QColor(230, 110, 255, 230)
            dashed = True
        if selected:
            color = QColor(255, 220, 64, 255)
        elif multi_selected:
            color = QColor(56, 189, 248, 255)
            dashed = True
        elif hovered:
            color = QColor(color.red(), color.green(), color.blue(), 255)
        if str(geometry.type or "rect") in {"polygon", "path"} and geometry.points:
            self._draw_point_geometry(
                painter,
                geometry,
                color,
                selected=selected,
                multi_selected=multi_selected,
                dashed=dashed,
                reveal_path=reveal_path,
            )
            return
        path = geometry_to_painter_path(geometry.geometry_v1)
        fill_frame_path(
            painter, path, QBrush(QColor(color.red(), color.green(), color.blue(), 24)),
            reveal_path,
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            self._pen(
                color,
                2.0 if selected or multi_selected else 1.4,
                dashed=dashed,
            )
        )
        painter.drawPath(path)
        if kind == FeatureKind.REGION_GRID:
            self._draw_grid_lines(painter, rect, feature)

    def _draw_point_geometry(
        self,
        painter: QPainter,
        geometry,
        color: QColor,
        *,
        selected: bool,
        multi_selected: bool,
        dashed: bool,
        reveal_path: QPainterPath | None,
    ) -> None:
        points = self._qpoints(geometry.points)
        if not points:
            return
        is_closed = self._is_closed(points)
        path = geometry_to_painter_path(geometry.geometry_v1)
        if is_closed:
            fill_frame_path(
                painter, path,
                QBrush(QColor(color.red(), color.green(), color.blue(), 24)),
                reveal_path,
            )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            self._pen(
                color,
                2.0 if selected or multi_selected else 1.4,
                dashed=dashed,
            )
        )
        painter.drawPath(path)
        if selected or multi_selected:
            handle_color = (
                QColor(255, 220, 64, 220) if selected else QColor(56, 189, 248, 220)
            )
            painter.setBrush(QBrush(handle_color))
            painter.setPen(self._pen(QColor(30, 30, 30, 220), 0.8))
            with screen_space(painter) as transform:
                for point in points:
                    center = transform.map(point)
                    painter.drawEllipse(QRectF(center.x() - 2.5, center.y() - 2.5, 5, 5))

    def _draw_grid_lines(
        self,
        painter: QPainter,
        rect: QRectF,
        feature: ImagePrimitiveFeature,
    ) -> None:
        grid = dict(feature.grid or {})
        rows = max(1, int(grid.get("rows", 3) or 3))
        cols = max(1, int(grid.get("cols", 3) or 3))
        painter.setPen(self._pen(QColor(120, 170, 255, 150), 0.8, dashed=True))
        for col in range(1, cols):
            x = rect.left() + rect.width() * (col / cols)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for row in range(1, rows):
            y = rect.top() + rect.height() * (row / rows)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

    def _draw_target(self, painter: QPainter, x: int, y: int) -> None:
        with screen_space(painter) as transform:
            center = transform.map(QPointF(float(x), float(y)))
            cx, cy = center.x(), center.y()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(self._pen(QColor(255, 80, 80, 245), 1.5))
            painter.drawEllipse(QRectF(cx - 5, cy - 5, 10, 10))
            painter.drawLine(QPointF(cx - 8, cy), QPointF(cx + 8, cy))
            painter.drawLine(QPointF(cx, cy - 8), QPointF(cx, cy + 8))

    def _draw_status_badge(
        self,
        painter: QPainter,
        feature: ImagePrimitiveFeature,
        status_payload: dict,
        *,
        scale_factor: float,
    ) -> None:
        status = str(status_payload.get("feature_issue_status") or "").strip()
        if status not in {"error", "warning"}:
            return
        anchor = self._feature_badge_anchor(feature)
        if anchor is None:
            return
        fill = (
            QColor(220, 38, 38, 235) if status == "error" else QColor(245, 158, 11, 235)
        )
        with screen_space(painter) as transform:
            anchor = transform.map(anchor)
            radius, offset = 6.0, 11.4
            rect = QRectF(anchor.x() + offset - radius, anchor.y() - offset - radius,
                          radius * 2.0, radius * 2.0)
            painter.setBrush(QBrush(fill))
            painter.setPen(self._pen(QColor(24, 24, 24, 230), 0.8))
            painter.drawEllipse(rect)
            font = QFont(painter.font())
            font.setBold(True)
            font.setPointSizeF(8.0)
            painter.setFont(font)
            painter.setPen(self._pen(QColor(255, 255, 255, 245), 0.8))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "!")

    def _feature_badge_anchor(
        self,
        feature: ImagePrimitiveFeature,
    ) -> QPointF | None:
        geometry = getattr(feature, "geometry", None)
        if geometry is not None:
            points = self._qpoints(getattr(geometry, "points", []) or [])
            if points:
                right = max(point.x() for point in points)
                top = min(point.y() for point in points)
                return QPointF(right, top)
            return QPointF(
                float(getattr(geometry, "x", 0) or 0)
                + float(getattr(geometry, "w", 0) or 0),
                float(getattr(geometry, "y", 0) or 0),
            )
        point = getattr(feature, "point", None) or getattr(
            feature,
            "target_point",
            None,
        )
        if point is None:
            return None
        return QPointF(float(point.x), float(point.y))

    def _draw_match(
        self,
        painter: QPainter,
        match: FeatureMatch,
        *,
        selected: bool,
        active_feature: bool,
    ) -> None:
        bbox = dict(match.bbox or {})
        rect = QRectF(
            float(bbox.get("x", 0) or 0),
            float(bbox.get("y", 0) or 0),
            float(bbox.get("w", 0) or 0),
            float(bbox.get("h", 0) or 0),
        )
        if rect.width() <= 0 or rect.height() <= 0:
            return
        stroke = QColor(255, 156, 64, 235 if active_feature else 150)
        fill = QColor(255, 156, 64, 36 if active_feature else 16)
        width = 1.2
        if selected:
            stroke = QColor(255, 230, 96, 255)
            fill = QColor(255, 230, 96, 56)
            width = 2.0
        painter.setBrush(QBrush(fill))
        painter.setPen(self._pen(stroke, width, dashed=not selected))
        painter.drawRect(rect)
        if match.target_point is not None:
            self._draw_match_target(
                painter,
                float(match.target_point.x),
                float(match.target_point.y),
                stroke,
            )

    def _draw_match_target(
        self,
        painter: QPainter,
        x: float,
        y: float,
        color: QColor,
    ) -> None:
        with screen_space(painter) as transform:
            center = transform.map(QPointF(x, y))
            painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 210)))
            painter.setPen(self._pen(QColor(24, 24, 24, 220), 0.8))
            painter.drawEllipse(QRectF(center.x() - 3, center.y() - 3, 6, 6))

    @staticmethod
    def _qpoints(raw_points) -> list[QPointF]:
        points: list[QPointF] = []
        for point in raw_points or []:
            try:
                if isinstance(point, QPointF):
                    points.append(QPointF(point))
                elif hasattr(point, "x") and hasattr(point, "y"):
                    points.append(QPointF(float(point.x()), float(point.y())))
                else:
                    x, y = point
                    points.append(QPointF(float(x), float(y)))
            except Exception:
                continue
        return points

    @staticmethod
    def _is_closed(points: list[QPointF], eps: float = 1.0) -> bool:
        if len(points) < 3:
            return False
        first = points[0]
        last = points[-1]
        return abs(first.x() - last.x()) <= eps and abs(first.y() - last.y()) <= eps
