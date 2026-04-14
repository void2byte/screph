from __future__ import annotations

"""Qt view for the CV-method flow inside the pipeline layer.

This widget renders method/dataflow nodes only. It must not be confused with
the higher-level selector `canvas_widget`, which operates on annotated image
elements and code-generation relationships.
"""

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal, QCoreApplication, QSignalBlocker
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ...methods.core.output_modes import normalize_output_modes, output_mode_labels
from .compiler import compile_graph_spec
from .validation import analyze_graph_spec
from .comment_frames import CommentFrameSpec, get_comment_frames, update_comment_frame
from .lock_state import is_comment_frame_locked, is_graph_node_locked
from .models import (
    GraphEdgeSpec,
    GraphNodeRole,
    GraphNodeSpec,
    GraphSpec,
    get_graph_node_layout_size,
    set_graph_node_layout_size,
)
from .runtime_visuals import (
    collect_runtime_payload_kinds,
    edge_semantic_label,
    edge_state_badge,
    edge_state_pen_style,
    payload_kind_badge,
    payload_kind_color,
)


logger = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("CVMethodGraphView", text)


_ROLE_COLORS = {
    GraphNodeRole.SOURCE.value: QColor(64, 120, 210),
    GraphNodeRole.METHOD.value: QColor(70, 150, 110),
    GraphNodeRole.CONTROL.value: QColor(160, 120, 50),
    GraphNodeRole.UTILITY.value: QColor(120, 120, 140),
    GraphNodeRole.SINK.value: QColor(150, 80, 100),
}

_WORKSPACE_LEFT = 0.0
_WORKSPACE_TOP = 0.0
_WORKSPACE_PADDING = 140.0
_DEFAULT_WORKSPACE_WIDTH = 960.0
_DEFAULT_WORKSPACE_HEIGHT = 540.0


def _estimated_node_total_height(node: GraphNodeSpec) -> float:
    inputs_count = len(_build_display_port_entries(node, is_output=False))
    outputs_count = len(_build_display_port_entries(node, is_output=True))
    count = max(inputs_count, outputs_count, 2)
    body_height = 26.0 + count * 18.0 + 12.0
    return 28.0 + body_height


def _node_port_display_text(port: object, *, is_output: bool) -> str:
    direction = _tr("выход") if is_output else _tr("вход")
    key = str(getattr(port, "key", "") or "").strip()
    kind = str(getattr(port, "kind", "") or "").strip()
    if key and kind:
        return f"{direction}  {key}:{kind}"
    if key:
        return f"{direction}  {key}"
    if kind:
        return f"{direction}  {kind}"
    return direction


def _node_param_bool(node: GraphNodeSpec, key: str) -> bool:
    try:
        return bool((getattr(node, "params", {}) or {}).get(str(key or ""), False))
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read bool node param node_id=%s key=%s",
            str(getattr(node, "id", "") or ""),
            str(key or ""),
            exc_info=exc,
        )
        return False


def _node_param_text(node: GraphNodeSpec, key: str) -> str:
    try:
        value = (getattr(node, "params", {}) or {}).get(str(key or ""))
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read text node param node_id=%s key=%s",
            str(getattr(node, "id", "") or ""),
            str(key or ""),
            exc_info=exc,
        )
        value = None
    return str(value or "").strip().lower()


def _node_output_modes(node: GraphNodeSpec) -> tuple[str, ...]:
    try:
        value = (getattr(node, "params", {}) or {}).get("output_mode")
    except Exception as exc:
        logger.debug(
            "method_graph_view: failed to read output_mode node_id=%s",
            str(getattr(node, "id", "") or ""),
            exc_info=exc,
        )
        value = None
    return normalize_output_modes(value)


def _result_mode_key(node: GraphNodeSpec) -> str:
    output_modes = _node_output_modes(node)
    if len(output_modes) > 1:
        return "multi"
    if output_modes:
        return output_modes[0]
    if _node_param_bool(node, "simple_cut"):
        return "cutout"
    return "binary"


def _result_mode_label(node: GraphNodeSpec) -> str:
    output_modes = _node_output_modes(node)
    if len(output_modes) > 1:
        return ", ".join(output_mode_labels(output_modes))
    mode = _result_mode_key(node)
    if mode == "cutout":
        return _tr("вырезка")
    if mode == "grayscale":
        return _tr("оттенки серого")
    return _tr("бинарная маска")


def _raw_port_info(port: object, *, is_output: bool) -> dict[str, Any]:
    direction = "output" if is_output else "input"
    key = str(getattr(port, "key", "") or "").strip()
    kind = str(getattr(port, "kind", "") or "").strip()
    optional = bool(getattr(port, "optional", False))
    return {
        "direction": direction,
        "is_output": bool(is_output),
        "key": key,
        "kind": kind,
        "optional": optional,
        "display_name": key or kind or ("output" if is_output else "input"),
        "display_text": _node_port_display_text(port, is_output=is_output),
        "match_keys": {key} if key else set(),
        "display_role": "port",
    }


def _supports_collapsed_result_output(node: GraphNodeSpec) -> bool:
    if len(_node_output_modes(node)) > 1:
        return False
    output_keys = {
        str(getattr(port, "key", "") or "").strip()
        for port in (getattr(node, "outputs", ()) or ())
    }
    return "mask" in output_keys and "image" in output_keys


def _build_display_port_entries(node: GraphNodeSpec, *, is_output: bool) -> list[dict[str, Any]]:
    raw_ports = list(getattr(node, "outputs", ()) if is_output else getattr(node, "inputs", ()) or ())
    if not is_output or not _supports_collapsed_result_output(node):
        return [_raw_port_info(port, is_output=is_output) for port in raw_ports]

    ports_by_key = {
        str(getattr(port, "key", "") or "").strip(): port
        for port in raw_ports
    }
    preferred_key = "mask" if _result_mode_key(node) == "binary" else "image"
    preferred_port = ports_by_key.get(preferred_key) or ports_by_key.get("mask") or ports_by_key.get("image")
    if preferred_port is None:
        return [_raw_port_info(port, is_output=is_output) for port in raw_ports]

    collapsed_kind = str(getattr(preferred_port, "kind", "") or "").strip()
    collapsed_optional = bool(getattr(preferred_port, "optional", False))
    collapsed_match_keys = {
        key
        for key in ("mask", "image")
        if key in ports_by_key
    }
    collapsed_display = {
        "direction": "output",
        "is_output": True,
        "key": str(getattr(preferred_port, "key", "") or "").strip(),
        "kind": collapsed_kind,
        "optional": collapsed_optional,
        "display_name": _tr("результат"),
        "display_text": _tr("результат:{kind} [{mode}]").format(
            kind=collapsed_kind or "value",
            mode=_result_mode_label(node),
        ),
        "match_keys": collapsed_match_keys,
        "display_role": "collapsed_result",
        "display_mode": _result_mode_key(node),
        "display_mode_label": _result_mode_label(node),
    }

    entries: list[dict[str, Any]] = []
    collapsed_added = False
    for port in raw_ports:
        key = str(getattr(port, "key", "") or "").strip()
        if key in {"mask", "image"}:
            if not collapsed_added:
                entries.append(collapsed_display)
                collapsed_added = True
            continue
        entries.append(_raw_port_info(port, is_output=is_output))
    if not collapsed_added:
        entries.insert(0, collapsed_display)
    return entries


def _estimated_node_total_width(node: GraphNodeSpec) -> float:
    app = QApplication.instance()
    base_font = app.font() if app is not None else QFont()
    title_font = QFont(base_font)
    title_font.setBold(True)
    body_font = QFont(base_font)
    body_font.setBold(False)
    title_metrics = QFontMetricsF(title_font)
    body_metrics = QFontMetricsF(body_font)

    title_text = str(getattr(node, "title", "") or getattr(node, "node_type", "") or "")
    node_type_text = str(getattr(node, "node_type", "") or "")
    title_width = max(title_metrics.horizontalAdvance(title_text), body_metrics.horizontalAdvance(node_type_text))

    input_width = max(
        (
            body_metrics.horizontalAdvance(str(port.get("display_text") or ""))
            for port in _build_display_port_entries(node, is_output=False)
        ),
        default=0.0,
    )
    output_width = max(
        (
            body_metrics.horizontalAdvance(str(port.get("display_text") or ""))
            for port in _build_display_port_entries(node, is_output=True)
        ),
        default=0.0,
    )
    ports_width = max(input_width, output_width)

    role = str(getattr(getattr(node, "role", None), "value", getattr(node, "role", "")) or "").strip()
    side_reserve = 188.0 if role == GraphNodeRole.METHOD.value else 128.0
    width = max(240.0, title_width + side_reserve + 24.0, (ports_width * 2.0) + 40.0)
    stored_size = get_graph_node_layout_size(node)
    if stored_size is not None:
        width = max(width, float(stored_size[0]))
    return width


