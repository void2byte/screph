"""Registry-driven state, painting and hit-testing for Canvas view aids."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import logging
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)

from .screen_space import screen_space

from screen_selector.selector.domain.canvas_presentation import CanvasOverlayId
from screen_selector.selector.domain.canvas_render_snapshot import (
    freeze_canvas_render_value,
)

Normalizer = Callable[[object], object]
Drawer = Callable[[QPainter, object, "CanvasViewAidDrawContext"], None]
HitTester = Callable[[object, QPointF], dict | None]


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CanvasViewAidDrawContext:
    scale_factor: float
    base_image: QImage | None = None


@dataclass(frozen=True)
class CanvasViewAidDefinition:
    """One independently registered retained Canvas view aid."""

    name: str
    layer_id: str | None
    normalizer: Normalizer
    drawer: Drawer | None = None
    hit_tester: HitTester | None = None
    z_order: int = 0

    def __post_init__(self) -> None:
        if not str(self.name or "").strip():
            raise ValueError("Canvas view aid name must be non-empty")
        if not callable(self.normalizer):
            raise ValueError("Canvas view aid normalizer must be callable")


class CanvasViewAidRegistry:
    """Own retained overlay payloads behind one apply/draw/hit-test boundary."""

    def __init__(self) -> None:
        self._definitions: dict[str, CanvasViewAidDefinition] = {}
        self._payloads: dict[str, object] = {}
        self._register_builtins()

    def register(
        self,
        definition: CanvasViewAidDefinition,
        *,
        initial_payload: object,
    ) -> None:
        name = str(definition.name).strip()
        if name in self._definitions:
            raise ValueError(f"Canvas view aid already exists: {name}")
        normalized_payload = definition.normalizer(initial_payload)
        self._definitions[name] = definition
        self._payloads[name] = normalized_payload

    def register_handler(self, name: object, handler: Callable[[object], None]) -> None:
        normalized = str(getattr(name, "value", name) or "").strip()
        if not normalized or not callable(handler):
            raise ValueError("A named callable overlay handler is required")
        if normalized in self._definitions:
            raise ValueError(f"Canvas overlay handler already exists: {normalized}")

        def apply_and_retain(payload: object) -> object:
            handler(payload)
            return payload

        self._definitions[normalized] = CanvasViewAidDefinition(
            normalized,
            None,
            apply_and_retain,
        )
        self._payloads[normalized] = None

    def apply(self, name: object, payload: object) -> None:
        normalized = str(getattr(name, "value", name) or "").strip()
        definition = self._definitions.get(normalized)
        if definition is None:
            raise ValueError(f"Unsupported shared canvas overlay: {normalized}")
        self._payloads[normalized] = definition.normalizer(payload)

    def payload(self, name: str) -> object:
        payload = self._payloads[str(name)]
        return dict(payload) if isinstance(payload, dict) else payload

    def set_cv_style(
        self,
        *,
        alpha: int | None = None,
        stroke_width: int | None = None,
        fill: bool | None = None,
    ) -> None:
        image, current_alpha, current_stroke, current_fill = self._payloads["cv"]
        self._payloads["cv"] = (
            image,
            current_alpha if alpha is None else max(0, min(255, int(alpha))),
            current_stroke if stroke_width is None else max(1, int(stroke_width)),
            current_fill if fill is None else bool(fill),
        )

    def draw_layer(
        self,
        layer_id: str,
        painter: QPainter,
        *,
        context: CanvasViewAidDrawContext,
        excluded_names: Iterable[str] = (),
    ) -> None:
        excluded = {str(name) for name in excluded_names}
        definitions = sorted(
            (
                definition
                for definition in self._definitions.values()
                if definition.layer_id == layer_id
                and definition.drawer is not None
                and definition.name not in excluded
            ),
            key=lambda definition: (definition.z_order, definition.name),
        )
        self._draw_definitions(definitions, painter, context=context)

    def draw_names(
        self,
        names: Iterable[str],
        painter: QPainter,
        *,
        context: CanvasViewAidDrawContext,
    ) -> None:
        requested = {str(name) for name in names}
        definitions = sorted(
            (
                definition
                for name, definition in self._definitions.items()
                if name in requested and definition.drawer is not None
            ),
            key=lambda definition: (definition.z_order, definition.name),
        )
        drawable_names = {definition.name for definition in definitions}
        missing = requested - drawable_names
        if missing:
            raise ValueError(
                "Canvas view aids are not drawable: " + ", ".join(sorted(missing))
            )
        self._draw_definitions(definitions, painter, context=context)

    def _draw_definitions(
        self,
        definitions: Iterable[CanvasViewAidDefinition],
        painter: QPainter,
        *,
        context: CanvasViewAidDrawContext,
    ) -> None:
        for definition in definitions:
            painter.save()
            try:
                definition.drawer(
                    painter,
                    self._payloads[definition.name],
                    context,
                )
            except Exception:
                logger.exception(
                    "Canvas view aid draw failed: %s",
                    definition.name,
                )
            finally:
                painter.restore()

    def hit_test(self, name: str, point: QPointF) -> dict | None:
        definition = self._definitions.get(str(name))
        if definition is None or definition.hit_tester is None:
            return None
        try:
            return definition.hit_tester(
                self._payloads[definition.name],
                QPointF(point),
            )
        except Exception:
            logger.exception("Canvas view aid hit-test failed: %s", name)
            return None

    def build_cv_overlay(
        self,
        base_size_w: int,
        base_size_h: int,
        roi_rect: object,
        mask_np: object,
        contours_list: object,
        color_bgr=(0, 255, 0),
    ) -> tuple[QImage | None, int, int, bool]:
        _image, alpha, stroke_width, fill = self._payloads["cv"]
        if int(base_size_w) <= 0 or int(base_size_h) <= 0:
            payload = (None, alpha, stroke_width, fill)
            self._payloads["cv"] = payload
            return payload

        import cv2
        import numpy as np

        overlay = np.zeros((base_size_h, base_size_w, 4), dtype=np.uint8)
        if mask_np is not None and roi_rect is not None:
            x, y = int(roi_rect.x()), int(roi_rect.y())
            height, width = mask_np.shape[:2]
            if width > 0 and height > 0:
                x0, y0 = max(0, x), max(0, y)
                x1, y1 = min(base_size_w, x + width), min(base_size_h, y + height)
                clipped_width, clipped_height = x1 - x0, y1 - y0
                if clipped_width > 0 and clipped_height > 0:
                    mask_x, mask_y = x0 - x, y0 - y
                    mask_view = mask_np[
                        mask_y : mask_y + clipped_height,
                        mask_x : mask_x + clipped_width,
                    ]
                    blue, green, red = (int(value) for value in color_bgr[:3])
                    area = overlay[y0:y1, x0:x1]
                    area[..., :3] = (red, green, blue)
                    area[..., 3] = (
                        (mask_view > 0).astype(np.uint8) * alpha if fill else 0
                    )
        if contours_list and roi_rect is not None:
            offset = np.array([int(roi_rect.x()), int(roi_rect.y())])
            blue, green, red = (int(value) for value in color_bgr[:3])
            for contour in contours_list:
                points = contour.reshape(-1, 2) + offset
                cv2.polylines(
                    overlay,
                    [points.astype(np.int32)],
                    True,
                    (red, green, blue, 255),
                    int(stroke_width),
                )
        image = QImage(
            overlay.data,
            overlay.shape[1],
            overlay.shape[0],
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()
        payload = (image, alpha, stroke_width, fill)
        self._payloads["cv"] = payload
        return payload

    def _register_builtins(self) -> None:
        definitions = (
            (
                CanvasViewAidDefinition(
                    "cv", "cv", _normalize_cv, _draw_cv, z_order=90
                ),
                (None, 128, 1, True),
            ),
            (
                CanvasViewAidDefinition(
                    "action_cv", "cv", _normalize_mapping, _draw_action_cv, z_order=100
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    "temporal_cv",
                    "cv",
                    _normalize_mapping,
                    _draw_temporal_cv,
                    _region_hit_test,
                    110,
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    "component_evidence",
                    "cv",
                    _normalize_mapping,
                    _draw_component_evidence,
                    _region_hit_test,
                    120,
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    "agent_preview",
                    "agent",
                    _normalize_mapping,
                    _draw_agent_preview,
                    z_order=130,
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    "active_segment_line",
                    "view_aids",
                    _normalize_line,
                    _draw_active_segment_line,
                    z_order=140,
                ),
                None,
            ),
            (
                CanvasViewAidDefinition(
                    "object_marquee",
                    "view_aids",
                    _normalize_mapping,
                    _draw_object_marquee,
                    z_order=150,
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    "region_draft",
                    "view_aids",
                    _normalize_mapping,
                    _draw_region_draft,
                    z_order=160,
                ),
                {},
            ),
            (
                CanvasViewAidDefinition(
                    IMAGE_EDIT_PREVIEW,
                    IMAGE_EDIT_LAYER,
                    _normalize_image_edit,
                    _draw_image_edit,
                    z_order=170,
                ),
                {},
            ),
        )
        for definition, initial in definitions:
            self.register(definition, initial_payload=initial)


IMAGE_EDIT_PREVIEW = CanvasOverlayId.IMAGE_EDIT_PREVIEW.value
# Drawn above every Canvas layer and independent of their visibility: the
# draft result must stay visible while annotations are hidden.
IMAGE_EDIT_LAYER = "image_edit"


def _rect_tuple(value: object, name: str) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = (float(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"Image edit preview {name} must contain x, y, w, h") from exc
    return x, y, w, h


def _normalize_image_edit(payload: object) -> dict:
    """Draft image preview in source-image coordinates; ``{}`` hides it."""
    if not isinstance(payload, Mapping) or not payload:
        return {}
    image = payload.get("image")
    if not isinstance(image, QImage) or image.isNull():
        raise TypeError("Image edit preview requires a non-null QImage")
    frame = payload.get("frame")
    try:
        frame_w, frame_h = (float(item) for item in frame)
    except (TypeError, ValueError) as exc:
        raise TypeError("Image edit preview frame must contain width and height") from exc
    rect = payload.get("rect")
    return {
        "image": image,
        "target": _rect_tuple(payload.get("target"), "target"),
        "frame": (frame_w, frame_h),
        "rect": None if rect is None else _rect_tuple(rect, "rect"),
    }


def _checker_brush(scale: float) -> QBrush:
    tile = QPixmap(16, 16)
    tile.fill(QColor("#d4d4d8"))
    tile_painter = QPainter(tile)
    tile_painter.fillRect(0, 0, 8, 8, QColor("#f4f4f5"))
    tile_painter.fillRect(8, 8, 8, 8, QColor("#f4f4f5"))
    tile_painter.end()
    brush = QBrush(tile)
    # Keep the transparency checker at a constant on-screen size.
    brush.setTransform(QTransform.fromScale(1.0 / scale, 1.0 / scale))
    return brush


def _draw_image_edit(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if not isinstance(payload, Mapping) or not payload:
        return
    scale = max(float(context.scale_factor), 1e-6)
    image: QImage = payload["image"]
    target = QRectF(*payload["target"])
    frame_w, frame_h = payload["frame"]
    painter.fillRect(QRectF(0.0, 0.0, frame_w, frame_h), QColor(15, 23, 42, 190))
    painter.fillRect(target, _checker_brush(scale))
    exact = (
        abs(target.width() - image.width()) < 1e-6
        and abs(target.height() - image.height()) < 1e-6
    )
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not exact)
    painter.drawImage(target, image)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    outline = QPen(QColor("#f8fafc"), 0)
    outline.setCosmetic(True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(outline)
    painter.drawRect(target)
    rect = payload.get("rect")
    if rect is not None:
        selection = QRectF(*rect)
        fill = QColor("#f59e0b")
        fill.setAlpha(40)
        pen = QPen(QColor("#f59e0b"), 2.0)
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRect(selection)


def _normalize_cv(payload: object) -> tuple[QImage | None, int, int, bool]:
    try:
        image, alpha, stroke_width, fill = payload
    except (TypeError, ValueError) as exc:
        raise TypeError(
            "CV overlay payload must contain image, alpha, stroke and fill"
        ) from exc
    if image is not None and not isinstance(image, QImage):
        raise TypeError("CV overlay image must be QImage or None")
    return (
        image,
        max(0, min(255, int(alpha))),
        max(1, int(stroke_width)),
        bool(fill),
    )


def _normalize_mapping(payload: object) -> dict:
    return (
        freeze_canvas_render_value(dict(payload))
        if isinstance(payload, Mapping)
        else {}
    )


def _normalize_line(payload: object) -> tuple[QPointF, QPointF] | None:
    if payload is None:
        return None
    try:
        first, second = payload
    except (TypeError, ValueError) as exc:
        raise TypeError("Active segment line must contain two points") from exc
    return QPointF(first), QPointF(second)


def _draw_cv(
    painter: QPainter,
    payload: object,
    _context: CanvasViewAidDrawContext,
) -> None:
    image = payload[0]
    if image is not None:
        painter.drawImage(0, 0, image)


def _draw_region_draft(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    draft = payload
    if not isinstance(draft, Mapping) or not draft:
        return
    scale = float(context.scale_factor)
    target = str(draft.get("target") or "")
    color = QColor("#22d3ee" if target.startswith("feature") else "#f59e0b")
    fill = QColor(color)
    fill.setAlpha(36)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(color, 2.0 / scale, Qt.PenStyle.DashLine))
    painter.setBrush(fill)
    shape = str(draft.get("type") or "")
    bbox = draft.get("bbox")
    if shape in {"rect", "ellipse"} and isinstance(bbox, Mapping):
        try:
            rect = QRectF(
                float(bbox["x"]),
                float(bbox["y"]),
                float(bbox["w"]),
                float(bbox["h"]),
            )
        except (KeyError, TypeError, ValueError):
            return
        if shape == "ellipse":
            painter.drawEllipse(rect)
        else:
            painter.drawRect(rect)
        return

    points = _draft_qpoints(draft.get("points"))
    if shape == "polygon":
        preview = _draft_qpoint(draft.get("preview"))
        if preview is not None:
            points.append(preview)
    if len(points) >= 2:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(QPolygonF(points))
    hint = _draft_qpoint(draft.get("hint_point"))
    if draft.get("closure_hint") and hint is not None and points:
        painter.drawLine(points[-1], hint)
    painter.setBrush(QColor(color))
    anchor_radius = 3.5 / scale
    for anchor in _draft_qpoints(draft.get("anchors")):
        painter.drawEllipse(anchor, anchor_radius, anchor_radius)
    cursor = _draft_qpoint(draft.get("cursor"))
    detection_radius = float(draft.get("detection_radius") or 0.0)
    if cursor is not None and detection_radius > 0.0:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(cursor, detection_radius, detection_radius)


def _draft_qpoints(value: object) -> list[QPointF]:
    if not isinstance(value, (list, tuple)):
        return []
    points: list[QPointF] = []
    for item in value:
        point = _draft_qpoint(item)
        if point is not None:
            points.append(point)
    return points


def _draft_qpoint(value: object) -> QPointF | None:
    if value is None:
        return None
    try:
        if hasattr(value, "x") and hasattr(value, "y"):
            return QPointF(float(value.x()), float(value.y()))
        return QPointF(float(value[0]), float(value[1]))
    except (IndexError, TypeError, ValueError):
        return None


def _draw_component_evidence(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    overlay = payload
    if not overlay:
        return
    opacity = max(0.0, min(1.0, float(overlay.get("opacity", 0.85))))
    scale = float(context.scale_factor)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for region in overlay.get("regions") or ():
        if not isinstance(region, dict):
            continue
        rect = _region_rect(region)
        if rect is None:
            continue
        color = QColor(str(region.get("color") or "#22c55e"))
        if not color.isValid():
            color = QColor("#22c55e")
        color.setAlpha(max(24, int(245 * opacity)))
        selected = bool(region.get("selected"))
        accepted = bool(region.get("accepted"))
        painter.setPen(
            QPen(
                color,
                (3.25 if selected else 1.65) / scale,
                Qt.PenStyle.SolidLine if accepted else Qt.PenStyle.DashLine,
            )
        )
        painter.drawRect(rect)
        if not selected:
            continue
        centroid = region.get("centroid") or ()
        if len(centroid) >= 2:
            center = QPointF(float(centroid[0]), float(centroid[1]))
            radius = 6.0 / scale
            painter.drawLine(
                QPointF(center.x() - radius, center.y()),
                QPointF(center.x() + radius, center.y()),
            )
            painter.drawLine(
                QPointF(center.x(), center.y() - radius),
                QPointF(center.x(), center.y() + radius),
            )
        axis = region.get("axis") or ()
        if len(axis) == 2 and all(len(point) >= 2 for point in axis):
            painter.drawLine(
                QPointF(float(axis[0][0]), float(axis[0][1])),
                QPointF(float(axis[1][0]), float(axis[1][1])),
            )
        label = str(region.get("evidence_id") or "")
        if label:
            with screen_space(painter) as transform:
                anchor = transform.map(rect.topLeft())
                painter.drawText(QPointF(anchor.x(), max(10.0, anchor.y() - 4.0)), label)


def _draw_temporal_cv(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    overlay = payload
    if not overlay:
        return
    regions = overlay.get("regions") or ()
    color = QColor(str(overlay.get("color") or "#f59e0b"))
    if not color.isValid():
        color = QColor("#f59e0b")
    fill = QColor(color)
    opacity = max(0.0, min(1.0, float(overlay.get("opacity", 1.0))))
    fill.setAlpha(int(32 * opacity))
    stroke = QColor(color)
    stroke.setAlpha(int(245 * opacity))
    pen_width = 2.0 / context.scale_factor
    wipe_fraction = max(0.0, min(1.0, float(overlay.get("wipe_fraction", 1.0))))
    if context.base_image is not None and wipe_fraction < 1.0:
        painter.setClipRect(
            QRectF(
                0.0,
                0.0,
                context.base_image.width() * wipe_fraction,
                context.base_image.height(),
            )
        )
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(stroke, pen_width))
    painter.setBrush(Qt.BrushStyle.NoBrush if overlay.get("outline_only") else fill)
    for region in regions:
        if not isinstance(region, dict):
            continue
        rect = _region_rect(region)
        if rect is None:
            continue
        state = str(region.get("state") or "tracked")
        region_color = QColor(
            "#ef4444"
            if state in {"lost", "outside"}
            else (
                "#f59e0b"
                if state == "occluded"
                else (
                    "#38bdf8"
                    if str(region.get("kind") or "") == "accepted_markup"
                    else color
                )
            )
        )
        region_color.setAlpha(int(245 * opacity))
        painter.setPen(
            QPen(
                region_color,
                pen_width * (1.5 if region.get("keyframe") else 1.0),
                Qt.PenStyle.DashLine if state == "occluded" else Qt.PenStyle.SolidLine,
            )
        )
        outline = region.get("outline") or ()
        polygon = QPolygonF(
            [
                QPointF(float(point[0]), float(point[1]))
                for point in outline
                if len(point) >= 2
            ]
        )
        if polygon.count() >= 3:
            painter.drawPolygon(polygon)
        else:
            painter.drawRect(rect)
        label = str(region.get("label") or region.get("track_id") or "").strip()
        if label:
            confidence = region.get("confidence")
            confidence_text = (
                f" {float(confidence):.0%}" if confidence is not None else ""
            )
            state_text = (
                f" [{state}]" if state not in {"", "tracked", "accepted"} else ""
            )
            painter.setPen(QPen(region_color, pen_width * 0.7))
            with screen_space(painter) as transform:
                anchor = transform.map(rect.topLeft())
                painter.drawText(
                    QPointF(anchor.x(), max(10.0, anchor.y() - 4.0)),
                    f"{label}{confidence_text}{state_text}",
                )
    trajectory_pen = QPen(stroke, pen_width * 0.8)
    for trajectory in overlay.get("trajectories") or ():
        points = [
            QPointF(float(point[0]), float(point[1]))
            for point in trajectory.get("points") or ()
            if len(point) >= 2
        ]
        if len(points) >= 2:
            painter.setPen(trajectory_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF(points))
    vector_color = QColor("#22d3ee")
    vector_color.setAlpha(max(40, int(220 * opacity)))
    painter.setPen(QPen(vector_color, pen_width * 0.65))
    for vector in overlay.get("vectors") or ():
        if not isinstance(vector, dict):
            continue
        start = QPointF(float(vector.get("x", 0.0)), float(vector.get("y", 0.0)))
        end = QPointF(
            start.x() + float(vector.get("dx", 0.0)),
            start.y() + float(vector.get("dy", 0.0)),
        )
        painter.drawLine(start, end)
        radius = pen_width * 0.6
        painter.drawEllipse(end, radius, radius)
    ghost_pen = QPen(stroke, pen_width, Qt.PenStyle.DashLine)
    ghost_pen.setColor(
        QColor(
            stroke.red(),
            stroke.green(),
            stroke.blue(),
            max(40, int(120 * opacity)),
        )
    )
    painter.setPen(ghost_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for ghost in overlay.get("ghosts") or ():
        bbox = ghost.get("bbox") or ()
        if len(bbox) == 4:
            painter.drawRect(QRectF(*(float(value) for value in bbox)))
    painter.setPen(
        QPen(
            QColor(255, 255, 255, max(80, int(240 * opacity))),
            pen_width * 0.6,
        )
    )
    badge_y = 18.0
    for badge in overlay.get("badges") or ():
        if not isinstance(badge, dict):
            continue
        label = str(badge.get("label") or "event")
        state = str(badge.get("state") or "")
        with screen_space(painter):
            painter.drawText(
                QPointF(8.0, badge_y),
                f"{label}: {state}" if state else label,
            )
        badge_y += 16.0


def _draw_action_cv(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    overlay = payload
    bbox = _candidate_bbox(overlay)
    if not bbox:
        return
    rect = QRectF(
        float(bbox["x"]),
        float(bbox["y"]),
        float(bbox["width"]),
        float(bbox["height"]),
    )
    if rect.width() <= 1.0 or rect.height() <= 1.0:
        return
    color = QColor(str(overlay.get("color") or "#38bdf8"))
    if not color.isValid():
        color = QColor("#38bdf8")
    fill, stroke = QColor(color), QColor(color)
    fill.setAlpha(36)
    stroke.setAlpha(245)
    pen_width = 2.2 / context.scale_factor
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(stroke, pen_width))
    painter.setBrush(fill)
    painter.drawRoundedRect(rect, 4.0 / context.scale_factor, 4.0 / context.scale_factor)
    corner = min(12.0 / context.scale_factor, min(rect.width(), rect.height()) * 0.18)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for origin, horizontal, vertical in (
        (rect.topLeft(), QPointF(corner, 0.0), QPointF(0.0, corner)),
        (rect.topRight(), QPointF(-corner, 0.0), QPointF(0.0, corner)),
        (rect.bottomLeft(), QPointF(corner, 0.0), QPointF(0.0, -corner)),
        (rect.bottomRight(), QPointF(-corner, 0.0), QPointF(0.0, -corner)),
    ):
        painter.drawLine(origin, origin + horizontal)
        painter.drawLine(origin, origin + vertical)


def _draw_agent_preview(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    overlay = payload
    cells = overlay.get("cells")
    if not isinstance(cells, list) or not cells:
        return
    color = QColor(str(overlay.get("color") or "#0ea5e9"))
    if not color.isValid():
        color = QColor("#0ea5e9")
    fill, stroke = QColor(color), QColor(color)
    fill.setAlpha(42)
    stroke.setAlpha(245)
    pen_width = 1.8 / context.scale_factor
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(stroke, pen_width))
    painter.setBrush(fill)
    for cell in cells:
        rect = _agent_cell_rect(cell)
        if rect is not None:
            painter.drawRect(rect)
    target_rect = _agent_target_rect(overlay)
    if target_rect is not None:
        target_color = QColor("#f59e0b")
        target_color.setAlpha(245)
        target_pen = QPen(
            target_color,
            2.4 / context.scale_factor,
        )
        target_pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(target_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(target_rect)


def _draw_active_segment_line(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if payload is None:
        return
    painter.setPen(
        QPen(
            QColor("#FF7F00"),
            2.0 / context.scale_factor,
        )
    )
    painter.drawLine(payload[0], payload[1])


def _draw_object_marquee(
    painter: QPainter,
    payload: object,
    context: CanvasViewAidDrawContext,
) -> None:
    if not isinstance(payload, dict) or not payload.get("enabled"):
        return
    raw_rect = payload.get("rect") or ()
    if len(raw_rect) != 4:
        return
    try:
        left, top, right, bottom = (float(value) for value in raw_rect)
    except (TypeError, ValueError):
        return
    rect = QRectF(left, top, right - left, bottom - top).normalized()
    scale = float(context.scale_factor)
    operation = str(payload.get("operation") or "replace")
    color = QColor("#ef4444" if operation == "subtract" else "#0ea5e9")
    fill = QColor(color)
    fill.setAlpha(28)
    stroke = QColor(color)
    stroke.setAlpha(245)
    pen = QPen(stroke, 1.6 / scale)
    pen.setStyle(Qt.PenStyle.SolidLine)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(pen)
    painter.setBrush(fill)
    painter.drawRect(rect)

    preview_fill = QColor(color)
    preview_fill.setAlpha(38)
    preview_pen = QPen(stroke, 1.0 / scale, Qt.PenStyle.DotLine)
    painter.setPen(preview_pen)
    painter.setBrush(preview_fill)
    for raw_match in payload.get("matches") or ():
        try:
            match_left, match_top, match_right, match_bottom = (
                float(value) for value in raw_match
            )
        except (TypeError, ValueError):
            continue
        match_rect = QRectF(
            match_left,
            match_top,
            match_right - match_left,
            match_bottom - match_top,
        ).normalized()
        if match_rect.width() <= 0.0:
            match_rect.adjust(-3.0 / scale, 0.0, 3.0 / scale, 0.0)
        if match_rect.height() <= 0.0:
            match_rect.adjust(0.0, -3.0 / scale, 0.0, 3.0 / scale)
        painter.drawRect(match_rect)

    count = max(0, int(payload.get("count", 0) or 0))
    element_count = max(0, int(payload.get("element_count", 0) or 0))
    feature_count = max(0, int(payload.get("feature_count", 0) or 0))
    operation_label = {
        "add": "+",
        "subtract": "−",
        "replace": "",
    }.get(operation, "")
    painter.setPen(QPen(stroke, 1.0 / scale))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    with screen_space(painter) as transform:
        painter.drawText(
            transform.map(rect.topLeft()) + QPointF(5.0, 14.0),
            f"{operation_label}{count} · E{element_count}/F{feature_count}",
        )


def _region_hit_test(payload: object, point: QPointF) -> dict | None:
    if not isinstance(payload, dict):
        return None
    for region in reversed(tuple(payload.get("regions") or ())):
        if not isinstance(region, dict):
            continue
        rect = _region_rect(region)
        if rect is not None and rect.contains(point):
            return dict(region)
    return None


def _region_rect(region: dict) -> QRectF | None:
    try:
        rect = QRectF(
            float(region.get("x", 0.0)),
            float(region.get("y", 0.0)),
            float(region.get("width", 0.0)),
            float(region.get("height", 0.0)),
        )
    except (TypeError, ValueError):
        return None
    return rect if rect.width() > 0.0 and rect.height() > 0.0 else None


def _candidate_bbox(overlay: dict) -> dict[str, int]:
    raw = overlay.get("primary_candidate_bbox") or overlay.get("bbox")
    if not isinstance(raw, dict):
        return {}
    try:
        x = int(round(float(raw.get("x", raw.get("left", 0)) or 0)))
        y = int(round(float(raw.get("y", raw.get("top", 0)) or 0)))
        width = int(round(float(raw.get("width", raw.get("w", 0)) or 0)))
        height = int(round(float(raw.get("height", raw.get("h", 0)) or 0)))
    except (TypeError, ValueError):
        return {}
    if width <= 0 or height <= 0:
        return {}
    return {
        "x": max(0, x),
        "y": max(0, y),
        "width": max(1, width),
        "height": max(1, height),
    }


def _agent_cell_rect(cell: object) -> QRectF | None:
    if not isinstance(cell, dict):
        return None
    try:
        x1, y1 = float(cell.get("x1")), float(cell.get("y1"))
        x2, y2 = float(cell.get("x2")), float(cell.get("y2"))
    except (TypeError, ValueError):
        return None
    rect = QRectF(x1, y1, x2 - x1, y2 - y1)
    return rect if rect.width() > 0.0 and rect.height() > 0.0 else None


def _agent_target_rect(overlay: dict) -> QRectF | None:
    manifest = overlay.get("preview_manifest") or overlay.get("before_manifest")
    if not isinstance(manifest, dict):
        return None
    elements = manifest.get("elements")
    if not isinstance(elements, list) or not elements:
        return None
    bbox = elements[0].get("bbox") if isinstance(elements[0], dict) else None
    if not isinstance(bbox, dict):
        return None
    try:
        rect = QRectF(
            float(bbox.get("x1")),
            float(bbox.get("y1")),
            float(bbox.get("width")),
            float(bbox.get("height")),
        )
    except (TypeError, ValueError):
        return None
    return rect if rect.width() > 0.0 and rect.height() > 0.0 else None
