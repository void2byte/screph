from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsObject

from .lock_state import is_graph_node_locked
from .models import GraphNodeRole, GraphNodeSpec, get_graph_node_layout_size, set_graph_node_layout_size
from .node_chrome_layout import (
    NODE_RESIZE_FOOTER_HEIGHT,
    build_node_header_rects,
    node_header_min_width,
)
from .node_presentation import _build_display_port_entries, _estimated_node_total_width, _node_subtitle_text
from .control_presentation import control_title
from .node_runtime_preview import (
    NODE_RUNTIME_PREVIEW_HEIGHT,
    has_node_runtime_preview,
    paint_node_runtime_preview,
)
from .runtime_visuals import collect_runtime_payload_kinds, payload_kind_badge, payload_kind_color
from .text_formatting import plain_tooltip_html


logger = logging.getLogger(__name__)


_ROLE_COLORS = {
    GraphNodeRole.SOURCE.value: QColor(64, 120, 210),
    GraphNodeRole.METHOD.value: QColor(70, 150, 110),
    GraphNodeRole.CONTROL.value: QColor(160, 120, 50),
    GraphNodeRole.UTILITY.value: QColor(120, 120, 140),
    GraphNodeRole.SINK.value: QColor(150, 80, 100),
}


class _NodeItem(QGraphicsObject):
    header_h = 28.0
    line_h = 18.0
    port_radius = 5.0
    port_hit_radius = 11.0
    resize_handle_size = 16.0
    runtime_preview_height = NODE_RUNTIME_PREVIEW_HEIGHT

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
        chrome = self._header_chrome_rects(width=content_width)
        min_width = max(
            content_width * 0.5,
            node_header_min_width(
                validation="validation" in chrome,
                runtime="runtime" in chrome,
                locked="locked" in chrome,
                disabled="disabled" in chrome,
            ),
        )
        max_width = max(content_width * 2.0, min_width)
        min_height = max(content_height, 50.0)
        max_height = max(content_height * 2.0, min_height)
        return min_width, max_width, min_height, max_height

    def _content_width(self) -> float:
        return _estimated_node_total_width(self.node)

    def _content_height(self) -> float:
        return self.header_h + self.body_height

    @property
    def body_height(self) -> float:
        count = max(len(self._display_input_ports()), len(self._display_output_ports()), 2)
        ports_offset = self._ports_top() - self.header_h
        return ports_offset + count * self.line_h + 12.0 + NODE_RESIZE_FOOTER_HEIGHT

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
            min_width, _, _, _ = self._size_bounds()
            return max(content_width, min_width)
        min_width, max_width, _, _ = self._size_bounds()
        return min(max(float(stored_size[0]), min_width), max_width)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.width, self.total_height)

    def _ports_top(self) -> float:
        y = self.header_h + 26.0
        if self._visible_runtime_payload_badges():
            y += self.line_h
        if self._has_runtime_preview():
            y += self.runtime_preview_height + 8.0
        return y

    def _has_runtime_preview(self) -> bool:
        return has_node_runtime_preview(self._runtime_entry, enabled=bool(getattr(self._view_owner, "_show_node_previews", False)))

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

    def settings_button_rect(self) -> QRectF:
        return QRectF(self.boundingRect().right() - 40.0, 3.0, 32.0, 22.0)

    def _header_chrome_rects(self, *, width: float | None = None) -> dict[str, QRectF]:
        validation_visible = bool(
            getattr(self._view_owner, "_show_validation_badges", True)
            and any(self._validation_entry.get(key) for key in ("issues", "warnings", "notes"))
        )
        runtime_visible = bool(
            getattr(self._view_owner, "_show_runtime_badges", True)
            and str(self._runtime_entry.get("runtime_badge") or "").strip()
        )
        return build_node_header_rects(
            self.width if width is None else width,
            validation=validation_visible,
            runtime=runtime_visible,
            locked=self.is_locked(),
            disabled=not bool(getattr(self.node, "enabled", True)),
        )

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
        self.prepareGeometryChange()
        self._runtime_entry = dict(entry or {})
        self._refresh_tooltip()
        self.update()

    def set_validation_entry(self, entry: Optional[Dict[str, object]]) -> None:
        self.prepareGeometryChange()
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
                tooltip += "\n\n" + QCoreApplication.translate('CVMethodGraphView', "Проблемы:") + "\n- " + "\n- ".join(str(item) for item in issues[:4])
            if warnings:
                tooltip += "\n\n" + QCoreApplication.translate('CVMethodGraphView', "Предупреждения:") + "\n- " + "\n- ".join(str(item) for item in warnings[:4])
            if notes:
                tooltip += "\n\n" + QCoreApplication.translate('CVMethodGraphView', "Заметки:") + "\n- " + "\n- ".join(str(item) for item in notes[:4])
            if locked:
                tooltip = QCoreApplication.translate('CVMethodGraphView', "ЗАБЛОКИРОВАНО\n") + tooltip
            self.setToolTip(plain_tooltip_html(tooltip))
        elif bool(self._runtime_entry.get("inactive_runtime")):
            tooltip = QCoreApplication.translate('CVMethodGraphView', "Этот узел не участвовал в последнем запуске графа обработки.")
            if locked:
                tooltip = QCoreApplication.translate('CVMethodGraphView', "ЗАБЛОКИРОВАНО\n") + tooltip
            self.setToolTip(plain_tooltip_html(tooltip))
        elif self._validation_entry:
            issues = list(self._validation_entry.get("issues") or [])
            warnings = list(self._validation_entry.get("warnings") or [])
            notes = list(self._validation_entry.get("notes") or [])
            tooltip_lines = []
            if locked:
                tooltip_lines.extend(
                    [
                        QCoreApplication.translate('CVMethodGraphView', "ЗАБЛОКИРОВАНО"),
                        QCoreApplication.translate('CVMethodGraphView', "Этот узел защищён от перемещения, соединения, настроек и удаления до разблокировки."),
                        "",
                    ]
                )
            if issues:
                tooltip_lines.append(QCoreApplication.translate('CVMethodGraphView', "Проблемы:"))
                tooltip_lines.extend(QCoreApplication.translate('CVMethodGraphView', "- {item}").format(item=item) for item in issues[:5])
            if warnings:
                if tooltip_lines:
                    tooltip_lines.append("")
                tooltip_lines.append(QCoreApplication.translate('CVMethodGraphView', "Предупреждения:"))
                tooltip_lines.extend(QCoreApplication.translate('CVMethodGraphView', "- {item}").format(item=item) for item in warnings[:5])
            if notes:
                if tooltip_lines:
                    tooltip_lines.append("")
                tooltip_lines.append(QCoreApplication.translate('CVMethodGraphView', "Заметки:"))
                tooltip_lines.extend(QCoreApplication.translate('CVMethodGraphView', "- {item}").format(item=item) for item in notes[:5])
            self.setToolTip(plain_tooltip_html("\n".join(tooltip_lines)))
        elif locked:
            self.setToolTip(
                plain_tooltip_html(
                    QCoreApplication.translate('CVMethodGraphView', "Этот узел заблокирован.\n\nПока он не разблокирован, перемещение, соединение, настройки и удаление недоступны.")
                )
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
            and not bool(getattr(self._view_owner, "_settling_nodes", False))
            and not bool(getattr(self._view_owner, "_updating_scene", False))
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
        palette_owner = self._view_owner
        palette = (
            palette_owner.palette()
            if palette_owner is not None and hasattr(palette_owner, "palette")
            else QApplication.palette()
        )
        base_color = palette.color(QPalette.ColorRole.Base)
        alternate_color = palette.color(QPalette.ColorRole.AlternateBase)
        text_color = palette.color(QPalette.ColorRole.Text)
        dim_text_color = palette.color(QPalette.ColorRole.PlaceholderText)
        mid_color = palette.color(QPalette.ColorRole.Mid)
        midlight_color = palette.color(QPalette.ColorRole.Midlight)
        role = str(getattr(self.node.role, "value", self.node.role) or "")
        accent = _ROLE_COLORS.get(role, QColor(90, 120, 160))
        # A quiet tinted header keeps payload colors, selection and problems distinct.
        header_color = QColor.fromRgbF(
            *(base_color.getRgbF()[channel] * 0.82 + accent.getRgbF()[channel] * 0.18 for channel in range(3))
        )
        body_color = QColor(base_color)
        border_color = QColor(mid_color)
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
            header_color = QColor(mid_color)
            body_color = QColor(base_color)
            border_color = QColor(mid_color)
        if self.is_locked():
            header_color = QColor(midlight_color)
            body_color = QColor(alternate_color)
            border_color = QColor(196, 164, 88)
        if not bool(getattr(self.node, "enabled", True)):
            header_color = QColor(mid_color)
            body_color = QColor(alternate_color)
            border_color = QColor(mid_color)
        if issue_count:
            border_color = QColor(230, 101, 101)
        elif warning_count:
            border_color = QColor(224, 174, 88)
        elif note_count:
            border_color = QColor(102, 171, 220)
        if self.isSelected():
            border_color = palette.color(QPalette.ColorRole.Highlight)

        runtime_badge = str(self._runtime_entry.get("runtime_badge") or "").strip()
        header_chrome = self._header_chrome_rects()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(body_color))
        painter.drawRoundedRect(rect, 10, 10)

        painter.setBrush(QBrush(header_color))
        painter.drawRoundedRect(QRectF(0.0, 0.0, rect.width(), self.header_h), 10, 10)
        painter.fillRect(QRectF(0.0, self.header_h - 10.0, rect.width(), 10.0), header_color)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_color, 2.4 if self.isSelected() else 1.2))
        painter.drawRoundedRect(rect, 10, 10)

        title_pen = QColor(text_color) if bool(getattr(self.node, "enabled", True)) else QColor(dim_text_color)
        body_pen = QColor(text_color) if bool(getattr(self.node, "enabled", True)) else QColor(dim_text_color)
        sub_pen = QColor(dim_text_color)

        painter.setPen(title_pen)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        title_rect = header_chrome["title"]
        title = painter.fontMetrics().elidedText(
            control_title(self.node.node_type, str(self.node.title or self.node.node_type)),
            Qt.TextElideMode.ElideRight,
            max(int(title_rect.width()), 0),
        )
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        font.setBold(False)
        font.setPointSize(max(font.pointSize() - 1, 8))
        painter.setFont(font)
        painter.setPen(sub_pen)
        painter.drawText(
            QRectF(12.0, self.header_h + 6.0, rect.width() - 24.0, 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QCoreApplication.translate('CVMethodGraphView', "Вне выбранных выходов")
            if self._validation_entry.get("in_execution") is False else _node_subtitle_text(
                self.node,
                graph_spec=getattr(self._view_owner, "_graph_spec", None),
            ),
        )

        settings_rect = header_chrome["settings"]
        painter.setPen(QPen(text_color, 1.0))
        settings_fill = QColor(alternate_color)
        settings_fill.setAlpha(150 if self.is_locked() else (235 if self.isSelected() else 210))
        painter.setBrush(QBrush(settings_fill))
        painter.drawRoundedRect(settings_rect, 5, 5)
        painter.setPen(text_color)
        painter.setFont(font)
        painter.drawText(settings_rect, Qt.AlignmentFlag.AlignCenter, "...")

        if self.is_locked():
            locked_rect = header_chrome["locked"]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(alternate_color))
            painter.drawRoundedRect(locked_rect, 9, 9)
            painter.setPen(text_color)
            locked_font = painter.font()
            locked_font.setBold(True)
            locked_font.setPointSize(max(locked_font.pointSize() - 1, 8))
            painter.setFont(locked_font)
            painter.drawText(locked_rect, Qt.AlignmentFlag.AlignCenter, QCoreApplication.translate('CVMethodGraphView', "ЗАБЛОКИРОВАНО"))
            painter.setFont(font)

        if bool(getattr(self._view_owner, "_show_runtime_badges", True)) and runtime_badge:
            badge_rect = header_chrome["runtime"]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(alternate_color))
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setPen(text_color)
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
            disabled_rect = header_chrome["disabled"]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(alternate_color))
            painter.drawRoundedRect(disabled_rect, 9, 9)
            painter.setPen(dim_text_color)
            disabled_font = painter.font()
            disabled_font.setBold(True)
            disabled_font.setPointSize(max(disabled_font.pointSize() - 1, 8))
            painter.setFont(disabled_font)
            painter.drawText(disabled_rect, Qt.AlignmentFlag.AlignCenter, QCoreApplication.translate('CVMethodGraphView', "ВЫКЛ"))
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
            badge_rect = header_chrome["validation"]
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

        if self._has_runtime_preview():
            paint_node_runtime_preview(
                painter,
                self._runtime_entry,
                width=rect.width(),
                header_height=self.header_h,
                badges_visible=bool(chip_labels),
            )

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
                border = QColor(text_color)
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
                    border = QColor(mid_color)
                    color = QColor(mid_color)
                    color.setAlpha(168)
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
                painter.setPen(QPen(text_color, 1.0))
                handle_fill = QColor(alternate_color)
                handle_fill.setAlpha(220)
                painter.setBrush(QBrush(handle_fill))
                painter.drawRoundedRect(handle_rect, 4, 4)
                painter.setPen(QPen(text_color, 1.0))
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