class _GraphView(QGraphicsView):
    def __init__(self, scene: QGraphicsScene, parent: Optional[QWidget] = None):
        super().__init__(scene, parent)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QBrush(QColor(18, 24, 32)))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._default_drag_mode = QGraphicsView.DragMode.RubberBandDrag

    def wheelEvent(self, event):
        if bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            delta = event.angleDelta().y()
            factor = 1.12 if delta > 0 else 1.0 / 1.12
            self.scale(factor, factor)
            owner = self.parent()
            refresher = getattr(owner, "_update_minimap", None)
            if callable(refresher):
                refresher()
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        owner = self.parent()
        resize_handler = getattr(owner, "_begin_comment_frame_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        resize_handler = getattr(owner, "_begin_node_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        drag_state = getattr(owner, "_has_active_connection_drag", None)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and callable(drag_state)
            and drag_state()
        ):
            event.accept()
            return
        inline_handler = getattr(owner, "_handle_inline_node_action_from_event", None)
        if callable(inline_handler) and inline_handler(event):
            return
        handler = getattr(owner, "_begin_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        move_handler = getattr(owner, "_begin_move_tracking_from_event", None)
        if callable(move_handler):
            move_handler(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        owner = self.parent()
        resize_handler = getattr(owner, "_update_comment_frame_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        resize_handler = getattr(owner, "_update_node_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        cursor_handler = getattr(owner, "_update_hover_cursor_from_event", None)
        if callable(cursor_handler):
            cursor_handler(event)
        handler = getattr(owner, "_update_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        tooltip_handler = getattr(owner, "_update_port_hover_from_event", None)
        if callable(tooltip_handler):
            tooltip_handler(event)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        owner = self.parent()
        resize_handler = getattr(owner, "_finish_comment_frame_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        resize_handler = getattr(owner, "_finish_node_resize_from_event", None)
        if callable(resize_handler) and resize_handler(event):
            return
        handler = getattr(owner, "_finish_connection_drag_from_event", None)
        if callable(handler) and handler(event):
            return
        super().mouseReleaseEvent(event)
        move_handler = getattr(owner, "_finish_move_tracking_from_event", None)
        if callable(move_handler):
            move_handler(event)

    def contextMenuEvent(self, event):
        owner = self.parent()
        handler = getattr(owner, "_show_context_menu_from_event", None)
        if callable(handler) and handler(event):
            return
        super().contextMenuEvent(event)

    def mouseDoubleClickEvent(self, event):
        owner = self.parent()
        handler = getattr(owner, "_handle_double_click_from_event", None)
        if callable(handler) and handler(event):
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        QToolTip.hideText()
        super().leaveEvent(event)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawBackground(painter, rect)
        owner = self.parent()
        handler = getattr(owner, "_draw_background_grid", None)
        if callable(handler):
            handler(painter, rect)


class _MiniMapView(QGraphicsView):
    def __init__(self, scene: QGraphicsScene, main_view: _GraphView, parent: Optional[QWidget] = None):
        super().__init__(scene, parent)
        self._main_view = main_view
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setInteractive(False)
        self.setBackgroundBrush(QBrush(QColor(12, 16, 22, 238)))
        self.setStyleSheet("QGraphicsView { border: 1px solid rgba(210, 220, 235, 70); border-radius: 10px; }")

    def _fit_scene(self) -> None:
        rect = self.sceneRect()
        if rect.isValid() and rect.width() > 1.0 and rect.height() > 1.0:
            self.fitInView(rect.adjusted(-24.0, -24.0, 24.0, 24.0), Qt.AspectRatioMode.KeepAspectRatio)

    def paintEvent(self, event):
        self._fit_scene()
        super().paintEvent(event)
        if self.scene() is None:
            return
        view_rect = self._main_view.mapToScene(self._main_view.viewport().rect()).boundingRect()
        mini_rect = self.mapFromScene(view_rect).boundingRect()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QBrush(QColor(102, 181, 255, 28)))
        painter.setPen(QPen(QColor(102, 181, 255, 220), 1.4))
        painter.drawRoundedRect(QRectF(mini_rect), 6, 6)
        painter.end()

    def _center_main_view(self, scene_pos: QPointF) -> None:
        self._main_view.centerOn(scene_pos)
        self.viewport().update()
        self._main_view.viewport().update()

    def mousePressEvent(self, event):
        self._center_main_view(self.mapToScene(event.position().toPoint()))
        event.accept()

    def mouseMoveEvent(self, event):
        if bool(event.buttons() & Qt.MouseButton.LeftButton):
            self._center_main_view(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)


class _CommentFrameItem(QGraphicsObject):
    header_h = 30.0
    min_width = 220.0
    min_height = 140.0
    resize_handle_size = 16.0

    def __init__(self, frame: CommentFrameSpec, on_moved, view_owner=None, parent: Optional[QGraphicsItem] = None):
        super().__init__(parent)
        self.frame = frame
        self._on_moved = on_moved
        self._view_owner = view_owner
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(-20.0)
        self._apply_interaction_state()

    def is_locked(self) -> bool:
        return is_comment_frame_locked(self.frame)

    def _apply_interaction_state(self) -> None:
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not self.is_locked())
        self.setToolTip(
            _tr("Эта группа/комментарий заблокирована.\n\nПока она не разблокирована, перемещение, изменение размера, редактирование и удаление недоступны.")
            if self.is_locked()
            else ""
        )

    @property
    def width(self) -> float:
        return max(float(self.frame.size[0]), self.min_width)

    @property
    def height(self) -> float:
        return max(float(self.frame.size[1]), self.min_height)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.width, self.height)

    def resize_handle_rect(self) -> QRectF:
        return QRectF(
            max(self.width - self.resize_handle_size - 8.0, 8.0),
            max(self.height - self.resize_handle_size - 8.0, 8.0),
            self.resize_handle_size,
            self.resize_handle_size,
        )

    def hit_test_resize_handle(self, local_pos: QPointF) -> bool:
        return self.resize_handle_rect().contains(local_pos)

    def set_size(self, width: float, height: float) -> None:
        normalized_width = max(float(width), self.min_width)
        normalized_height = max(float(height), self.min_height)
        current_width = float(self.frame.size[0])
        current_height = float(self.frame.size[1])
        if normalized_width == current_width and normalized_height == current_height:
            return
        self.prepareGeometryChange()
        self.frame.size = (normalized_width, normalized_height)
        self.update()

    def itemChange(self, change, value):
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
            and self.scene() is not None
            and isinstance(value, QPointF)
        ):
            scene_rect = self.scene().sceneRect()
            if scene_rect.isValid():
                bounds = self.boundingRect()
                min_x = scene_rect.left() + 8.0
                min_y = scene_rect.top() + 8.0
                max_x = max(min_x, scene_rect.right() - bounds.width() - 8.0)
                max_y = max(min_y, scene_rect.bottom() - bounds.height() - 8.0)
                clamped_x = min(max(float(value.x()), min_x), max_x)
                clamped_y = min(max(float(value.y()), min_y), max_y)
                if bool(getattr(self._view_owner, "_snap_to_grid", False)):
                    grid = max(int(getattr(self._view_owner, "_grid_size", 20) or 20), 8)
                    clamped_x = round(clamped_x / grid) * grid
                    clamped_y = round(clamped_y / grid) * grid
                    clamped_x = min(max(float(clamped_x), min_x), max_x)
                    clamped_y = min(max(float(clamped_y), min_y), max_y)
                return QPointF(clamped_x, clamped_y)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            try:
                self._on_moved(self.frame.id, value)
            except Exception as exc:
                logger.debug(
                    "method_graph_view: failed to propagate comment frame move frame_id=%s",
                    str(getattr(self.frame, "id", "") or ""),
                    exc_info=exc,
                )
        try:
            return super().itemChange(change, value)
        except RuntimeError:
            logger.debug("method_graph_view: comment frame itemChange ignored after C++ deletion")
            return value

    def paint(self, painter: QPainter, option, widget=None):
        del option, widget
        rect = self.boundingRect()
        color = QColor(str(self.frame.color or "#4f6fd7"))
        if not color.isValid():
            color = QColor("#4f6fd7")
        header_color = QColor(color)
        header_color.setAlpha(78)
        body_color = QColor(color)
        body_color.setAlpha(28)
        border_color = QColor(color)
        border_color.setAlpha(170 if not self.isSelected() else 255)
        if self.isSelected():
            border_color = QColor(255, 213, 102)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(body_color))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setBrush(QBrush(header_color))
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), self.header_h), 12, 12)
        painter.fillRect(QRectF(0.0, self.header_h - 12.0, rect.width(), 12.0), header_color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_color, 1.5, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 12, 12)

        title_font = painter.font()
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(238, 243, 250))
        painter.drawText(
            QRectF(12.0, 4.0, rect.width() - 24.0, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(self.frame.title or _tr("Группа")),
        )

        if self.is_locked():
            locked_rect = QRectF(max(rect.width() - 72.0, 12.0), 6.0, 60.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(12, 18, 24, 190)))
            painter.drawRoundedRect(locked_rect, 9, 9)
            painter.setPen(QColor(238, 243, 250))
            locked_font = painter.font()
            locked_font.setBold(True)
            locked_font.setPointSize(max(locked_font.pointSize() - 1, 8))
            painter.setFont(locked_font)
            painter.drawText(locked_rect, Qt.AlignmentFlag.AlignCenter, _tr("ЗАБЛОКИРОВАНО"))

        body_font = painter.font()
        body_font.setBold(False)
        painter.setFont(body_font)
        painter.setPen(QColor(196, 205, 218))
        comment = str(self.frame.comment or "").strip() or _tr("Комментарий")
        painter.drawText(
            QRectF(12.0, self.header_h + 8.0, rect.width() - 24.0, rect.height() - self.header_h - 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            comment,
        )

        if not self.is_locked():
            handle_rect = self.resize_handle_rect()
            handle_color = QColor(border_color)
            handle_fill = QColor(color)
            handle_fill.setAlpha(150 if self.isSelected() else 92)
            painter.setPen(QPen(handle_color, 1.0))
            painter.setBrush(QBrush(handle_fill))
            painter.drawRoundedRect(handle_rect, 4, 4)
            painter.setPen(QPen(QColor(238, 243, 250, 210), 1.0))
            painter.drawLine(
                handle_rect.right() - 8.0,
                handle_rect.bottom() - 3.0,
                handle_rect.right() - 3.0,
                handle_rect.bottom() - 8.0,
            )
            painter.drawLine(
                handle_rect.right() - 12.0,
                handle_rect.bottom() - 3.0,
                handle_rect.right() - 3.0,
                handle_rect.bottom() - 12.0,
            )


class _NodeItem(QGraphicsObject):
    header_h = 28.0
    line_h = 18.0
    port_radius = 5.0
    port_hit_radius = 11.0
    resize_handle_size = 16.0

    def __init__(self, node: GraphNodeSpec, on_moved, view_owner=None, parent: Optional[QGraphicsItem] = None):
        super().__init__(parent)
        self.node = node
        self._on_moved = on_moved
        self._view_owner = view_owner
        self._runtime_entry: Dict[str, object] = {}
        self._validation_entry: Dict[str, object] = {}
        self._port_highlights: Dict[tuple[str, str], str] = {}
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self._apply_interaction_state()

    def is_locked(self) -> bool:
        return is_graph_node_locked(self.node)

    def _apply_interaction_state(self) -> None:
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not self.is_locked())

    def _size_bounds(self) -> tuple[float, float, float, float]:
        content_width = self._content_width()
        content_height = self._content_height()
        min_width = max(content_width * 0.5, 120.0)
        max_width = max(content_width * 2.0, min_width)
        min_height = max(content_height * 0.5, 50.0)
        max_height = max(content_height * 2.0, min_height)
        return min_width, max_width, min_height, max_height

    def _content_width(self) -> float:
        return _estimated_node_total_width(self.node)

    def _content_height(self) -> float:
        return self.header_h + self.body_height

    @property
    def body_height(self) -> float:
        count = max(len(self._display_input_ports()), len(self._display_output_ports()), 2)
        ports_offset = 26.0 + (self.line_h if self._visible_runtime_payload_badges() else 0.0)
        return ports_offset + count * self.line_h + 12.0

    @property
    def total_height(self) -> float:
        content_height = self.header_h + self.body_height
        stored_size = get_graph_node_layout_size(self.node)
        if stored_size is None:
            return content_height
        _, _, min_height, max_height = self._size_bounds()
        return min(max(float(stored_size[1]), min_height), max_height)

    @property
    def width(self) -> float:
        content_width = self._content_width()
        stored_size = get_graph_node_layout_size(self.node)
        if stored_size is None:
            return content_width
        min_width, max_width, _, _ = self._size_bounds()
        return min(max(float(stored_size[0]), min_width), max_width)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.width, self.total_height)

    def _ports_top(self) -> float:
        y = self.header_h + 26.0
        if self._visible_runtime_payload_badges():
            y += self.line_h
        return y

    def _display_ports(self, *, is_output: bool) -> list[dict[str, Any]]:
        return _build_display_port_entries(self.node, is_output=is_output)

    def _display_input_ports(self) -> list[dict[str, Any]]:
        return self._display_ports(is_output=False)

    def _display_output_ports(self) -> list[dict[str, Any]]:
        return self._display_ports(is_output=True)

    def _find_display_port(self, port_key: str, *, is_output: bool) -> tuple[int, dict[str, Any] | None]:
        normalized_key = str(port_key or "").strip()
        display_ports = self._display_output_ports() if is_output else self._display_input_ports()
        fallback_index = 0
        for idx, port_info in enumerate(display_ports):
            match_keys = {str(item or "").strip() for item in (port_info.get("match_keys") or set()) if str(item or "").strip()}
            if normalized_key and normalized_key in match_keys:
                return idx, port_info
            if normalized_key and normalized_key == str(port_info.get("key") or "").strip():
                return idx, port_info
            if idx == 0:
                fallback_index = idx
        if display_ports:
            return fallback_index, display_ports[fallback_index]
        return 0, None

    def port_anchor(self, port_key: str, *, is_output: bool) -> QPointF:
        port_index, _port_info = self._find_display_port(port_key, is_output=is_output)
        y = self._ports_top() + port_index * self.line_h + (self.line_h * 0.5)
        x = self.boundingRect().right() - 10.0 if is_output else 10.0
        return QPointF(x, y)

    def _is_method_node(self) -> bool:
        return str(getattr(self.node.role, "value", self.node.role) or "") == GraphNodeRole.METHOD.value

    def settings_button_rect(self) -> QRectF:
        if not self._is_method_node() or self.is_locked():
            return QRectF()
        return QRectF(self.boundingRect().right() - 30.0, 5.0, 18.0, 18.0)

    def resize_handle_rect(self) -> QRectF:
        if self.is_locked():
            return QRectF()
        return QRectF(
            max(self.boundingRect().right() - self.resize_handle_size - 8.0, 8.0),
            max(self.boundingRect().bottom() - self.resize_handle_size - 8.0, 8.0),
            self.resize_handle_size,
            self.resize_handle_size,
        )

    def hit_test_resize_handle(self, local_pos: QPointF) -> bool:
        rect = self.resize_handle_rect()
        return rect.isValid() and rect.contains(local_pos)

    def set_size(self, width: float, height: float) -> None:
        min_width, max_width, min_height, max_height = self._size_bounds()
        normalized_width = min(max(float(width), min_width), max_width)
        normalized_height = min(max(float(height), min_height), max_height)
        stored_size = get_graph_node_layout_size(self.node)
        if stored_size is not None and (
            float(stored_size[0]) == normalized_width and float(stored_size[1]) == normalized_height
        ):
            return
        self.prepareGeometryChange()
        set_graph_node_layout_size(self.node, (normalized_width, normalized_height))
        self._refresh_tooltip()
        self.update()

    def hit_test_settings_button(self, local_pos: QPointF) -> bool:
        rect = self.settings_button_rect()
        return rect.isValid() and rect.contains(local_pos)

    def hit_test_port(self, local_pos: QPointF) -> dict[str, Any] | None:
        for direction, is_output, ports in (
            ("input", False, self._display_input_ports()),
            ("output", True, self._display_output_ports()),
        ):
            for port in ports:
                port_key = str(port.get("key") or "")
                center = self.port_anchor(port_key, is_output=is_output)
                dx = float(local_pos.x() - center.x())
                dy = float(local_pos.y() - center.y())
                if (dx * dx + dy * dy) <= (self.port_hit_radius * self.port_hit_radius):
                    return dict(port)
        return None

    def set_runtime_entry(self, entry: Optional[Dict[str, object]]) -> None:
        old_badges = bool(self._visible_runtime_payload_badges())
        self._runtime_entry = dict(entry or {})
        if old_badges != bool(self._visible_runtime_payload_badges()):
            self.prepareGeometryChange()
        self._refresh_tooltip()
        self.update()

    def set_validation_entry(self, entry: Optional[Dict[str, object]]) -> None:
        self._validation_entry = dict(entry or {})
        self._refresh_tooltip()
        self.update()

    def _refresh_tooltip(self) -> None:
        locked = self.is_locked()
        summary = str(
            self._runtime_entry.get("runtime_summary")
            or self._runtime_entry.get("summary")
            or ""
        ).strip()
        kind = str(self._runtime_entry.get("kind") or "").strip()
        state = str(self._runtime_entry.get("runtime_state") or "").strip()
        reason = str(self._runtime_entry.get("state_reason") or "").strip()
        if summary:
            tooltip = f"{kind}: {summary}" if kind else summary
            if state:
                tooltip = f"{state} | {tooltip}"
            if reason:
                tooltip += f"\n{reason}"
            issues = list(self._validation_entry.get("issues") or [])
            warnings = list(self._validation_entry.get("warnings") or [])
            notes = list(self._validation_entry.get("notes") or [])
            if issues:
                tooltip += "\n\n" + _tr("Проблемы:") + "\n- " + "\n- ".join(str(item) for item in issues[:4])
            if warnings:
                tooltip += "\n\n" + _tr("Предупреждения:") + "\n- " + "\n- ".join(str(item) for item in warnings[:4])
            if notes:
                tooltip += "\n\n" + _tr("Заметки:") + "\n- " + "\n- ".join(str(item) for item in notes[:4])
            if locked:
                tooltip = _tr("ЗАБЛОКИРОВАНО\n") + tooltip
            self.setToolTip(tooltip)
        elif bool(self._runtime_entry.get("inactive_runtime")):
            tooltip = _tr("Этот узел не участвовал в последнем выполнении расширенного потока методов.")
            if locked:
                tooltip = _tr("ЗАБЛОКИРОВАНО\n") + tooltip
            self.setToolTip(tooltip)
        elif self._validation_entry:
            issues = list(self._validation_entry.get("issues") or [])
            warnings = list(self._validation_entry.get("warnings") or [])
            notes = list(self._validation_entry.get("notes") or [])
            tooltip_lines = []
            if locked:
                tooltip_lines.extend(
                    [
                        _tr("ЗАБЛОКИРОВАНО"),
                        _tr("Этот узел защищён от перемещения, соединения, настроек и удаления до разблокировки."),
                        "",
                    ]
                )
            if issues:
                tooltip_lines.append(_tr("Проблемы:"))
                tooltip_lines.extend(_tr("- {item}").format(item=item) for item in issues[:5])
            if warnings:
                if tooltip_lines:
                    tooltip_lines.append("")
                tooltip_lines.append(_tr("Предупреждения:"))
                tooltip_lines.extend(_tr("- {item}").format(item=item) for item in warnings[:5])
            if notes:
                if tooltip_lines:
                    tooltip_lines.append("")
                tooltip_lines.append(_tr("Заметки:"))
                tooltip_lines.extend(_tr("- {item}").format(item=item) for item in notes[:5])
            self.setToolTip("\n".join(tooltip_lines))
        elif locked:
            self.setToolTip(
                _tr("Этот узел заблокирован.\n\nПока он не разблокирован, перемещение, соединение, настройки и удаление недоступны.")
            )
        else:
            self.setToolTip("")

    def set_port_highlight(self, port_key: str, direction: str, mode: str) -> None:
        normalized_key = str(port_key or "").strip()
        normalized_direction = str(direction or "").strip()
        normalized_mode = str(mode or "").strip()
        if not normalized_key or not normalized_direction:
            return
        self._port_highlights[(normalized_direction, normalized_key)] = normalized_mode
        self.update()

    def clear_port_highlights(self) -> None:
        if not self._port_highlights:
            return
        self._port_highlights = {}
        self.update()

    def _runtime_payload_badges(self) -> list[str]:
        return [payload_kind_badge(kind) for kind in collect_runtime_payload_kinds(self._runtime_entry)]

    def _visible_runtime_payload_badges(self) -> list[str]:
        if not bool(getattr(self._view_owner, "_show_runtime_badges", True)):
            return []
        return self._runtime_payload_badges()

    def _port_highlight_mode(self, *, direction: str, port_key: str) -> str:
        return str(self._port_highlights.get((str(direction or ""), str(port_key or ""))) or "")

    def _display_port_highlight_mode(self, *, direction: str, port_info: dict[str, Any]) -> str:
        normalized_direction = str(direction or "")
        keys = [
            str(item or "").strip()
            for item in (port_info.get("match_keys") or {port_info.get("key")})
            if str(item or "").strip()
        ]
        for key in keys:
            mode = self._port_highlight_mode(direction=normalized_direction, port_key=key)
            if mode:
                return mode
        return ""

    def _missing_required_inputs(self) -> set[str]:
        return {
            str(item)
            for item in (self._validation_entry.get("missing_input_keys") or [])
            if str(item).strip()
        }

    def itemChange(self, change, value):
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
            and self.scene() is not None
            and isinstance(value, QPointF)
        ):
            scene_rect = self.scene().sceneRect()
            if scene_rect.isValid():
                bounds = self.boundingRect()
                min_x = scene_rect.left() + 8.0
                min_y = scene_rect.top() + 8.0
                max_x = scene_rect.right() - bounds.width() - 8.0
                max_y = scene_rect.bottom() - bounds.height() - 8.0
                clamped_x = min(max(float(value.x()), min_x), max_x)
                clamped_y = min(max(float(value.y()), min_y), max_y)
                if bool(getattr(self._view_owner, "_snap_to_grid", False)):
                    grid = max(int(getattr(self._view_owner, "_grid_size", 20) or 20), 8)
                    clamped_x = round(clamped_x / grid) * grid
                    clamped_y = round(clamped_y / grid) * grid
                    clamped_x = min(max(float(clamped_x), min_x), max_x)
                    clamped_y = min(max(float(clamped_y), min_y), max_y)
                return QPointF(clamped_x, clamped_y)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            try:
                self._on_moved(self.node.id, value)
            except Exception as exc:
                logger.debug(
                    "method_graph_view: failed to propagate node move node_id=%s",
                    str(getattr(self.node, "id", "") or ""),
                    exc_info=exc,
                )
        try:
            return super().itemChange(change, value)
        except RuntimeError:
            logger.debug("method_graph_view: node itemChange ignored after C++ deletion")
            return value

    def paint(self, painter: QPainter, option, widget=None):
        rect = self.boundingRect()
        role = str(getattr(self.node.role, "value", self.node.role) or "")
        accent = _ROLE_COLORS.get(role, QColor(90, 120, 160))
        header_color = QColor(accent)
        body_color = QColor(24, 31, 40)
        border_color = QColor(80, 110, 145)
        issue_count = len(list(self._validation_entry.get("issues") or []))
        warning_count = len(list(self._validation_entry.get("warnings") or []))
        note_count = len(list(self._validation_entry.get("notes") or []))
        runtime_role = str(self._runtime_entry.get("trace_role") or "")
        inactive_runtime = bool(self._runtime_entry.get("inactive_runtime"))
        if runtime_role == "method":
            border_color = QColor(80, 188, 126)
        elif runtime_role == "control":
            border_color = QColor(214, 170, 86)
        elif runtime_role == "source":
            border_color = QColor(100, 170, 255)
        elif runtime_role == "sink":
            border_color = QColor(206, 115, 140)
        elif runtime_role == "utility":
            border_color = QColor(152, 152, 174)
        if inactive_runtime:
            header_color = QColor(60, 68, 78)
            body_color = QColor(21, 25, 31)
            border_color = QColor(90, 98, 112)
        if self.is_locked():
            header_color = QColor(72, 77, 86)
            body_color = QColor(26, 31, 38)
            border_color = QColor(196, 164, 88)
        if not bool(getattr(self.node, "enabled", True)):
            header_color = QColor(56, 62, 70)
            body_color = QColor(20, 24, 30)
            border_color = QColor(116, 124, 138)
        if issue_count:
            border_color = QColor(230, 101, 101)
        elif warning_count:
            border_color = QColor(224, 174, 88)
        elif note_count:
            border_color = QColor(102, 171, 220)
        if self.isSelected():
            border_color = QColor(255, 213, 102)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(body_color))
        painter.drawRoundedRect(rect, 10, 10)

        painter.setBrush(QBrush(header_color))
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), self.header_h), 10, 10)
        painter.fillRect(QRectF(0.0, self.header_h - 10.0, rect.width(), 10.0), header_color)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_color, 1.6))
        painter.drawRoundedRect(rect, 10, 10)

        title_pen = QColor(245, 248, 252) if bool(getattr(self.node, "enabled", True)) else QColor(200, 208, 220)
        body_pen = QColor(195, 205, 218) if bool(getattr(self.node, "enabled", True)) else QColor(148, 158, 171)
        sub_pen = QColor(150, 160, 176) if bool(getattr(self.node, "enabled", True)) else QColor(125, 132, 144)

        painter.setPen(title_pen)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(
            QRectF(12.0, 4.0, rect.width() - (52.0 if self._is_method_node() else 24.0), 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(self.node.title or self.node.node_type),
        )

        font.setBold(False)
        font.setPointSize(max(font.pointSize() - 1, 8))
        painter.setFont(font)
        painter.setPen(sub_pen)
        painter.drawText(
            QRectF(12.0, self.header_h + 6.0, rect.width() - (52.0 if self._is_method_node() else 24.0), 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(self.node.node_type or ""),
        )

        if self._is_method_node():
            settings_rect = self.settings_button_rect()
            if settings_rect.isValid():
                painter.setPen(QPen(QColor(214, 224, 236), 1.0))
                painter.setBrush(QBrush(QColor(12, 18, 24, 165 if self.isSelected() else 140)))
                painter.drawRoundedRect(settings_rect, 5, 5)
                painter.setBrush(QBrush(QColor(214, 224, 236)))
                painter.setPen(Qt.PenStyle.NoPen)
                slider_y_offsets = (5.0, 9.0, 13.0)
                slider_knobs = (7.0, 11.0, 9.0)
                for y_offset, knob_x in zip(slider_y_offsets, slider_knobs):
                    y_pos = settings_rect.top() + y_offset
                    painter.drawRoundedRect(QRectF(settings_rect.left() + 4.0, y_pos, 10.0, 1.4), 0.7, 0.7)
                    painter.drawEllipse(QPointF(settings_rect.left() + knob_x, y_pos + 0.7), 1.6, 1.6)
                painter.setFont(font)

        if self.is_locked():
            locked_rect = QRectF(rect.width() - 168.0, 6.0, 62.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(12, 18, 24, 210)))
            painter.drawRoundedRect(locked_rect, 9, 9)
            painter.setPen(QColor(245, 248, 252))
            locked_font = painter.font()
            locked_font.setBold(True)
            locked_font.setPointSize(max(locked_font.pointSize() - 1, 8))
            painter.setFont(locked_font)
            painter.drawText(locked_rect, Qt.AlignmentFlag.AlignCenter, _tr("ЗАБЛОКИРОВАНО"))
            painter.setFont(font)

        runtime_badge = str(self._runtime_entry.get("runtime_badge") or "").strip()
        if bool(getattr(self._view_owner, "_show_runtime_badges", True)) and runtime_badge:
            badge_rect = QRectF(rect.width() - 84.0, 6.0, 72.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(12, 18, 24, 210)))
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setPen(QColor(245, 248, 252))
            badge_font = painter.font()
            badge_font.setBold(True)
            badge_font.setPointSize(max(badge_font.pointSize() - 1, 8))
            painter.setFont(badge_font)
            painter.drawText(
                badge_rect,
                Qt.AlignmentFlag.AlignCenter,
                runtime_badge,
            )
            painter.setFont(font)

        if not bool(getattr(self.node, "enabled", True)):
            disabled_rect = QRectF(rect.width() - (246.0 if self.is_locked() else 168.0), 6.0, 74.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(12, 18, 24, 210)))
            painter.drawRoundedRect(disabled_rect, 9, 9)
            painter.setPen(QColor(220, 226, 236))
            disabled_font = painter.font()
            disabled_font.setBold(True)
            disabled_font.setPointSize(max(disabled_font.pointSize() - 1, 8))
            painter.setFont(disabled_font)
            painter.drawText(disabled_rect, Qt.AlignmentFlag.AlignCenter, "DISABLED")
            painter.setFont(font)

        if bool(getattr(self._view_owner, "_show_validation_badges", True)) and (issue_count or warning_count or note_count):
            if issue_count:
                badge_text = f"E{issue_count}"
                badge_color = QColor(230, 101, 101)
            elif warning_count:
                badge_text = f"W{warning_count}"
                badge_color = QColor(224, 174, 88)
            else:
                badge_text = f"N{note_count}"
                badge_color = QColor(102, 171, 220)
            badge_rect = QRectF(12.0, 6.0, 34.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(badge_color))
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setPen(QColor(14, 19, 25))
            badge_font = painter.font()
            badge_font.setBold(True)
            badge_font.setPointSize(max(badge_font.pointSize() - 1, 8))
            painter.setFont(badge_font)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
            painter.setFont(font)

        chip_labels = self._visible_runtime_payload_badges()
        y = self._ports_top()
        if chip_labels:
            chip_x = 12.0
            chip_y = self.header_h + 24.0
            chip_font = painter.font()
            chip_font.setBold(True)
            chip_font.setPointSize(max(chip_font.pointSize() - 1, 8))
            painter.setFont(chip_font)
            for badge in chip_labels:
                kind = next(
                    (
                        item
                        for item in collect_runtime_payload_kinds(self._runtime_entry)
                        if payload_kind_badge(item) == badge
                    ),
                    "",
                )
                badge_rect = QRectF(chip_x, chip_y, 42.0, 16.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(payload_kind_color(kind)))
                painter.drawRoundedRect(badge_rect, 8, 8)
                painter.setPen(QColor(15, 20, 28))
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge)
                chip_x += 46.0
            painter.setFont(font)

        painter.setPen(body_pen)
        for idx, port in enumerate(self._display_input_ports()):
            painter.drawText(
                QRectF(22.0, y + idx * self.line_h, (rect.width() / 2.0) - 28.0, self.line_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                str(port.get("display_text") or ""),
            )
        for idx, port in enumerate(self._display_output_ports()):
            painter.drawText(
                QRectF((rect.width() / 2.0) + 6.0, y + idx * self.line_h, (rect.width() / 2.0) - 28.0, self.line_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                str(port.get("display_text") or ""),
            )

        for direction, is_output, ports in (
            ("input", False, self._display_input_ports()),
            ("output", True, self._display_output_ports()),
        ):
            for port in ports:
                port_key = str(port.get("key") or "")
                center = self.port_anchor(port_key, is_output=is_output)
                kind = str(port.get("kind") or "")
                color = payload_kind_color(kind, inactive=inactive_runtime or not bool(getattr(self.node, "enabled", True)))
                radius = self.port_radius
                highlight = self._display_port_highlight_mode(direction=direction, port_info=port)
                border = QColor(205, 214, 226)
                if highlight == "source":
                    radius += 2.0
                    border = QColor(255, 213, 102)
                elif highlight == "valid":
                    radius += 1.0
                    border = QColor(95, 214, 133)
                elif highlight == "warn":
                    radius += 1.0
                    border = QColor(255, 196, 94)
                elif highlight == "invalid":
                    radius += 1.0
                    border = QColor(235, 110, 110)
                elif highlight == "dim":
                    border = QColor(112, 120, 132)
                    color = QColor(86, 92, 102, 168)
                elif not is_output and port_key in self._missing_required_inputs():
                    border = QColor(230, 101, 101)
                    radius += 1.0
                if bool(port.get("optional", False)):
                    color = QColor(color.red(), color.green(), color.blue(), 175)
                painter.setPen(QPen(border, 1.4))
                painter.setBrush(QBrush(color))
                painter.drawEllipse(center, radius, radius)

        if not self.is_locked():
            handle_rect = self.resize_handle_rect()
            if handle_rect.isValid():
                painter.setPen(QPen(QColor(214, 224, 236), 1.0))
                painter.setBrush(QBrush(QColor(12, 18, 24, 160)))
                painter.drawRoundedRect(handle_rect, 4, 4)
                painter.setPen(QPen(QColor(214, 224, 236, 220), 1.0))
                painter.drawLine(
                    handle_rect.right() - 8.0,
                    handle_rect.bottom() - 3.0,
                    handle_rect.right() - 3.0,
                    handle_rect.bottom() - 8.0,
                )
                painter.drawLine(
                    handle_rect.right() - 12.0,
                    handle_rect.bottom() - 3.0,
                    handle_rect.right() - 3.0,
                    handle_rect.bottom() - 12.0,
                )


class _EdgeItem(QGraphicsPathItem):
    def __init__(self, source_item: _NodeItem, target_item: _NodeItem, edge: GraphEdgeSpec):
        super().__init__()
        self.source_item = source_item
        self.target_item = target_item
        self.edge = edge
        self._runtime_entry: Dict[str, object] = {}
        self.setZValue(-5.0)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setPen(QPen(QColor(118, 164, 255), 2.0))
        self.refresh_path()

    def set_runtime_entry(self, entry: Optional[Dict[str, object]]) -> None:
        self._runtime_entry = dict(entry or {})
        summary = str(self._runtime_entry.get("summary") or "").strip()
        kind = str(self._runtime_entry.get("kind") or "").strip()
        state = str(self._runtime_entry.get("state") or "").strip()
        reason = str(self._runtime_entry.get("reason") or "").strip()
        if summary:
            tooltip = f"{payload_kind_badge(kind)}: {summary}" if kind else summary
            if state:
                tooltip = f"{state}: {tooltip}"
            if reason:
                tooltip += f"\n{reason}"
            self.setToolTip(tooltip)
        elif bool(self._runtime_entry.get("inactive_runtime")):
            self.setToolTip(_tr("Эта ветка была неактивна в последнем выполнении расширенного потока методов."))
        else:
            self.setToolTip("")
        self.update()

    def refresh_path(self) -> None:
        src = self.source_item.mapToScene(
            self.source_item.port_anchor(str(self.edge.source_port_key or ""), is_output=True)
        )
        dst = self.target_item.mapToScene(
            self.target_item.port_anchor(str(self.edge.target_port_key or ""), is_output=False)
        )
        dx = max((dst.x() - src.x()) * 0.5, 40.0)
        path = QPainterPath(src)
        path.cubicTo(
            QPointF(src.x() + dx, src.y()),
            QPointF(dst.x() - dx, dst.y()),
            dst,
        )
        self.setPath(path)

    def paint(self, painter: QPainter, option, widget=None):
        runtime_kind = str(self._runtime_entry.get("kind") or "")
        inactive_runtime = bool(self._runtime_entry.get("inactive_runtime"))
        state = str(self._runtime_entry.get("state") or "").strip()
        is_active = bool(self._runtime_entry.get("active", not inactive_runtime))
        user_disabled = (not bool(getattr(self.source_item.node, "enabled", True))) or (not bool(getattr(self.target_item.node, "enabled", True)))
        color = payload_kind_color(runtime_kind, inactive=inactive_runtime or not is_active or user_disabled)
        pen_width = 2.6 if runtime_kind and is_active and not user_disabled else 1.6
        if state == "merged":
            pen_width = 3.0 if is_active else 1.8
        elif state == "fallback":
            pen_width = 2.8 if is_active else 1.8
        pen_style = edge_state_pen_style(state) if state else (Qt.PenStyle.DashLine if inactive_runtime or user_disabled else Qt.PenStyle.SolidLine)
        if self.isSelected():
            color = QColor(255, 213, 102)
            pen_width = 3.0
            pen_style = Qt.PenStyle.SolidLine
        self.setPen(QPen(color, pen_width, pen_style))
        super().paint(painter, option, widget)
        view_owner = getattr(self.source_item, "_view_owner", None)
        show_edge_labels = bool(getattr(view_owner, "_show_edge_labels", True))
        show_runtime_badges = bool(getattr(view_owner, "_show_runtime_badges", True))
        label = ""
        if show_runtime_badges and runtime_kind:
            label = payload_kind_badge(runtime_kind)
        elif show_runtime_badges and inactive_runtime:
            label = "IDLE"
        semantic_label = edge_semantic_label(self.edge, self.source_item.node, self.target_item.node) if show_edge_labels else ""
        if not label and not semantic_label:
            return
        midpoint = self.path().pointAtPercent(0.5)
        state_badge = edge_state_badge(state) if show_runtime_badges else ""
        painter.setPen(Qt.PenStyle.NoPen)
        font = painter.font()
        font.setBold(True)
        font.setPointSize(max(font.pointSize() - 1, 8))
        painter.setFont(font)
        text_parts = []
        if semantic_label:
            text_parts.append(semantic_label)
        if label:
            text_parts.append(label)
        text = ":".join(text_parts) if text_parts else ""
        if state_badge:
            text = f"{text}/{state_badge}" if text else state_badge
        if not text:
            return
        badge_width = max(40.0, float(painter.fontMetrics().horizontalAdvance(text) + 16))
        badge_rect = QRectF(midpoint.x() - badge_width / 2.0, midpoint.y() - 9.0, badge_width, 18.0)
        painter.setBrush(QBrush(QColor(14, 19, 25, 220)))
        painter.drawRoundedRect(badge_rect, 9, 9)
        painter.setPen(QColor(245, 248, 252) if is_active else QColor(196, 203, 214))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, text)


class _DragEdgeItem(QGraphicsPathItem):
    def __init__(self):
        super().__init__()
        self.setZValue(40.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._color = QColor(118, 164, 255)
        self._start_is_output = True
        self._update_pen()

    def _update_pen(self) -> None:
        self.setPen(QPen(self._color, 2.2, Qt.PenStyle.DashLine))

    def set_preview(self, start: QPointF, end: QPointF, *, start_is_output: bool, color: QColor) -> None:
        self._color = QColor(color)
        self._start_is_output = bool(start_is_output)
        self._update_pen()
        dx = max(abs(end.x() - start.x()) * 0.5, 40.0)
        start_dx = dx if self._start_is_output else -dx
        end_dx = -dx if self._start_is_output else dx
        path = QPainterPath(start)
        path.cubicTo(
            QPointF(start.x() + start_dx, start.y()),
            QPointF(end.x() + end_dx, end.y()),
            end,
        )
        self.setPath(path)


class CVMethodGraphViewWidget(QWidget):
    changed = Signal()
    selectionChanged = Signal(str)
    nodeMoveCommitted = Signal(object)
    nodeResizeCommitted = Signal(object)
    commentFrameMoveCommitted = Signal(object)
    commentFrameResizeCommitted = Signal(object)
    nodeSettingsRequested = Signal(str)
    connectionRequested = Signal(str, str, str, str)
    connectionDetachRequested = Signal(str)
    connectionReconnectRequested = Signal(str, str, str, str, str)
    nodeContextMenuRequested = Signal(str, object)
    edgeContextMenuRequested = Signal(str, object)
    commentFrameContextMenuRequested = Signal(str, object)
    canvasContextMenuRequested = Signal(object)
    canvasQuickAddRequested = Signal(object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._controller = parent
        self._graph_spec = GraphSpec()
        self._comment_frame_items: Dict[str, _CommentFrameItem] = {}
        self._node_items: Dict[str, _NodeItem] = {}
        self._edge_items: list[_EdgeItem] = []
        self._runtime_trace_map: Dict[str, Dict[str, object]] = {}
        self._runtime_edge_map: Dict[str, Dict[str, object]] = {}
        self._validation_node_map: Dict[str, Dict[str, object]] = {}
        self._has_runtime_snapshot = False
        self._updating_scene = False
        self._drag_connection: Dict[str, object] | None = None
        self._drag_edge_item: _DragEdgeItem | None = None
        self._drag_hover_tooltip: str = ""
        self._move_tracking: Dict[str, tuple[str, tuple[float, float]]] | None = None
        self._resize_node_drag: Dict[str, object] | None = None
        self._resize_frame_drag: Dict[str, object] | None = None
        self._workspace_width = int(_DEFAULT_WORKSPACE_WIDTH)
        self._workspace_height = int(_DEFAULT_WORKSPACE_HEIGHT)
        self._snap_to_grid = False
        self._grid_size = 20
        self._show_minimap = True
        self._minimap_width = 220
        self._minimap_height = 150
        self._show_edge_labels = True
        self._show_runtime_badges = True
        self._show_validation_badges = True
        self._auto_layout_horizontal_spacing = 280
        self._auto_layout_vertical_spacing = 180

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.scene = QGraphicsScene(self)
        self.scene.selectionChanged.connect(self._on_selection_changed)
        self.view = _GraphView(self.scene, self)
        root.addWidget(self.view)
        self.minimap = _MiniMapView(self.scene, self.view, self)
        self.minimap.setFixedSize(self._minimap_width, self._minimap_height)
        self.minimap.raise_()

    def _workspace_rect(self) -> QRectF:
        max_right = _WORKSPACE_LEFT + float(self._workspace_width)
        max_bottom = _WORKSPACE_TOP + float(self._workspace_height)
        for frame in get_comment_frames(self._graph_spec):
            x = float(getattr(frame, "position", (0.0, 0.0))[0])
            y = float(getattr(frame, "position", (0.0, 0.0))[1])
            width = max(float(getattr(frame, "size", (360.0, 220.0))[0]), 220.0)
            height = max(float(getattr(frame, "size", (360.0, 220.0))[1]), 140.0)
            max_right = max(max_right, x + width + _WORKSPACE_PADDING)
            max_bottom = max(max_bottom, y + height + _WORKSPACE_PADDING)
        for node in (self._graph_spec.nodes or []):
            x = float(getattr(node, "position", (0.0, 0.0))[0])
            y = float(getattr(node, "position", (0.0, 0.0))[1])
            max_right = max(max_right, x + _estimated_node_total_width(node) + _WORKSPACE_PADDING)
            max_bottom = max(max_bottom, y + _estimated_node_total_height(node) + _WORKSPACE_PADDING)
        return QRectF(_WORKSPACE_LEFT, _WORKSPACE_TOP, max_right - _WORKSPACE_LEFT, max_bottom - _WORKSPACE_TOP)

    def set_graph_spec(self, spec: GraphSpec) -> None:
        self._graph_spec = spec or GraphSpec()
        self._rebuild_scene()

    def get_graph_spec(self) -> GraphSpec:
        return self._graph_spec

    def set_workspace_preferences(self, width: int, height: int) -> None:
        self._workspace_width = max(640, min(int(width or _DEFAULT_WORKSPACE_WIDTH), 960))
        self._workspace_height = max(360, min(int(height or _DEFAULT_WORKSPACE_HEIGHT), 540))
        self.scene.setSceneRect(self._workspace_rect())
        self._refresh_edges()
        try:
            self.view.horizontalScrollBar().setValue(0)
            self.view.verticalScrollBar().setValue(0)
        except Exception as exc:
            logger.debug("method_graph_view: failed to reset workspace scrollbars after resize", exc_info=exc)

    def get_workspace_preferences(self) -> tuple[int, int]:
        return int(self._workspace_width), int(self._workspace_height)

    def apply_module_settings(self, settings) -> None:
        if settings is None:
            return
        self._workspace_width = max(640, min(int(getattr(settings, "workspace_width", _DEFAULT_WORKSPACE_WIDTH) or _DEFAULT_WORKSPACE_WIDTH), 960))
        self._workspace_height = max(360, min(int(getattr(settings, "workspace_height", _DEFAULT_WORKSPACE_HEIGHT) or _DEFAULT_WORKSPACE_HEIGHT), 540))
        self._snap_to_grid = bool(getattr(settings, "snap_to_grid", False))
        self._grid_size = max(8, min(int(getattr(settings, "grid_size", 20) or 20), 80))
        self._show_minimap = bool(getattr(settings, "show_minimap", True))
        self._minimap_width = max(160, min(int(getattr(settings, "minimap_width", 220) or 220), 360))
        self._minimap_height = max(100, min(int(getattr(settings, "minimap_height", 150) or 150), 260))
        self._show_edge_labels = bool(getattr(settings, "show_edge_labels", True))
        self._show_runtime_badges = bool(getattr(settings, "show_runtime_badges", True))
        self._show_validation_badges = bool(getattr(settings, "show_validation_badges", True))
        self._auto_layout_horizontal_spacing = max(180, min(int(getattr(settings, "auto_layout_horizontal_spacing", 280) or 280), 520))
        self._auto_layout_vertical_spacing = max(120, min(int(getattr(settings, "auto_layout_vertical_spacing", 180) or 180), 360))
        self.minimap.setFixedSize(self._minimap_width, self._minimap_height)
        self.minimap.setVisible(self._show_minimap)
        self._rebuild_scene()
        self._layout_minimap()
        self.view.viewport().update()

    def get_module_settings(self) -> dict[str, object]:
        return {
            "workspace_width": int(self._workspace_width),
            "workspace_height": int(self._workspace_height),
            "snap_to_grid": bool(self._snap_to_grid),
            "grid_size": int(self._grid_size),
            "show_minimap": bool(self._show_minimap),
            "minimap_width": int(self._minimap_width),
            "minimap_height": int(self._minimap_height),
            "show_edge_labels": bool(self._show_edge_labels),
            "show_runtime_badges": bool(self._show_runtime_badges),
            "show_validation_badges": bool(self._show_validation_badges),
            "auto_layout_horizontal_spacing": int(self._auto_layout_horizontal_spacing),
            "auto_layout_vertical_spacing": int(self._auto_layout_vertical_spacing),
        }

    def set_runtime_trace(self, trace, edge_payloads=None) -> None:
        trace_map: Dict[str, Dict[str, object]] = {}
        for entry in (trace or []):
            if not isinstance(entry, dict):
                continue
            node_id = str(entry.get("id") or "").strip()
            if not node_id:
                continue
            trace_map[node_id] = dict(entry)
        self._runtime_trace_map = trace_map
        edge_map: Dict[str, Dict[str, object]] = {}
        for entry in (edge_payloads or []):
            if not isinstance(entry, dict):
                continue
            edge_id = str(entry.get("id") or "").strip()
            if not edge_id:
                continue
            edge_map[edge_id] = dict(entry)
        self._runtime_edge_map = edge_map
        self._has_runtime_snapshot = bool(self._runtime_trace_map or self._runtime_edge_map)
        self._apply_runtime_trace()

    def set_validation_report(self, report) -> None:
        node_reports = dict(getattr(report, "node_reports", {}) or {})
        validation_map: Dict[str, Dict[str, object]] = {}
        for node in (self._graph_spec.nodes or []):
            entry = node_reports.get(str(node.id or ""))
            if entry is None:
                continue
            missing_input_keys = [
                str(getattr(port, "key", "") or "")
                for port in (node.inputs or ())
                if not bool(getattr(port, "optional", False))
                and not any(
                    str(edge.target_node_id or "") == str(node.id or "")
                    and str(edge.target_port_key or "") == str(getattr(port, "key", "") or "")
                    and bool(getattr(edge, "enabled", True))
                    for edge in (self._graph_spec.edges or [])
                )
            ]
            validation_map[str(node.id or "")] = {
                "issues": list(getattr(entry, "issues", []) or []),
                "warnings": list(getattr(entry, "warnings", []) or []),
                "notes": list(getattr(entry, "notes", []) or []),
                "missing_input_keys": missing_input_keys,
                "available_inputs": sorted(
                    str(item) for item in (getattr(entry, "available_inputs", set()) or set())
                ),
                "required_inputs": sorted(
                    str(item) for item in (getattr(entry, "required_inputs", set()) or set())
                ),
                "optional_inputs": sorted(
                    str(item) for item in (getattr(entry, "optional_inputs", set()) or set())
                ),
                "outputs": sorted(
                    str(item) for item in (getattr(entry, "outputs", set()) or set())
                ),
                "stale_inputs": sorted(
                    str(item) for item in (getattr(entry, "stale_inputs", set()) or set())
                ),
                "invalidates": sorted(
                    str(item) for item in (getattr(entry, "invalidates", set()) or set())
                ),
                "adapter_suggestions": list(
                    getattr(entry, "adapter_suggestions", []) or []
                ),
            }
        self._validation_node_map = validation_map
        self._apply_validation_report()

    def auto_layout(self) -> None:
        spec = self._graph_spec
        plan = compile_graph_spec(spec)
        nodes_by_id = {node.id: node for node in (spec.nodes or [])}
        x = max(_WORKSPACE_LEFT + 40.0, float(self._grid_size if self._snap_to_grid else 40))
        y = max(_WORKSPACE_TOP + 40.0, float(self._grid_size if self._snap_to_grid else 40))
        column = 0
        for node_id in plan.ordered_node_ids:
            node = nodes_by_id.get(node_id)
            if node is None:
                continue
            node.position = (x + column * float(self._auto_layout_horizontal_spacing), y)
            column += 1
            if column >= 3:
                column = 0
                y += float(self._auto_layout_vertical_spacing)
        self._rebuild_scene()
        self.changed.emit()

    def fit_to_graph(self) -> None:
        bounds = self.scene.itemsBoundingRect()
        if not bounds.isValid():
            return
        self.view.fitInView(bounds.adjusted(-80.0, -80.0, 80.0, 80.0), Qt.AspectRatioMode.KeepAspectRatio)
        self._update_minimap()

    def _safe_selected_items(self) -> list[QGraphicsItem]:
        try:
            return list(self.scene.selectedItems())
        except RuntimeError:
            logger.debug("method_graph_view: selectedItems() hit deleted graphics item during scene update")
            return []

    def get_selected_node_ids(self) -> list[str]:
        return [
            str(item.node.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _NodeItem)
        ]

    def get_selected_edge_ids(self) -> list[str]:
        return [
            str(item.edge.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _EdgeItem)
        ]

    def get_selected_comment_frame_ids(self) -> list[str]:
        return [
            str(item.frame.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _CommentFrameItem)
        ]

    def get_selected_nodes(self) -> list[GraphNodeSpec]:
        node_ids = set(self.get_selected_node_ids())
        return [
            node
            for node in (self._graph_spec.nodes or [])
            if str(node.id or "") in node_ids
        ]

    def get_selected_edges(self) -> list[GraphEdgeSpec]:
        edge_ids = set(self.get_selected_edge_ids())
        return [
            edge
            for edge in (self._graph_spec.edges or [])
            if str(edge.id or "") in edge_ids
        ]

    def get_selected_comment_frames(self) -> list[CommentFrameSpec]:
        frame_ids = set(self.get_selected_comment_frame_ids())
        return [
            frame
            for frame in get_comment_frames(self._graph_spec)
            if str(frame.id or "") in frame_ids
        ]

    def get_selected_node(self) -> GraphNodeSpec | None:
        node_id = self.get_selected_node_id()
        if not node_id:
            return None
        for node in (self._graph_spec.nodes or []):
            if str(node.id or "") == node_id:
                return node
        return None

    def get_selected_edge(self) -> GraphEdgeSpec | None:
        edge_id = self.get_selected_edge_id()
        if not edge_id:
            return None
        for edge in (self._graph_spec.edges or []):
            if str(edge.id or "") == edge_id:
                return edge
        return None

    def get_selected_comment_frame(self) -> CommentFrameSpec | None:
        frame_id = self.get_selected_comment_frame_id()
        if not frame_id:
            return None
        for frame in get_comment_frames(self._graph_spec):
            if str(frame.id or "") == frame_id:
                return frame
        return None

    def get_selected_node_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _NodeItem):
                return str(item.node.id or "")
        return ""

    def get_selected_edge_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _EdgeItem):
                return str(item.edge.id or "")
        return ""

    def get_selected_comment_frame_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _CommentFrameItem):
                return str(item.frame.id or "")
        return ""

    def select_node(self, node_id: str) -> None:
        target_id = str(node_id or "").strip()
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item_id, item in self._node_items.items():
            item.setSelected(str(item_id or "") == target_id)
            if str(item_id or "") == target_id:
                self.view.centerOn(item)
        for edge_item in self._edge_items:
            edge_item.setSelected(False)

    def select_nodes(self, node_ids: list[str]) -> None:
        target_ids = {str(item or "").strip() for item in (node_ids or []) if str(item or "").strip()}
        focus_item = None
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item_id, item in self._node_items.items():
            selected = str(item_id or "") in target_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        for edge_item in self._edge_items:
            edge_item.setSelected(False)
        if focus_item is not None:
            self.view.centerOn(focus_item)

    def select_edge(self, edge_id: str) -> None:
        target_id = str(edge_id or "").strip()
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item in self._node_items.values():
            item.setSelected(False)
        for edge_item in self._edge_items:
            selected = str(edge_item.edge.id or "") == target_id
            edge_item.setSelected(selected)
            if selected:
                self.view.centerOn(edge_item)

    def select_comment_frame(self, frame_id: str) -> None:
        target_id = str(frame_id or "").strip()
        for item in self._node_items.values():
            item.setSelected(False)
        for edge_item in self._edge_items:
            edge_item.setSelected(False)
        for item_id, item in self._comment_frame_items.items():
            selected = str(item_id or "") == target_id
            item.setSelected(selected)
            if selected:
                self.view.centerOn(item)

    def select_items(
        self,
        *,
        node_ids: list[str] | None = None,
        edge_ids: list[str] | None = None,
        frame_ids: list[str] | None = None,
    ) -> None:
        target_node_ids = {
            str(item or "").strip()
            for item in (node_ids or [])
            if str(item or "").strip()
        }
        target_edge_ids = {
            str(item or "").strip()
            for item in (edge_ids or [])
            if str(item or "").strip()
        }
        target_frame_ids = {
            str(item or "").strip()
            for item in (frame_ids or [])
            if str(item or "").strip()
        }
        focus_item = None
        for item_id, item in self._node_items.items():
            selected = str(item_id or "") in target_node_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        for edge_item in self._edge_items:
            selected = str(edge_item.edge.id or "") in target_edge_ids
            edge_item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = edge_item
        for item_id, item in self._comment_frame_items.items():
            selected = str(item_id or "") in target_frame_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        if focus_item is not None:
            self.view.centerOn(focus_item)

    def _scene_pos_from_event(self, event) -> QPointF:
        try:
            if hasattr(event, "globalPos"):
                global_pos = event.globalPos()
                if global_pos is not None:
                    return self.view.mapToScene(self.view.mapFromGlobal(global_pos))
        except Exception as exc:
            logger.debug("method_graph_view: failed to map scene position from globalPos", exc_info=exc)
        try:
            if hasattr(event, "position"):
                return self.view.mapToScene(event.position().toPoint())
        except Exception as exc:
            logger.debug("method_graph_view: failed to map scene position from position()", exc_info=exc)
        try:
            if hasattr(event, "pos"):
                return self.view.mapToScene(event.pos())
        except Exception as exc:
            logger.debug("method_graph_view: failed to map scene position from pos()", exc_info=exc)
            return QPointF()
        return QPointF()

    def _find_comment_frame_resize_hit(self, scene_pos: QPointF) -> _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _CommentFrameItem):
                continue
            if item.is_locked():
                continue
            local_pos = item.mapFromScene(scene_pos)
            if item.hit_test_resize_handle(local_pos):
                return item
        return None

    def _find_node_resize_hit(self, scene_pos: QPointF) -> _NodeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _NodeItem):
                continue
            if item.is_locked():
                continue
            local_pos = item.mapFromScene(scene_pos)
            if item.hit_test_resize_handle(local_pos):
                return item
        return None

    def _find_port_hit(self, scene_pos: QPointF) -> tuple[_NodeItem, dict[str, Any]] | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _NodeItem):
                continue
            local_pos = item.mapFromScene(scene_pos)
            hit = item.hit_test_port(local_pos)
            if hit is not None:
                return item, hit
        return None

    def _find_node_item_at(self, scene_pos: QPointF) -> _NodeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _NodeItem):
                return item
        for item in self._node_items.values():
            local_pos = item.mapFromScene(scene_pos)
            if item.boundingRect().contains(local_pos):
                return item
        return None

    def _find_edge_item_at(self, scene_pos: QPointF) -> _EdgeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _EdgeItem):
                return item
        return None

    def _find_comment_frame_item_at(self, scene_pos: QPointF) -> _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _CommentFrameItem):
                return item
        return None

    @staticmethod
    def _describe_graph_item(item: object | None) -> str:
        if isinstance(item, _NodeItem):
            return f"node:{str(item.node.id or '')}:{str(item.node.title or '')}"
        if isinstance(item, _EdgeItem):
            return f"edge:{str(item.edge.id or '')}:{str(item.edge.source_node_id or '')}->{str(item.edge.target_node_id or '')}"
        if isinstance(item, _CommentFrameItem):
            return f"frame:{str(item.frame.id or '')}:{str(item.frame.title or '')}"
        return type(item).__name__ if item is not None else "None"

    @staticmethod
    def _port_info_from_model_port(port: object, *, direction: str, is_output: bool) -> dict[str, Any]:
        return {
            "direction": str(direction or ""),
            "is_output": bool(is_output),
            "key": str(getattr(port, "key", "") or ""),
            "kind": str(getattr(port, "kind", "") or ""),
            "optional": bool(getattr(port, "optional", False)),
        }

    @staticmethod
    def _drag_ports_compatible(start_port: dict[str, Any], target_port: dict[str, Any]) -> bool:
        if not start_port or not target_port:
            return False
        if str(start_port.get("kind") or "") != str(target_port.get("kind") or ""):
            return False
        return str(start_port.get("direction") or "") != str(target_port.get("direction") or "")

    def _resolve_drag_target_port(
        self,
        scene_pos: QPointF,
        start_port: dict[str, Any],
    ) -> tuple[_NodeItem | None, dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
        hovered_hit = self._find_port_hit(scene_pos)
        node_item = hovered_hit[0] if hovered_hit is not None else self._find_node_item_at(scene_pos)
        hovered_port = hovered_hit[1] if hovered_hit is not None and hovered_hit[0] is node_item else None
        if node_item is None:
            return None, None, None, []
        target_is_output = not bool(start_port.get("is_output", False))
        target_ports = node_item._display_output_ports() if target_is_output else node_item._display_input_ports()
        compatible_ports = [
            port_info
            for port_info in target_ports
            if self._drag_ports_compatible(start_port, port_info)
        ]
        exact_port = hovered_port if self._drag_ports_compatible(start_port, hovered_port or {}) else None
        selected_port = exact_port or (compatible_ports[0] if compatible_ports else None)
        return node_item, hovered_port, selected_port, target_ports

    def _find_graph_item_at(self, scene_pos: QPointF) -> _NodeItem | _EdgeItem | _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, (_NodeItem, _EdgeItem, _CommentFrameItem)):
                return item
        return None

    def _handle_inline_node_action_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_item_at(scene_pos)
        if not isinstance(item, _NodeItem):
            return False
        if not item.hit_test_settings_button(item.mapFromScene(scene_pos)):
            return False
        logger.debug(
            "inline settings click node=%s title=%s scene_pos=(%.1f, %.1f) global_pos=(%d, %d)",
            str(item.node.id or ""),
            str(item.node.title or ""),
            float(scene_pos.x()),
            float(scene_pos.y()),
            int(event.globalPosition().x()),
            int(event.globalPosition().y()),
        )
        self.scene.clearSelection()
        item.setSelected(True)
        self.nodeSettingsRequested.emit(str(item.node.id or ""))
        event.accept()
        return True

    def _begin_move_tracking_from_event(self, event) -> None:
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._drag_connection is not None
            or self._resize_frame_drag is not None
        ):
            self._move_tracking = None
            return
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_item_at(scene_pos)
        if item is None:
            item = self._find_comment_frame_item_at(scene_pos)
        if not isinstance(item, (_NodeItem, _CommentFrameItem)):
            self._move_tracking = None
            return
        tracked_items = [
            selected_item
            for selected_item in self._safe_selected_items()
            if isinstance(selected_item, (_NodeItem, _CommentFrameItem))
        ]
        if item not in tracked_items:
            tracked_items = [item]
        move_tracking: Dict[str, tuple[str, tuple[float, float]]] = {}
        for tracked_item in tracked_items:
            if isinstance(tracked_item, _NodeItem):
                move_tracking[f"node:{str(tracked_item.node.id or '')}"] = (
                    "node",
                    (
                        float(tracked_item.node.position[0]),
                        float(tracked_item.node.position[1]),
                    ),
                )
            elif isinstance(tracked_item, _CommentFrameItem):
                move_tracking[f"frame:{str(tracked_item.frame.id or '')}"] = (
                    "frame",
                    (
                        float(tracked_item.frame.position[0]),
                        float(tracked_item.frame.position[1]),
                    ),
                )
        self._move_tracking = move_tracking

    def _finish_move_tracking_from_event(self, event) -> None:
        del event
        if not self._move_tracking:
            self._move_tracking = None
            return
        changed_node_ids: list[str] = []
        changed_frame_ids: list[str] = []
        frame_by_id = {
            str(frame.id or ""): frame
            for frame in get_comment_frames(self._graph_spec)
        }
        for item_key, tracking_info in self._move_tracking.items():
            item_kind, before = tracking_info
            _, _, item_id = str(item_key or "").partition(":")
            if item_kind == "node":
                node = next(
                    (item for item in (self._graph_spec.nodes or []) if str(item.id or "") == item_id),
                    None,
                )
                if node is None:
                    continue
                after = (float(node.position[0]), float(node.position[1]))
                if after != before:
                    changed_node_ids.append(item_id)
            elif item_kind == "frame":
                frame = frame_by_id.get(item_id)
                if frame is None:
                    continue
                after = (float(frame.position[0]), float(frame.position[1]))
                if after != before:
                    changed_frame_ids.append(item_id)
        self._move_tracking = None
        if changed_node_ids:
            self.nodeMoveCommitted.emit(changed_node_ids)
        if changed_frame_ids:
            self.commentFrameMoveCommitted.emit(changed_frame_ids)
        if changed_node_ids or changed_frame_ids:
            self.changed.emit()

    def _connected_edges_for_port(self, node_id: str, port_key: str, *, is_output: bool) -> list[GraphEdgeSpec]:
        normalized_node_id = str(node_id or "").strip()
        normalized_port_key = str(port_key or "").strip()
        result: list[GraphEdgeSpec] = []
        for edge in (self._graph_spec.edges or []):
            if not bool(getattr(edge, "enabled", True)):
                continue
            if is_output:
                if (
                    str(edge.source_node_id or "") == normalized_node_id
                    and str(edge.source_port_key or "") == normalized_port_key
                ):
                    result.append(edge)
            else:
                if (
                    str(edge.target_node_id or "") == normalized_node_id
                    and str(edge.target_port_key or "") == normalized_port_key
                ):
                    result.append(edge)
        return result

    def _connected_edges_for_port_keys(
        self,
        node_id: str,
        port_keys: list[str] | set[str] | tuple[str, ...],
        *,
        is_output: bool,
    ) -> list[GraphEdgeSpec]:
        normalized_keys = {
            str(port_key or "").strip()
            for port_key in (port_keys or ())
            if str(port_key or "").strip()
        }
        if not normalized_keys:
            return []
        result: list[GraphEdgeSpec] = []
        seen_edge_ids: set[str] = set()
        for port_key in normalized_keys:
            for edge in self._connected_edges_for_port(node_id, port_key, is_output=is_output):
                edge_id = str(getattr(edge, "id", "") or "")
                if edge_id and edge_id in seen_edge_ids:
                    continue
                if edge_id:
                    seen_edge_ids.add(edge_id)
                result.append(edge)
        return result

    def _connected_edges_for_port_info(self, node_id: str, port_info: dict[str, Any]) -> list[GraphEdgeSpec]:
        return self._connected_edges_for_port_keys(
            node_id,
            list(port_info.get("match_keys") or [str(port_info.get("key") or "")]),
            is_output=bool(port_info.get("is_output", False)),
        )

    def _has_active_connection_drag(self) -> bool:
        return self._drag_connection is not None

    def has_active_interaction(self) -> bool:
        return bool(
            self._drag_connection is not None
            or self._resize_node_drag is not None
            or self._resize_frame_drag is not None
            or self._move_tracking
        )

    def _begin_node_resize_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or self._drag_connection is not None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_resize_hit(scene_pos)
        if item is None:
            return False
        self.scene.clearSelection()
        item.setSelected(True)
        self._resize_node_drag = {
            "node_id": str(item.node.id or ""),
            "item": item,
            "scene_start": QPointF(scene_pos),
            "start_size": (float(item.width), float(item.total_height)),
        }
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _apply_node_resize(self, scene_pos: QPointF) -> bool:
        if not self._resize_node_drag:
            return False
        item = self._resize_node_drag.get("item")
        if not isinstance(item, _NodeItem):
            return False
        scene_start = self._resize_node_drag.get("scene_start")
        start_size = self._resize_node_drag.get("start_size") or (item.width, item.total_height)
        if not isinstance(scene_start, QPointF):
            scene_start = QPointF()
        delta = scene_pos - scene_start
        width = float(start_size[0]) + float(delta.x())
        height = float(start_size[1]) + float(delta.y())
        min_width, max_width, min_height, max_height = item._size_bounds()
        scene_rect = self.scene.sceneRect()
        if scene_rect.isValid():
            node_pos = item.pos()
            max_width = min(max_width, max(scene_rect.right() - float(node_pos.x()) - 8.0, min_width))
            max_height = min(max_height, max(scene_rect.bottom() - float(node_pos.y()) - 8.0, min_height))
        width = min(max(width, min_width), max_width)
        height = min(max(height, min_height), max_height)
        if bool(self._snap_to_grid):
            grid = max(int(self._grid_size or 20), 8)
            width = round(width / grid) * grid
            height = round(height / grid) * grid
            width = min(max(width, min_width), max_width)
            height = min(max(height, min_height), max_height)
        item.set_size(width, height)
        self.scene.setSceneRect(self._workspace_rect())
        self._refresh_edges()
        self._update_minimap()
        return True

    def _update_node_resize_from_event(self, event) -> bool:
        if self._resize_node_drag is not None:
            self._apply_node_resize(self._scene_pos_from_event(event))
            event.accept()
            return True
        return False

    def _finish_node_resize_from_event(self, event) -> bool:
        if self._resize_node_drag is None:
            return False
        changed_node_ids: list[str] = []
        item = self._resize_node_drag.get("item")
        start_size = self._resize_node_drag.get("start_size") or ()
        node_id = str(self._resize_node_drag.get("node_id") or "")
        if isinstance(item, _NodeItem):
            end_size = (float(item.width), float(item.total_height))
            if tuple(float(value) for value in start_size[:2]) != end_size:
                changed_node_ids.append(node_id)
        self._resize_node_drag = None
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if changed_node_ids:
            self.nodeResizeCommitted.emit(changed_node_ids)
            self.changed.emit()
        event.accept()
        return True

    def _begin_comment_frame_resize_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or self._drag_connection is not None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_comment_frame_resize_hit(scene_pos)
        if item is None:
            return False
        self.scene.clearSelection()
        item.setSelected(True)
        self._resize_frame_drag = {
            "frame_id": str(item.frame.id or ""),
            "item": item,
            "scene_start": QPointF(scene_pos),
            "start_size": (float(item.frame.size[0]), float(item.frame.size[1])),
            "start_pos": (float(item.frame.position[0]), float(item.frame.position[1])),
        }
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _apply_comment_frame_resize(self, scene_pos: QPointF) -> bool:
        if not self._resize_frame_drag:
            return False
        item = self._resize_frame_drag.get("item")
        if not isinstance(item, _CommentFrameItem):
            return False
        frame_id = str(self._resize_frame_drag.get("frame_id") or "")
        start_scene = self._resize_frame_drag.get("scene_start")
        start_size = self._resize_frame_drag.get("start_size") or (item.width, item.height)
        start_pos = self._resize_frame_drag.get("start_pos") or (float(item.frame.position[0]), float(item.frame.position[1]))
        if not isinstance(start_scene, QPointF):
            start_scene = QPointF()
        delta = scene_pos - start_scene
        width = float(start_size[0]) + float(delta.x())
        height = float(start_size[1]) + float(delta.y())
        scene_rect = self.scene.sceneRect()
        if scene_rect.isValid():
            max_width = max(
                _CommentFrameItem.min_width,
                float(scene_rect.right()) - float(start_pos[0]) - 8.0,
            )
            max_height = max(
                _CommentFrameItem.min_height,
                float(scene_rect.bottom()) - float(start_pos[1]) - 8.0,
            )
            width = min(width, max_width)
            height = min(height, max_height)
        width = max(width, _CommentFrameItem.min_width)
        height = max(height, _CommentFrameItem.min_height)
        if bool(self._snap_to_grid):
            grid = max(int(self._grid_size or 20), 8)
            width = round(width / grid) * grid
            height = round(height / grid) * grid
            width = max(width, _CommentFrameItem.min_width)
            height = max(height, _CommentFrameItem.min_height)
        item.set_size(width, height)
        update_comment_frame(
            self._graph_spec,
            frame_id,
            size=(float(width), float(height)),
        )
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()
        return True

    def _update_comment_frame_resize_from_event(self, event) -> bool:
        if self._resize_frame_drag is not None:
            self._apply_comment_frame_resize(self._scene_pos_from_event(event))
            event.accept()
            return True
        return False

    def _finish_comment_frame_resize_from_event(self, event) -> bool:
        if self._resize_frame_drag is None:
            return False
        changed_frame_ids: list[str] = []
        item = self._resize_frame_drag.get("item")
        start_size = self._resize_frame_drag.get("start_size") or ()
        frame_id = str(self._resize_frame_drag.get("frame_id") or "")
        if isinstance(item, _CommentFrameItem):
            end_size = (float(item.frame.size[0]), float(item.frame.size[1]))
            if tuple(float(value) for value in start_size[:2]) != end_size:
                changed_frame_ids.append(frame_id)
        self._resize_frame_drag = None
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if changed_frame_ids:
            self.commentFrameResizeCommitted.emit(changed_frame_ids)
            self.changed.emit()
        event.accept()
        return True

    def _clear_port_highlights(self) -> None:
        for item in self._node_items.values():
            item.clear_port_highlights()

    def _connection_preview_color(self, kind: str, mode: str) -> QColor:
        normalized_mode = str(mode or "").strip()
        if normalized_mode == "invalid":
            return QColor(235, 110, 110)
        if normalized_mode == "warn":
            return QColor(255, 196, 94)
        if normalized_mode == "valid":
            return QColor(95, 214, 133)
        if normalized_mode == "detach":
            return QColor(255, 196, 94)
        return payload_kind_color(kind)

    def _show_drag_hover_tooltip(self, global_pos) -> None:
        tooltip = str(self._drag_hover_tooltip or "").strip()
        if tooltip:
            QToolTip.showText(global_pos, tooltip, self.view)
        else:
            QToolTip.hideText()

    def _build_drag_preview_tooltip(
        self,
        *,
        request: tuple[str, str, str, str] | None,
        impact,
        invalid_reason: str = "",
        drag_mode: str = "",
    ) -> str:
        if request is None:
            if str(drag_mode or "").strip() == "detach":
                if invalid_reason:
                    return invalid_reason
                return _tr("Отпустите на пустом месте, чтобы удалить это соединение.")
            return str(invalid_reason or "").strip()

        source_node_id, source_port_key, target_node_id, target_port_key = request
        source_item = self._node_items.get(str(source_node_id or ""))
        target_item = self._node_items.get(str(target_node_id or ""))
        source_title = getattr(getattr(source_item, "node", None), "title", source_node_id) or source_node_id
        target_title = getattr(getattr(target_item, "node", None), "title", target_node_id) or target_node_id
        lines = [
            _tr("Перетащите, чтобы соединить {source}:{source_port} -> {target}:{target_port}").format(
                source=source_title,
                source_port=source_port_key,
                target=target_title,
                target_port=target_port_key,
            ),
        ]
        if impact is None or not bool(getattr(impact, "ok", True)):
            return "\n".join(lines)
        warnings = list(getattr(impact, "warnings", ()) or ())
        notes = list(getattr(impact, "notes", ()) or ())
        if warnings:
            lines.append("")
            lines.append(_tr("Семантические предупреждения:"))
            lines.extend(_tr("- {item}").format(item=item) for item in warnings[:3])
            if len(warnings) > 3:
                lines.append(_tr("- ... и ещё {count}").format(count=len(warnings) - 3))
        elif notes:
            lines.append("")
            lines.append(_tr("Семантические заметки:"))
            lines.extend(_tr("- {item}").format(item=item) for item in notes[:2])
            if len(notes) > 2:
                lines.append(_tr("- ... и ещё {count}").format(count=len(notes) - 2))
        return "\n".join(lines)

    def _apply_drag_preview(self, scene_pos: QPointF) -> None:
        if not self._drag_connection or self._drag_edge_item is None:
            return
        self._clear_port_highlights()
        self._drag_hover_tooltip = ""
        start_item = self._drag_connection.get("request_node_item")
        start_port = dict(self._drag_connection.get("request_port") or {})
        drag_mode = str(self._drag_connection.get("mode") or "new")
        if isinstance(start_item, _NodeItem):
            start_item.set_port_highlight(
                str(start_port.get("key") or ""),
                str(start_port.get("direction") or ""),
                "source",
            )
        preview_mode = "detach" if drag_mode == "detach" else ""
        request = None
        impact = None
        invalid_reason = ""
        target_item, hovered_port, target_port, target_ports = self._resolve_drag_target_port(scene_pos, start_port)
        if isinstance(target_item, _NodeItem):
            target_is_locked = target_item.is_locked()
            start_node_id = str(getattr(start_item, "node", None).id if isinstance(start_item, _NodeItem) else "")
            target_node_id = str(target_item.node.id or "")
            same_node = bool(start_node_id and start_node_id == target_node_id)
            locked_block = bool((isinstance(start_item, _NodeItem) and start_item.is_locked()) or target_is_locked)
            if locked_block:
                invalid_reason = _tr("Заблокированные узлы нельзя переподключать.")
                preview_mode = "invalid"
                target_port = None
            elif same_node:
                invalid_reason = _tr("Узел не может соединяться сам с собой.")
                preview_mode = "invalid"
                target_port = None
            elif target_port is None:
                expected_side = "input" if bool(start_port.get("is_output", False)) else "output"
                invalid_reason = _tr("Для этого соединения нет поддерживаемых {side} портов.").format(
                    side=_tr("входных") if expected_side == "input" else _tr("выходных")
                )
                preview_mode = "invalid"
            else:
                exact_match = bool(
                    hovered_port is not None
                    and str(hovered_port.get("key") or "") == str(target_port.get("key") or "")
                    and str(hovered_port.get("direction") or "") == str(target_port.get("direction") or "")
                    and str(hovered_port.get("kind") or "") == str(target_port.get("kind") or "")
                )
                request = self._normalize_connection_request(
                    start_item,
                    start_port,
                    target_item,
                    target_port,
                )
                preview_mode = "valid" if exact_match else "warn"
                if request is None:
                    invalid_reason = _tr("Это соединение недопустимо.")
                    preview_mode = "invalid"
                else:
                    previewer = getattr(self._controller, "_preview_connection_drag_impact", None)
                    if callable(previewer):
                        try:
                            impact = previewer(
                                request[0],
                                request[1],
                                request[2],
                                request[3],
                                edge_id=str(self._drag_connection.get("edge_id") or ""),
                                reconnect=bool(drag_mode == "detach"),
                            )
                        except Exception as exc:
                            logger.debug(
                                "method_graph_view: connection impact preview failed target_node_id=%s",
                                target_node_id,
                                exc_info=exc,
                            )
                            impact = None
                    if impact is not None and bool(getattr(impact, "has_semantic_changes", False)):
                        preview_mode = "warn"
                logger.debug(
                    "drag preview target node_id=%s hovered_port=%s selected_port=%s exact=%s mode=%s",
                    target_node_id,
                    hovered_port.get("key") if hovered_port else "",
                    target_port.get("key") if target_port else "",
                    exact_match if target_port is not None else False,
                    preview_mode,
                )
            target_side_direction = "input" if bool(start_port.get("is_output", False)) else "output"
            compatible_ports = {
                str(port_info.get("key") or "")
                for port_info in target_ports
                if self._drag_ports_compatible(start_port, port_info)
            }
            selected_port_key = str(target_port.get("key") or "") if target_port is not None else ""
            for port_info in target_ports:
                port_key = str(port_info.get("key") or "")
                if str(port_info.get("direction") or "") != target_side_direction:
                    continue
                if port_key == selected_port_key and target_port is not None:
                    target_item.set_port_highlight(
                        port_key,
                        target_side_direction,
                        preview_mode,
                    )
                elif port_key in compatible_ports:
                    target_item.set_port_highlight(port_key, target_side_direction, "valid")
                else:
                    target_item.set_port_highlight(port_key, target_side_direction, "dim")
        elif drag_mode == "detach":
            self._drag_hover_tooltip = _tr("Отпустите на пустом месте, чтобы удалить это соединение.")
        self._drag_hover_tooltip = self._build_drag_preview_tooltip(
            request=request,
            impact=impact,
            invalid_reason=invalid_reason,
            drag_mode=drag_mode,
        )
        color = self._connection_preview_color(str(start_port.get("kind") or ""), preview_mode)
        drag_end = scene_pos
        if isinstance(target_item, _NodeItem) and target_port is not None:
            drag_end = target_item.mapToScene(
                target_item.port_anchor(
                    str(target_port.get("key") or ""),
                    is_output=bool(target_port.get("is_output", False)),
                )
            )
        self._drag_edge_item.set_preview(
            self._drag_connection.get("scene_start", QPointF()),
            drag_end,
            start_is_output=bool(start_port.get("is_output", False)),
            color=color,
        )

    def _normalize_connection_request(
        self,
        start_item: _NodeItem,
        start_port: dict[str, Any],
        target_item: _NodeItem,
        target_port: dict[str, Any],
    ) -> tuple[str, str, str, str] | None:
        if start_item.is_locked() or target_item.is_locked():
            return None
        if str(start_item.node.id or "") == str(target_item.node.id or ""):
            return None
        start_direction = str(start_port.get("direction") or "")
        target_direction = str(target_port.get("direction") or "")
        if start_direction == target_direction:
            return None
        if str(start_port.get("kind") or "") != str(target_port.get("kind") or ""):
            return None
        if bool(start_port.get("is_output", False)):
            return (
                str(start_item.node.id or ""),
                str(start_port.get("key") or ""),
                str(target_item.node.id or ""),
                str(target_port.get("key") or ""),
            )
        return (
            str(target_item.node.id or ""),
            str(target_port.get("key") or ""),
            str(start_item.node.id or ""),
            str(start_port.get("key") or ""),
        )

    def _cancel_connection_drag(self) -> None:
        self._drag_connection = None
        self._drag_hover_tooltip = ""
        if self._drag_edge_item is not None:
            try:
                self.scene.removeItem(self._drag_edge_item)
            except Exception as exc:
                logger.debug("method_graph_view: failed to remove drag edge preview item", exc_info=exc)
            self._drag_edge_item = None
        self._clear_port_highlights()
        QToolTip.hideText()
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().update()

    def _begin_connection_drag_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        scene_pos = self._scene_pos_from_event(event)
        hit = self._find_port_hit(scene_pos)
        if hit is None:
            return False
        node_item, port_info = hit
        if node_item.is_locked():
            return False
        self._cancel_connection_drag()
        self.scene.clearSelection()
        node_item.setSelected(True)
        connected_edges = self._connected_edges_for_port_info(
            str(node_item.node.id or ""),
            port_info,
        )
        drag_mode = "new"
        request_node_item = node_item
        request_port = dict(port_info)
        scene_start = node_item.mapToScene(
            node_item.port_anchor(
                str(port_info.get("key") or ""),
                is_output=bool(port_info.get("is_output", False)),
            )
        )
        existing_edge_id = ""
        if not bool(port_info.get("is_output", False)) and connected_edges:
            edge = connected_edges[0]
            fixed_node_item = self._node_items.get(str(edge.source_node_id or ""))
            if fixed_node_item is not None:
                if fixed_node_item.is_locked():
                    return False
                _source_port_index, source_port_info = fixed_node_item._find_display_port(
                    str(edge.source_port_key or ""),
                    is_output=True,
                )
                drag_mode = "detach"
                request_node_item = fixed_node_item
                request_port = {
                    "direction": "output",
                    "is_output": True,
                    "key": str(edge.source_port_key or ""),
                    "kind": str((source_port_info or {}).get("kind") or port_info.get("kind") or ""),
                    "optional": False,
                }
                scene_start = fixed_node_item.mapToScene(
                    fixed_node_item.port_anchor(str(edge.source_port_key or ""), is_output=True)
                )
                existing_edge_id = str(edge.id or "")
        elif bool(port_info.get("is_output", False)) and len(connected_edges) == 1:
            edge = connected_edges[0]
            fixed_node_item = self._node_items.get(str(edge.target_node_id or ""))
            if fixed_node_item is not None:
                if fixed_node_item.is_locked():
                    return False
                _target_port_index, target_port_info = fixed_node_item._find_display_port(
                    str(edge.target_port_key or ""),
                    is_output=False,
                )
                drag_mode = "detach"
                request_node_item = fixed_node_item
                request_port = {
                    "direction": "input",
                    "is_output": False,
                    "key": str(edge.target_port_key or ""),
                    "kind": str((target_port_info or {}).get("kind") or port_info.get("kind") or ""),
                    "optional": False,
                }
                scene_start = fixed_node_item.mapToScene(
                    fixed_node_item.port_anchor(str(edge.target_port_key or ""), is_output=False)
                )
                existing_edge_id = str(edge.id or "")
        elif bool(port_info.get("is_output", False)) and len(connected_edges) > 1:
            chooser = getattr(self._controller, "_choose_detach_edge_for_output", None)
            selected_edge_id = ""
            if callable(chooser):
                selected_edge_id = str(
                    chooser(
                        str(node_item.node.id or ""),
                        str(port_info.get("key") or ""),
                        list(connected_edges),
                        event.globalPosition().toPoint(),
                    )
                    or ""
                ).strip()
            if selected_edge_id == "__new__":
                selected_edge_id = ""
            elif not selected_edge_id:
                event.accept()
                return True
            else:
                drag_mode = "detach"
                existing_edge_id = selected_edge_id
        self._drag_connection = {
            "mode": drag_mode,
            "node_item": node_item,
            "port": dict(port_info),
            "request_node_item": request_node_item,
            "request_port": request_port,
            "scene_start": scene_start,
            "edge_id": existing_edge_id,
        }
        self._drag_edge_item = _DragEdgeItem()
        self.scene.addItem(self._drag_edge_item)
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._apply_drag_preview(scene_pos)
        self._show_drag_hover_tooltip(event.globalPosition().toPoint())
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _update_connection_drag_from_event(self, event) -> bool:
        if self._drag_connection is None or self._drag_edge_item is None:
            return False
        self._apply_drag_preview(self._scene_pos_from_event(event))
        self._show_drag_hover_tooltip(event.globalPosition().toPoint())
        event.accept()
        return True

    def _finish_connection_drag_from_event(self, event) -> bool:
        if self._drag_connection is None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        drag_mode = str(self._drag_connection.get("mode") or "new")
        start_item = self._drag_connection.get("request_node_item")
        start_port = dict(self._drag_connection.get("request_port") or {})
        original_port = dict(self._drag_connection.get("port") or {})
        original_node_item = self._drag_connection.get("node_item")
        edge_id = str(self._drag_connection.get("edge_id") or "")
        target_item, hovered_port, target_port, _ = self._resolve_drag_target_port(scene_pos, start_port)
        request = None
        if isinstance(start_item, _NodeItem) and isinstance(target_item, _NodeItem) and target_port is not None:
            request = self._normalize_connection_request(
                start_item,
                start_port,
                target_item,
                target_port,
            )
            if (
                drag_mode == "detach"
                and isinstance(original_node_item, _NodeItem)
                and str(target_item.node.id or "") == str(original_node_item.node.id or "")
                and str(target_port.get("key") or "") == str(original_port.get("key") or "")
                and str(target_port.get("direction") or "") == str(original_port.get("direction") or "")
            ):
                request = None
        logger.debug(
            "finish connection drag scene_pos=(%.1f, %.1f) target_node=%s hovered_port=%s target_port=%s request=%s mode=%s",
            float(scene_pos.x()),
            float(scene_pos.y()),
            str(target_item.node.id or "") if isinstance(target_item, _NodeItem) else "",
            str(hovered_port.get("key") or "") if hovered_port else "",
            str(target_port.get("key") or "") if target_port else "",
            "yes" if request is not None else "no",
            drag_mode,
        )
        self._cancel_connection_drag()
        if request is not None and drag_mode == "detach" and edge_id:
            self.connectionReconnectRequested.emit(edge_id, *request)
        elif request is not None:
            self.connectionRequested.emit(*request)
        elif drag_mode == "detach" and edge_id and target_item is None:
            self.connectionDetachRequested.emit(edge_id)
        event.accept()
        return True

    def _show_context_menu_from_event(self, event) -> bool:
        if self._drag_connection is not None:
            self._cancel_connection_drag()
        scene_pos = self._scene_pos_from_event(event)
        global_pos = event.globalPos()
        node_item = self._find_node_item_at(scene_pos)
        edge_item = None if node_item is not None else self._find_edge_item_at(scene_pos)
        frame_item = None if node_item is not None or edge_item is not None else self._find_comment_frame_item_at(scene_pos)
        selected_node_ids = self.get_selected_node_ids()
        selected_edge_ids = self.get_selected_edge_ids()
        selected_frame_ids = self.get_selected_comment_frame_ids()
        multi_selection_count = len(selected_node_ids) + len(selected_edge_ids) + len(selected_frame_ids)
        logger.debug(
            "context menu request scene_pos=(%.1f, %.1f) global_pos=(%d, %d) hit=%s selected_nodes=%d selected_edges=%d selected_frames=%d",
            float(scene_pos.x()),
            float(scene_pos.y()),
            int(global_pos.x()),
            int(global_pos.y()),
            self._describe_graph_item(node_item or edge_item or frame_item),
            len(selected_node_ids),
            len(selected_edge_ids),
            len(selected_frame_ids),
        )
        if isinstance(node_item, _NodeItem):
            node_id = str(node_item.node.id or "")
            if node_item.isSelected():
                logger.debug(
                    "context menu on selected node keeps current selection node_id=%s multi_selection=%s",
                    node_id,
                    multi_selection_count > 1,
                )
            else:
                logger.debug(
                    "context menu on unselected node selects node_id=%s and clears other selections",
                    node_id,
                )
                self.select_node(node_id)
            self.nodeContextMenuRequested.emit(str(node_item.node.id or ""), global_pos)
            event.accept()
            return True
        if isinstance(edge_item, _EdgeItem):
            edge_id = str(edge_item.edge.id or "")
            if not edge_item.isSelected():
                logger.debug("context menu on unselected edge selects edge_id=%s", edge_id)
                self.select_edge(edge_id)
            else:
                logger.debug(
                    "context menu on selected edge keeps current selection edge_id=%s multi_selection=%s",
                    edge_id,
                    multi_selection_count > 1,
                )
            self.edgeContextMenuRequested.emit(str(edge_item.edge.id or ""), global_pos)
            event.accept()
            return True
        if isinstance(frame_item, _CommentFrameItem):
            frame_id = str(frame_item.frame.id or "")
            if not frame_item.isSelected():
                logger.debug("context menu on unselected frame selects frame_id=%s", frame_id)
                self.select_comment_frame(frame_id)
            else:
                logger.debug(
                    "context menu on selected frame keeps current selection frame_id=%s multi_selection=%s",
                    frame_id,
                    multi_selection_count > 1,
                )
            self.commentFrameContextMenuRequested.emit(str(frame_item.frame.id or ""), global_pos)
            event.accept()
            return True
        self.scene.clearSelection()
        logger.debug(
            "context menu routed to canvas scene_pos=(%.1f, %.1f)",
            float(scene_pos.x()),
            float(scene_pos.y()),
        )
        self.canvasContextMenuRequested.emit(global_pos)
        event.accept()
        return True

    def _compatible_port_labels(self, node_item: _NodeItem, port_info: dict[str, Any]) -> list[str]:
        opposite_is_output = not bool(port_info.get("is_output", False))
        expected_kind = str(port_info.get("kind") or "")
        labels: list[str] = []
        for other_item in self._node_items.values():
            if str(other_item.node.id or "") == str(node_item.node.id or ""):
                continue
            ports = other_item._display_output_ports() if opposite_is_output else other_item._display_input_ports()
            for port in (ports or ()):
                if str(port.get("kind") or "") != expected_kind:
                    continue
                labels.append(
                    f"{other_item.node.title}:{str(port.get('display_name') or port.get('key') or '')}"
                )
        return labels

    def _draw_background_grid(self, painter: QPainter, rect: QRectF) -> None:
        if not self._snap_to_grid:
            return
        grid = max(int(self._grid_size or 20), 8)
        left = int(rect.left()) - (int(rect.left()) % grid)
        top = int(rect.top()) - (int(rect.top()) % grid)
        painter.save()
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        x = left
        while x <= int(rect.right()):
            painter.drawLine(x, int(rect.top()), x, int(rect.bottom()))
            x += grid
        y = top
        while y <= int(rect.bottom()):
            painter.drawLine(int(rect.left()), y, int(rect.right()), y)
            y += grid
        painter.restore()

    def _build_port_tooltip(self, node_item: _NodeItem, port_info: dict[str, Any]) -> str:
        node_id = str(node_item.node.id or "")
        port_key = str(port_info.get("key") or "")
        direction = "output" if bool(port_info.get("is_output", False)) else "input"
        kind = str(port_info.get("kind") or "")
        connected_edges = self._connected_edges_for_port_info(node_id, port_info)
        lines = [
            _tr("Выходной порт") if direction == "output" else _tr("Входной порт"),
            _tr("- ключ: {key}").format(key=port_key),
            _tr("- тип: {kind}").format(kind=kind),
            _tr("- необязательный: {value}").format(value=bool(port_info.get("optional", False))),
            _tr("- соединений: {count}").format(count=len(connected_edges)),
            _tr("- заблокирован: {value}").format(value=node_item.is_locked()),
        ]
        if str(port_info.get("display_role") or "") == "collapsed_result":
            lines.append(
                _tr("- видимый режим результата: {mode}").format(
                    mode=str(port_info.get("display_mode_label") or "")
                )
            )
            lines.append(
                _tr("- фактический runtime-порт: {key}:{kind}").format(
                    key=port_key,
                    kind=kind,
                )
            )
        node_validation = dict(self._validation_node_map.get(node_id, {}) or {})
        available_inputs = {
            str(item) for item in (node_validation.get("available_inputs") or []) if str(item).strip()
        }
        required_inputs = {
            str(item) for item in (node_validation.get("required_inputs") or []) if str(item).strip()
        }
        optional_inputs = {
            str(item) for item in (node_validation.get("optional_inputs") or []) if str(item).strip()
        }
        stale_inputs = {
            str(item) for item in (node_validation.get("stale_inputs") or []) if str(item).strip()
        }
        invalidates = {
            str(item) for item in (node_validation.get("invalidates") or []) if str(item).strip()
        }
        adapter_suggestions = [
            str(item).strip()
            for item in (node_validation.get("adapter_suggestions") or [])
            if str(item).strip()
        ]
        filtered_suggestions = [
            item
            for item in adapter_suggestions
            if (
                kind and kind in item.lower()
            )
            or (kind == "image" and "image branch" in item.lower())
            or (kind == "mask" and "mask branch" in item.lower())
            or (kind == "contours" and "contours" in item.lower())
        ]
        if not filtered_suggestions:
            filtered_suggestions = list(adapter_suggestions)
        if not bool(port_info.get("is_output", False)):
            if kind in required_inputs:
                lines.append(_tr("- контракт: обязательный вход"))
            elif kind in optional_inputs:
                lines.append(_tr("- контракт: необязательный вход"))
            if kind in available_inputs:
                lines.append(_tr("- состояние графа: доступно во входящем потоке"))
            elif kind in required_inputs:
                lines.append(_tr("- состояние графа: сейчас недоступно во входящем потоке"))
        if not bool(port_info.get("is_output", False)) and port_key in set(node_validation.get("missing_input_keys") or []):
            lines.append(_tr("- состояние: отсутствует обязательный вход"))
        if not bool(port_info.get("is_output", False)) and kind in stale_inputs:
            lines.append(_tr("- семантический риск: этот вход может устареть относительно текущей ветки"))
        if bool(port_info.get("is_output", False)):
            if kind == "mask" and "contours" in invalidates:
                lines.append(_tr("- влияние вниз по потоку: старые contours устареют, пока их не пересчитают"))
            elif kind == "image":
                impacted = [item for item in ("mask", "contours", "detections", "elements", "text") if item in invalidates]
                if impacted:
                    lines.append(
                        _tr("- влияние вниз по потоку: пересчитайте ")
                        + ", ".join(impacted)
                        + _tr(" после этой image-ветки")
                    )
        runtime_summaries = []
        for edge in connected_edges[:3]:
            entry = dict(self._runtime_edge_map.get(str(edge.id or ""), {}) or {})
            if entry:
                runtime_summaries.append(str(entry.get("summary") or entry.get("reason") or "").strip())
        if runtime_summaries:
            lines.append(_tr("- последний runtime:"))
            lines.extend(_tr("  {text}").format(text=text) for text in runtime_summaries if text)
        compatible = self._compatible_port_labels(node_item, port_info)
        if compatible:
            lines.append(_tr("- совместимых целей: {count}").format(count=len(compatible)))
            for label in compatible[:5]:
                lines.append(_tr("  {label}").format(label=label))
            if len(compatible) > 5:
                lines.append(_tr("  ... и ещё {count}").format(count=len(compatible) - 5))
        if filtered_suggestions:
            lines.append(_tr("- предложенные исправления:"))
            for suggestion in filtered_suggestions[:2]:
                lines.append(_tr("  {suggestion}").format(suggestion=suggestion))
            if len(filtered_suggestions) > 2:
                lines.append(_tr("  ... и ещё {count}").format(count=len(filtered_suggestions) - 2))
        return "\n".join(lines)

    def _update_port_hover_from_event(self, event) -> None:
        if self._drag_connection is not None or self._resize_frame_drag is not None:
            return
        scene_pos = self._scene_pos_from_event(event)
        if self._find_comment_frame_resize_hit(scene_pos) is not None:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                _tr("Перетащите, чтобы изменить размер этой группы/комментария"),
                self.view,
            )
            return
        hit = self._find_port_hit(scene_pos)
        if hit is None:
            QToolTip.hideText()
            return
        node_item, port_info = hit
        tooltip = self._build_port_tooltip(node_item, port_info)
        QToolTip.showText(event.globalPosition().toPoint(), tooltip, self.view)

    def _update_hover_cursor_from_event(self, event) -> None:
        if self._resize_frame_drag is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
            return
        scene_pos = self._scene_pos_from_event(event)
        if self._find_node_resize_hit(scene_pos) is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
            return
        if self._find_comment_frame_resize_hit(scene_pos) is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def _handle_double_click_from_event(self, event) -> bool:
        scene_pos = self._scene_pos_from_event(event)
        if self._find_graph_item_at(scene_pos) is not None:
            return False
        self.canvasQuickAddRequested.emit(scene_pos)
        event.accept()
        return True

    def _rebuild_scene(self) -> None:
        self._updating_scene = True
        try:
            self._cancel_connection_drag()
            blocker = QSignalBlocker(self.scene)
            try:
                self.scene.clear()
                self._comment_frame_items = {}
                self._node_items = {}
                self._edge_items = []

                for frame in get_comment_frames(self._graph_spec):
                    item = _CommentFrameItem(frame, self._on_comment_frame_moved, self)
                    item.setPos(QPointF(float(frame.position[0]), float(frame.position[1])))
                    self.scene.addItem(item)
                    self._comment_frame_items[str(frame.id or "")] = item

                for node in (self._graph_spec.nodes or []):
                    item = _NodeItem(node, self._on_node_moved, self)
                    item.setPos(QPointF(float(node.position[0]), float(node.position[1])))
                    self.scene.addItem(item)
                    self._node_items[node.id] = item

                for edge in (self._graph_spec.edges or []):
                    if not getattr(edge, "enabled", True):
                        continue
                    source_item = self._node_items.get(edge.source_node_id)
                    target_item = self._node_items.get(edge.target_node_id)
                    if source_item is None or target_item is None:
                        continue
                    edge_item = _EdgeItem(source_item, target_item, edge)
                    self.scene.addItem(edge_item)
                    self._edge_items.append(edge_item)

                self.scene.setSceneRect(self._workspace_rect())
                self._apply_runtime_trace()
            finally:
                del blocker
        finally:
            self._updating_scene = False

    def _refresh_edges(self) -> None:
        for edge_item in self._edge_items:
            edge_item.refresh_path()
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()

    def _apply_runtime_trace(self) -> None:
        for node_id, item in self._node_items.items():
            entry = dict(self._runtime_trace_map.get(str(node_id or ""), {}) or {})
            if self._has_runtime_snapshot and not entry:
                entry = {"inactive_runtime": True}
            item.set_runtime_entry(entry)
        for edge_item in self._edge_items:
            entry = dict(self._runtime_edge_map.get(str(edge_item.edge.id or ""), {}) or {})
            if self._has_runtime_snapshot and not entry:
                entry = {"inactive_runtime": True}
            edge_item.set_runtime_entry(entry)
        self._apply_validation_report()
        self._refresh_edges()

    def _apply_validation_report(self) -> None:
        for node_id, item in self._node_items.items():
            item.set_validation_entry(dict(self._validation_node_map.get(str(node_id or ""), {}) or {}))

    def _update_minimap(self) -> None:
        if not self._show_minimap:
            return
        try:
            self.minimap.viewport().update()
        except Exception as exc:
            logger.debug("method_graph_view: failed to refresh minimap viewport", exc_info=exc)

    def _layout_minimap(self) -> None:
        self.minimap.setVisible(self._show_minimap)
        if not self._show_minimap:
            return
        self.minimap.setGeometry(
            self.width() - self._minimap_width - 12,
            12,
            self._minimap_width,
            self._minimap_height,
        )
        self.minimap.raise_()
        self._update_minimap()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_minimap()

    def _on_node_moved(self, node_id: str, pos: QPointF) -> None:
        if self._updating_scene:
            return
        for node in (self._graph_spec.nodes or []):
            if str(node.id or "") == str(node_id or ""):
                node.position = (float(pos.x()), float(pos.y()))
                break
        self._refresh_edges()

    def _on_comment_frame_moved(self, frame_id: str, pos: QPointF) -> None:
        if self._updating_scene:
            return
        result = update_comment_frame(
            self._graph_spec,
            frame_id,
            position=(float(pos.x()), float(pos.y())),
        )
        if not result.ok:
            return
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()

    def _on_selection_changed(self) -> None:
        if self._updating_scene:
            return
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
