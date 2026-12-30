from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QMouseEvent,
    QPaintEvent,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QWidget

from ui_common.assets import load_icon

from .tracks.models import TimelineTrackItem, TimelineTrackSlice
from .time_projection import frame_for_time_ratio, frame_ratio_for_time_map


_ACTION_ICON_ASSETS = {
    "action": "action_generic.svg",
    "generic": "action_generic.svg",
    "keyboard": "action_keyboard.svg",
    "key_click": "action_key_click.svg",
    "text_input": "action_text_input.svg",
    "mouse": "action_mouse.svg",
    "mouse_click": "action_mouse_click.svg",
    "pointer_move": "action_pointer_move.svg",
    "scroll": "action_scroll.svg",
    "first_frame": "action_first_frame.svg",
    "last_frame": "action_last_frame.svg",
    "session_start": "action_first_frame.svg",
    "session_stop": "action_last_frame.svg",
    "state": "action_state.svg",
    "release": "action_release.svg",
}


@dataclass(frozen=True, slots=True)
class _TrackItemHit:
    track_id: str
    item: TimelineTrackItem


class TimelineTrackLayer(QWidget):
    selected_track_changed = Signal(str)
    # Emitted only for a pointer choice, never for the fallback selection that
    # follows a changed lane list.
    track_chosen_by_pointer = Signal(str)
    track_header_width_changed = Signal(int)
    viewport_pan_requested = Signal(int)
    go_to_frame_requested = Signal(int)
    frames_picked = Signal(int, int, object)  # first, last, keyboard modifiers: a click with Ctrl or Shift
    track_item_clicked = Signal(str, object)
    track_item_context_menu_requested = Signal(str, object, object)
    media_clip_reorder_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._current_frame = 0
        self._time_map = None
        self._frame_projection = None
        self._source_track_slices = []
        self._compact_mode = False
        self._header_offset = 0
        self._track_slices: list[TimelineTrackSlice] = []
        self._selected_track_id = ""
        self._interaction_tool = "selection"
        self._navigation_press = None
        self._navigation_pan_active = False
        self.track_display_generation = 0
        self._action_icon_cache: dict[str, QIcon] = {}
        self._media_drag_hit: _TrackItemHit | None = None
        self._media_drag_start_position = QPointF()
        self._media_drag_current_position = QPointF()
        self._media_drag_active = False
        self._media_drag_source_index = -1
        self._media_drag_target_index = -1
        self.setMinimumHeight(40)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)

    def sizeHint(self) -> QSize:
        height = self._header_offset + 4 + sum(
            track.descriptor.height + 4 for track in self._track_slices
        )
        return QSize(320, max(44, height))

    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self._visible_start_frame = max(0, int(start_frame))
        self._visible_end_frame = max(self._visible_start_frame, int(end_frame))
        self.update()

    def set_current_frame(self, frame_index: int) -> None:
        self._current_frame = max(0, int(frame_index))
        self.update()

    def set_track_slices(self, track_slices: list[TimelineTrackSlice]) -> None:
        self._source_track_slices = list(track_slices)
        self._track_slices = self._project_slices(self._source_track_slices)
        self.track_display_generation += 1
        visible_ids = {track.descriptor.track_id for track in self._track_slices}
        if self._selected_track_id not in visible_ids:
            self.set_selected_track(self._track_slices[0].descriptor.track_id if self._track_slices else "")
        self.updateGeometry()
        self.update()
        self.track_header_width_changed.emit(self.track_header_width())

    def set_frame_projection(self, projection) -> None:
        if self._frame_projection == projection:
            return
        self._frame_projection = projection
        self._reset_media_drag()
        self._navigation_press = None
        self.set_track_slices(self._source_track_slices)

    def _project_slices(self, slices):
        projection = self._frame_projection
        if projection is None or not projection.is_filtered:
            return list(slices)
        projected = []
        for track in slices:
            items = []
            for item in track.items:
                first, last = projection.position_range(item.start_frame, item.end_frame)
                if last < first:
                    continue
                # A point/result anchored to a hidden frame is not a visible
                # result. Continuous spans can remain as non-clickable context.
                anchor = item.anchor_frame
                if anchor is not None and not projection.contains(anchor):
                    if item.start_frame == item.end_frame or track.descriptor.render_mode == "filmstrip":
                        continue
                    # A media clip names its first visible frame, even when the
                    # filter has removed the original start of that span.
                    anchor = (projection.frame_at_position(first)
                              if track.descriptor.track_id == "builtin.media_clips" else None)
                items.append(replace(item, start_frame=projection.frame_at_position(first),
                                     end_frame=projection.frame_at_position(last), anchor_frame=anchor))
            projected.append(replace(track, items=tuple(items)))
        return projected

    @property
    def selected_track_id(self) -> str:
        return self._selected_track_id

    @property
    def pointer_interaction_active(self) -> bool:
        return self._navigation_press is not None or self._media_drag_hit is not None

    def set_selected_track(self, track_id: str) -> None:
        if track_id and not any(track.descriptor.track_id == track_id for track in self._track_slices):
            return
        if self._selected_track_id == track_id:
            return
        self._selected_track_id = track_id
        self.setAccessibleDescription(next((track.descriptor.title for track in self._track_slices
                                           if track.descriptor.track_id == track_id), ""))
        self.selected_track_changed.emit(track_id)
        self.update()

    def track_header_width(self) -> int:
        title_width = max((self.fontMetrics().horizontalAdvance(track.descriptor.title)
                           for track in self._track_slices), default=80)
        return min(max(96, title_width + 24), max(48, min(200, self.width() // 3)))

    def set_interaction_tool(self, tool: str) -> None:
        if tool not in {"selection", "navigation"}:
            raise ValueError("Unknown timeline tool")
        self._interaction_tool = tool
        self.setCursor(Qt.CursorShape.OpenHandCursor if tool == "navigation" else Qt.CursorShape.ArrowCursor)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.track_header_width_changed.emit(self.track_header_width())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.LanguageChange}:
            self.track_header_width_changed.emit(self.track_header_width())
            self.updateGeometry()

    def track_layouts(self):
        """Bounded read-only projection of the displayed lanes; no provider work."""
        if len(self._track_slices) > 64:
            raise ValueError("Too many displayed timeline lanes")
        return tuple(self._iter_track_layouts())

    def visible_frame_range(self):
        return self._visible_start_frame, self._visible_end_frame

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self.updateGeometry()
        self.update()

    def set_header_offset(self, height: int) -> None:
        normalized = max(0, int(height))
        if normalized == self._header_offset:
            return
        self._header_offset = normalized
        self.updateGeometry()
        self.update()

    def set_time_map(self, time_map) -> None:
        if time_map is self._time_map:
            return
        self._time_map = time_map
        self.update()

    def _frame_to_x(self, frame_index: int, rect: QRectF) -> float:
        ratio = frame_ratio_for_time_map(self._time_map, self._visible_start_frame,
                                         self._visible_end_frame, frame_index, projection=self._frame_projection)
        return rect.left() + rect.width() * ratio

    def _frame_edge_to_x(self, frame_edge: int, rect: QRectF) -> float:
        ratio = frame_ratio_for_time_map(self._time_map, self._visible_start_frame,
                                         self._visible_end_frame, frame_edge, edge=True, projection=self._frame_projection)
        return rect.left() + rect.width() * ratio

    def _build_track_content_rect(
        self,
        track_slice: TimelineTrackSlice,
        row_rect: QRectF,
    ) -> QRectF:
        if track_slice.descriptor.render_mode == "filmstrip":
            return self._build_filmstrip_content_rect(row_rect)
        content_top = row_rect.top() + 4.0
        return QRectF(
            float(self.track_header_width()),
            content_top,
            max(1.0, row_rect.width() - self.track_header_width() - 12.0),
            max(8.0, row_rect.bottom() - content_top - 4.0),
        )

    def _iter_track_layouts(
        self,
    ) -> list[tuple[TimelineTrackSlice, QRectF, QRectF]]:
        y_offset = self._header_offset + 4.0
        layouts: list[tuple[TimelineTrackSlice, QRectF, QRectF]] = []
        for track_slice in self._track_slices:
            row_height = float(track_slice.descriptor.height)
            row_rect = QRectF(0.0, y_offset, float(self.width()), row_height)
            content_rect = self._build_track_content_rect(track_slice, row_rect)
            layouts.append((track_slice, row_rect, content_rect))
            y_offset += row_height + 4.0
        return layouts

    def _build_interval_item_rect(
        self,
        item: TimelineTrackItem,
        content_rect: QRectF,
    ) -> QRectF:
        start_x = self._frame_to_x(item.start_frame, content_rect)
        end_x = self._frame_to_x(item.end_frame, content_rect)
        min_width = 16.0 if item.icon_name else 6.0
        return QRectF(
            start_x,
            content_rect.top(),
            max(min_width, end_x - start_x + 6.0),
            content_rect.height(),
        )

    def _build_media_clip_item_rect(
        self,
        item: TimelineTrackItem,
        content_rect: QRectF,
    ) -> QRectF:
        start_frame = max(self._visible_start_frame, int(item.start_frame))
        end_frame = max(start_frame, min(self._visible_end_frame, int(item.end_frame)))
        start_x = self._frame_edge_to_x(start_frame, content_rect)
        end_x = self._frame_edge_to_x(end_frame + 1, content_rect)
        width = max(10.0, end_x - start_x)
        if start_x + width > content_rect.right():
            width = max(4.0, content_rect.right() - start_x)
        return QRectF(
            start_x,
            content_rect.top(),
            width,
            content_rect.height(),
        )

    def _media_clip_id(self, item: TimelineTrackItem) -> str:
        metadata = dict(item.metadata or {})
        return str(metadata.get("clip_id") or "").strip()

    def _media_clip_source_index(self, item: TimelineTrackItem) -> int:
        metadata = dict(item.metadata or {})
        try:
            return int(metadata.get("source_index"))
        except (TypeError, ValueError):
            return -1

    def _is_media_clip_hit(self, hit: _TrackItemHit | None) -> bool:
        if hit is None or hit.track_id != "builtin.media_clips":
            return False
        metadata = dict(hit.item.metadata or {})
        return str(metadata.get("kind") or "") == "media_clip"

    def _media_drag_item_clip_id(self) -> str:
        if self._media_drag_hit is None:
            return ""
        return self._media_clip_id(self._media_drag_hit.item)

    def _media_clip_pairs(
        self,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> list[tuple[TimelineTrackItem, QRectF]]:
        pairs = [
            (item, self._build_media_clip_item_rect(item, content_rect))
            for item in track_slice.items
            if str(dict(item.metadata or {}).get("kind") or "") == "media_clip"
        ]
        return sorted(
            pairs,
            key=lambda pair: (
                self._media_clip_source_index(pair[0]),
                pair[0].start_frame,
            ),
        )

    def _media_clip_layout(
        self,
    ) -> tuple[TimelineTrackSlice, QRectF, QRectF] | None:
        for track_slice, row_rect, content_rect in self._iter_track_layouts():
            if track_slice.descriptor.track_id == "builtin.media_clips":
                return track_slice, row_rect, content_rect
        return None

    def _media_clip_drop_index(self, position: QPointF) -> int:
        layout = self._media_clip_layout()
        if layout is None:
            return -1
        track_slice, _row_rect, content_rect = layout
        pairs = self._media_clip_pairs(track_slice, content_rect)
        if not pairs:
            return -1

        for item, item_rect in pairs:
            source_index = self._media_clip_source_index(item)
            if source_index < 0:
                continue
            if position.x() < item_rect.center().x():
                return source_index

        source_indexes = [
            self._media_clip_source_index(item)
            for item, _item_rect in pairs
            if self._media_clip_source_index(item) >= 0
        ]
        if not source_indexes:
            return -1
        return max(source_indexes) + 1

    def _media_clip_drop_x(
        self,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
        target_index: int,
    ) -> float | None:
        pairs = self._media_clip_pairs(track_slice, content_rect)
        if not pairs:
            return None
        for item, item_rect in pairs:
            source_index = self._media_clip_source_index(item)
            if source_index >= 0 and target_index <= source_index:
                return item_rect.left()
        return pairs[-1][1].right()

    def _start_media_drag_candidate(
        self,
        hit: _TrackItemHit,
        position: QPointF,
    ) -> None:
        self._media_drag_hit = hit
        self._media_drag_start_position = QPointF(position)
        self._media_drag_current_position = QPointF(position)
        self._media_drag_active = False
        self._media_drag_source_index = self._media_clip_source_index(hit.item)
        self._media_drag_target_index = self._media_drag_source_index

    def _reset_media_drag(self) -> None:
        self._media_drag_hit = None
        self._media_drag_start_position = QPointF()
        self._media_drag_current_position = QPointF()
        self._media_drag_active = False
        self._media_drag_source_index = -1
        self._media_drag_target_index = -1
        self.unsetCursor()
        self.update()

    def _media_drag_distance(self, position: QPointF) -> float:
        return abs(position.x() - self._media_drag_start_position.x()) + abs(
            position.y() - self._media_drag_start_position.y()
        )

    def _media_drag_payload(self) -> dict[str, object]:
        if self._media_drag_hit is None:
            return {}
        payload = dict(self._media_drag_hit.item.metadata or {})
        payload["target_index"] = int(self._media_drag_target_index)
        payload["source_index"] = int(self._media_drag_source_index)
        return payload

    def _hit_test_item(self, position: QPointF) -> _TrackItemHit | None:
        for track_slice, row_rect, content_rect in self._iter_track_layouts():
            if not row_rect.contains(position):
                continue
            if track_slice.descriptor.render_mode == "filmstrip":
                pairs = list(
                    zip(
                        track_slice.items,
                        self._build_filmstrip_item_rects(track_slice, content_rect),
                    )
                )
            else:
                if track_slice.descriptor.track_id == "builtin.media_clips":
                    # A minimum-width card or its hit padding must not steal
                    # the cell of another clip. Use the same clock as the strip.
                    if content_rect.adjusted(0, -2, 0, 2).contains(position):
                        frame = frame_for_time_ratio(
                            self._time_map, self._visible_start_frame, self._visible_end_frame,
                            (position.x() - content_rect.left()) / content_rect.width(),
                            projection=self._frame_projection,
                        )
                        for item in reversed(track_slice.items):
                            if (item.start_frame <= frame <= item.end_frame
                                    and item.metadata.get("kind") == "media_clip"):
                                if item.anchor_frame is None:
                                    return None
                                return _TrackItemHit(track_slice.descriptor.track_id, item)
                    pairs = self._media_clip_pairs(track_slice, content_rect)
                elif track_slice.descriptor.track_id == "builtin.action_sequence":
                    pairs = self._action_sequence_pairs(track_slice, content_rect)
                else:
                    pairs = [
                        (item, self._build_interval_item_rect(item, content_rect))
                        for item in track_slice.items
                    ]
            for item, item_rect in reversed(pairs):
                if item.anchor_frame is None:
                    continue
                hit_rect = (
                    item_rect.adjusted(-2.0, 0.0, 2.0, 0.0)
                    if self._is_action_phase_item(item)
                    else item_rect.adjusted(-2.0, -2.0, 2.0, 2.0)
                )
                if hit_rect.contains(position):
                    return _TrackItemHit(track_slice.descriptor.track_id, item)
        return None

    def _update_hover_state(self, position: QPointF) -> None:
        hit = self._hit_test_item(position)
        if hit is None:
            self.unsetCursor()
            self.setToolTip("")
            return
        if self._is_media_clip_hit(hit):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(hit.item.tooltip)

    def _draw_interval_items(
        self,
        painter: QPainter,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> None:
        if track_slice.descriptor.track_id == "builtin.action_sequence":
            self._draw_action_sequence_items(painter, track_slice, content_rect)
            return
        if track_slice.descriptor.track_id == "builtin.media_clips":
            self._draw_media_clip_items(painter, track_slice, content_rect)
            return

        for item in track_slice.items:
            item_rect = self._build_interval_item_rect(item, content_rect)
            self._draw_interval_item(painter, item, item_rect)

    def _draw_media_clip_items(
        self,
        painter: QPainter,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> None:
        pairs = [
            (item, self._build_media_clip_item_rect(item, content_rect))
            for item in track_slice.items
        ]
        for item, item_rect in pairs:
            self._draw_media_clip_item(painter, item, item_rect)
        self._draw_media_clip_drop_marker(painter, track_slice, content_rect)

    def _draw_media_clip_item(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        rect = item_rect.adjusted(1.5, 0.8, -1.5, -0.8)
        if rect.width() <= 2.0 or rect.height() <= 2.0:
            return

        is_dragged = (
            self._media_drag_active
            and self._media_drag_hit is not None
            and self._media_drag_item_clip_id() == self._media_clip_id(item)
        )
        fill_color = QColor(item.color)
        if is_dragged:
            fill_color.setAlpha(110)
        border_color = QColor("#dbeafe" if item.emphasis else "#0f172a")
        highlight_color = QColor("#eff6ff")
        highlight_color.setAlpha(65 if not is_dragged else 35)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(border_color, 1.1))
        painter.setBrush(fill_color)
        painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color)
        painter.drawRoundedRect(
            QRectF(rect.left() + 1.0, rect.top() + 1.0, rect.width() - 2.0, 4.0),
            2.0,
            2.0,
        )

        separator_color = QColor("#020617")
        separator_color.setAlpha(180)
        painter.setPen(QPen(separator_color, 1.0))
        painter.drawLine(
            QPointF(rect.left(), rect.top() + 3.0),
            QPointF(rect.left(), rect.bottom() - 3.0),
        )
        painter.drawLine(
            QPointF(rect.right(), rect.top() + 3.0),
            QPointF(rect.right(), rect.bottom() - 3.0),
        )

        handle_color = QColor("#eff6ff")
        handle_color.setAlpha(145 if not is_dragged else 80)
        painter.setPen(QPen(handle_color, 1.0))
        handle_x = rect.left() + 7.0
        for offset in (0.0, 4.0, 8.0):
            painter.drawLine(
                QPointF(handle_x + offset, rect.top() + 7.0),
                QPointF(handle_x + offset, rect.bottom() - 7.0),
            )

        if rect.width() > 44.0:
            painter.setPen(QColor("#eff6ff"))
            painter.drawText(
                rect.adjusted(22.0, 0.0, -8.0, 0.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                item.label,
            )
        painter.restore()
        self._draw_interval_item_badge(painter, item, rect)

    def _draw_media_clip_drop_marker(
        self,
        painter: QPainter,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> None:
        if not self._media_drag_active or self._media_drag_target_index < 0:
            return
        drop_x = self._media_clip_drop_x(
            track_slice,
            content_rect,
            self._media_drag_target_index,
        )
        if drop_x is None:
            return
        marker_color = QColor("#fbbf24")
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(marker_color, 2.0))
        painter.drawLine(
            QPointF(drop_x, content_rect.top() - 3.0),
            QPointF(drop_x, content_rect.bottom() + 3.0),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(marker_color)
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(drop_x, content_rect.top() - 4.0),
                    QPointF(drop_x - 5.0, content_rect.top() - 10.0),
                    QPointF(drop_x + 5.0, content_rect.top() - 10.0),
                ]
            )
        )
        painter.restore()

    def _draw_interval_item(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(item.color))
        painter.drawRoundedRect(item_rect, 4.0, 4.0)
        if item.emphasis:
            painter.setPen(QPen(QColor("#f8fafc"), 1.2))
            painter.drawRoundedRect(
                item_rect.adjusted(0.6, 0.6, -0.6, -0.6),
                4.0,
                4.0,
            )
            painter.setPen(Qt.PenStyle.NoPen)
        self._draw_interval_item_icon(painter, item, item_rect)
        if item_rect.width() > 40.0:
            label_left = 30.0 if item.icon_name else 6.0
            painter.setPen(QColor("#eff6ff"))
            painter.drawText(
                item_rect.adjusted(label_left, 0.0, -6.0, 0.0),
                item.label,
            )
        self._draw_interval_item_badge(painter, item, item_rect)

    def _draw_action_sequence_items(
        self,
        painter: QPainter,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> None:
        markers_by_action = self._action_group_markers(track_slice.items)
        group_items = [
            item for item in track_slice.items if self._is_action_group_item(item)
        ]
        group_action_ids = {
            self._action_item_action_id(item)
            for item in group_items
            if self._action_item_action_id(item)
        }

        item_rects = self._action_sequence_item_rects(track_slice, content_rect)
        for index, item in enumerate(track_slice.items):
            if not self._is_action_group_item(item):
                continue
            item_rect = item_rects[index]
            self._draw_action_group_item(
                painter,
                item,
                item_rect,
                markers_by_action.get(self._action_item_action_id(item), ()),
                content_rect,
            )

        for index, item in enumerate(track_slice.items):
            if self._is_action_group_item(item):
                continue
            item_rect = item_rects[index]
            action_id = self._action_item_action_id(item)
            if action_id and action_id in group_action_ids:
                self._draw_action_frame_item(painter, item, item_rect)
            elif self._is_action_boundary_item(item):
                self._draw_action_boundary_item(painter, item, item_rect)
            else:
                self._draw_interval_item(painter, item, item_rect)

    def _draw_action_group_item(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
        marker_items: tuple[TimelineTrackItem, ...],
        content_rect: QRectF,
    ) -> None:
        group_color = QColor(item.color)
        fill_color = QColor(group_color)
        fill_color.setAlpha(54)
        rail_color = QColor(group_color)
        rail_color.setAlpha(185)
        border_color = QColor(group_color)
        border_color.setAlpha(230 if item.emphasis else 165)

        group_rect = item_rect.adjusted(0.0, -1.0, 0.0, 1.0).intersected(
            content_rect.adjusted(0.0, -1.0, 0.0, 1.0)
        )
        if group_rect.width() <= 0.0 or group_rect.height() <= 0.0:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(border_color, 1.1))
        painter.setBrush(fill_color)
        painter.drawRoundedRect(group_rect, 5.0, 5.0)

        rail_left = group_rect.left() + 6.0
        rail_right = group_rect.right() - 6.0
        if rail_right > rail_left:
            painter.setPen(QPen(rail_color, 1.2))
            painter.drawLine(
                QPointF(rail_left, group_rect.center().y()),
                QPointF(rail_right, group_rect.center().y()),
            )

        self._draw_action_group_frame_dots(
            painter,
            marker_items,
            content_rect,
            group_rect,
        )

        if item.emphasis:
            painter.setPen(QPen(QColor("#f8fafc"), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(
                group_rect.adjusted(1.0, 1.0, -1.0, -1.0),
                4.0,
                4.0,
            )
        painter.restore()

        self._draw_interval_item_icon(painter, item, group_rect)
        if group_rect.width() > 44.0:
            label_left = 30.0 if item.icon_name else 6.0
            painter.setPen(QColor("#e2e8f0"))
            painter.drawText(
                group_rect.adjusted(label_left, 0.0, -8.0, 0.0),
                item.label,
            )
        self._draw_interval_item_badge(painter, item, group_rect)

    def _draw_action_group_frame_dots(
        self,
        painter: QPainter,
        marker_items: tuple[TimelineTrackItem, ...],
        content_rect: QRectF,
        group_rect: QRectF,
    ) -> None:
        seen_frames: set[int] = set()
        for marker in marker_items:
            frame_index = (
                marker.anchor_frame
                if marker.anchor_frame is not None
                else marker.start_frame
            )
            if frame_index in seen_frames:
                continue
            seen_frames.add(frame_index)
            marker_rect = self._build_interval_item_rect(marker, content_rect)
            center_x = max(
                group_rect.left() + 4.0,
                min(marker_rect.center().x(), group_rect.right() - 4.0),
            )
            dot_radius = 2.0
            dot_rect = QRectF(
                center_x - dot_radius,
                group_rect.center().y() - dot_radius,
                dot_radius * 2.0,
                dot_radius * 2.0,
            )
            color = QColor(marker.color)
            if not self._action_item_physical_capture(marker):
                color = QColor("#cbd5e1")
                painter.setPen(QPen(color, 1.0, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                color.setAlpha(230)
                painter.setPen(QPen(QColor("#0f172a"), 0.7))
                painter.setBrush(color)
            painter.drawEllipse(dot_rect)

    def _draw_action_frame_item(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        color = QColor(item.color)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        marker_width = 3.0 if self._action_item_physical_capture(item) else 7.0
        marker_height = min(18.0, max(4.0, item_rect.height() - 4.0))
        marker_rect = QRectF(
            item_rect.center().x() - marker_width / 2.0,
            item_rect.center().y() - marker_height / 2.0,
            marker_width,
            marker_height,
        )
        if self._action_item_physical_capture(item):
            color.setAlpha(235)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
        else:
            color = QColor("#cbd5e1")
            painter.setPen(QPen(QColor("#e2e8f0"), 1.0, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(marker_rect, 1.5, 1.5)

        if item.emphasis:
            painter.setPen(QPen(QColor("#f8fafc"), 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(
                marker_rect.adjusted(-2.0, -1.5, 2.0, 1.5),
                2.5,
                2.5,
            )
        painter.restore()

    def _draw_action_boundary_item(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        icon_size = min(22.0, item_rect.height() - 4.0, max(12.0, item_rect.width()))
        if icon_size < 5.0:
            return
        icon_rect = QRectF(
            item_rect.center().x() - icon_size / 2.0,
            item_rect.center().y() - icon_size / 2.0,
            icon_size,
            icon_size,
        )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if item.emphasis:
            halo_rect = icon_rect.adjusted(-2.0, -2.0, 2.0, 2.0)
            halo_color = QColor(item.color)
            halo_color.setAlpha(90)
            painter.setPen(QPen(QColor("#f8fafc"), 1.0))
            painter.setBrush(halo_color)
            painter.drawRoundedRect(halo_rect, 4.0, 4.0)
        painter.restore()

        self._draw_action_icon(painter, item.icon_name, icon_rect)
        self._draw_interval_item_badge(painter, item, item_rect)

    def _action_group_markers(
        self,
        items: tuple[TimelineTrackItem, ...],
    ) -> dict[str, tuple[TimelineTrackItem, ...]]:
        grouped: dict[str, list[TimelineTrackItem]] = {}
        for item in items:
            if self._is_action_group_item(item):
                continue
            action_id = self._action_item_action_id(item)
            if not action_id:
                continue
            grouped.setdefault(action_id, []).append(item)
        return {
            action_id: tuple(
                sorted(
                    action_items,
                    key=lambda candidate: (
                        candidate.anchor_frame
                        if candidate.anchor_frame is not None
                        else candidate.start_frame
                    ),
                )
            )
            for action_id, action_items in grouped.items()
        }

    def _action_sequence_pairs(
        self,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> list[tuple[TimelineTrackItem, QRectF]]:
        item_rects = self._action_sequence_item_rects(track_slice, content_rect)
        return list(zip(track_slice.items, item_rects))

    def _action_sequence_item_rects(
        self,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> list[QRectF]:
        """Allocate vertical lanes for action phases on one captured frame.

        A reused ``before`` and the preceding action's ``after`` intentionally
        share a frame identity.  Keeping both in the same paint and hit rect
        made the final record silently win hit testing.  Lanes retain the
        shared timeline position while giving every action phase its own target.
        """
        phase_indexes_by_frame: dict[int, list[int]] = {}
        for index, item in enumerate(track_slice.items):
            if not self._is_action_phase_item(item):
                continue
            frame_index = (
                item.anchor_frame
                if item.anchor_frame is not None
                else item.start_frame
            )
            phase_indexes_by_frame.setdefault(int(frame_index), []).append(index)

        lane_by_index: dict[int, tuple[int, int]] = {}
        for indexes in phase_indexes_by_frame.values():
            for lane_index, item_index in enumerate(indexes):
                lane_by_index[item_index] = (lane_index, len(indexes))

        rects: list[QRectF] = []
        for index, item in enumerate(track_slice.items):
            item_rect = self._build_interval_item_rect(item, content_rect)
            lane = lane_by_index.get(index)
            if lane is not None:
                lane_index, lane_count = lane
                lane_height = item_rect.height() / max(1, lane_count)
                item_rect = QRectF(
                    item_rect.left(),
                    item_rect.top() + lane_index * lane_height,
                    item_rect.width(),
                    lane_height,
                )
            rects.append(item_rect)
        return rects

    def _is_action_group_item(self, item: TimelineTrackItem) -> bool:
        metadata = dict(item.metadata or {})
        return (
            self._action_item_action_id(item) != ""
            and str(metadata.get("phase") or "").strip().lower() == "group"
        )

    def _is_action_phase_item(self, item: TimelineTrackItem) -> bool:
        return (
            self._action_item_action_id(item) != ""
            and not self._is_action_group_item(item)
        )

    def _action_item_action_id(self, item: TimelineTrackItem) -> str:
        metadata = dict(item.metadata or {})
        return str(metadata.get("action_id") or "").strip()

    def _is_action_boundary_item(self, item: TimelineTrackItem) -> bool:
        metadata = dict(item.metadata or {})
        phase = str(metadata.get("phase") or "").strip().lower()
        return not self._action_item_action_id(item) and phase in {
            "session_start",
            "session_stop",
        }

    def _action_item_physical_capture(self, item: TimelineTrackItem) -> bool:
        visual_metadata = dict(item.visual_metadata or {})
        if "physical_capture" not in visual_metadata:
            return True
        return bool(visual_metadata.get("physical_capture"))

    def _draw_interval_item_icon(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        if not item.icon_name:
            return
        icon_size = min(22.0, item_rect.height() - 4.0, item_rect.width() - 4.0)
        if icon_size < 5.0:
            return
        icon_left = (
            item_rect.left() + 5.0
            if item_rect.width() >= 22.0
            else item_rect.center().x() - icon_size / 2.0
        )
        icon_rect = QRectF(
            icon_left,
            item_rect.center().y() - icon_size / 2.0,
            icon_size,
            icon_size,
        )
        self._draw_action_icon(painter, item.icon_name, icon_rect)

    def _draw_action_icon(
        self,
        painter: QPainter,
        icon_name: str,
        icon_rect: QRectF,
    ) -> None:
        normalized = str(icon_name or "").strip().lower().replace("-", "_")
        if self._draw_svg_action_icon(painter, normalized, icon_rect):
            return

        ink = QColor("#f8fafc")
        ink.setAlpha(225)
        pen_width = max(1.0, icon_rect.width() * 0.12)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(ink, pen_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if normalized == "keyboard":
            body = icon_rect.adjusted(0.7, 2.0, -0.7, -2.0)
            painter.drawRoundedRect(body, 1.6, 1.6)
            painter.setBrush(ink)
            key_width = max(1.0, body.width() * 0.16)
            key_height = max(1.0, body.height() * 0.16)
            y_pos = body.top() + body.height() * 0.36
            for index in range(3):
                x_pos = body.left() + body.width() * (0.22 + index * 0.25)
                painter.drawRoundedRect(
                    QRectF(x_pos, y_pos, key_width, key_height),
                    0.6,
                    0.6,
                )
        elif normalized == "mouse":
            body = icon_rect.adjusted(
                icon_rect.width() * 0.2,
                0.6,
                -icon_rect.width() * 0.2,
                -0.6,
            )
            painter.drawRoundedRect(body, body.width() * 0.45, body.width() * 0.45)
            painter.drawLine(
                QPointF(body.center().x(), body.top() + body.height() * 0.18),
                QPointF(body.center().x(), body.top() + body.height() * 0.36),
            )
            painter.drawLine(
                QPointF(body.center().x(), body.top() + body.height() * 0.48),
                QPointF(body.center().x(), body.bottom() - body.height() * 0.18),
            )
        elif normalized == "pointer_move":
            start = QPointF(icon_rect.left() + 1.0, icon_rect.bottom() - 1.0)
            end = QPointF(icon_rect.right() - 1.0, icon_rect.top() + 1.0)
            painter.drawLine(start, end)
            painter.drawLine(
                end,
                QPointF(end.x() - icon_rect.width() * 0.38, end.y() + 0.2),
            )
            painter.drawLine(
                end,
                QPointF(end.x() - 0.2, end.y() + icon_rect.height() * 0.38),
            )
        elif normalized == "scroll":
            center_x = icon_rect.center().x()
            painter.drawLine(
                QPointF(center_x, icon_rect.top() + 1.0),
                QPointF(center_x, icon_rect.bottom() - 1.0),
            )
            painter.drawLine(
                QPointF(center_x, icon_rect.top() + 1.0),
                QPointF(center_x - 3.0, icon_rect.top() + 4.0),
            )
            painter.drawLine(
                QPointF(center_x, icon_rect.top() + 1.0),
                QPointF(center_x + 3.0, icon_rect.top() + 4.0),
            )
            painter.drawLine(
                QPointF(center_x, icon_rect.bottom() - 1.0),
                QPointF(center_x - 3.0, icon_rect.bottom() - 4.0),
            )
            painter.drawLine(
                QPointF(center_x, icon_rect.bottom() - 1.0),
                QPointF(center_x + 3.0, icon_rect.bottom() - 4.0),
            )
        elif normalized == "session_start":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(icon_rect.left() + 2.0, icon_rect.top() + 1.0),
                        QPointF(icon_rect.right() - 1.0, icon_rect.center().y()),
                        QPointF(icon_rect.left() + 2.0, icon_rect.bottom() - 1.0),
                    ]
                )
            )
        elif normalized == "session_stop":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            inset = max(2.0, icon_rect.width() * 0.26)
            painter.drawRect(icon_rect.adjusted(inset, inset, -inset, -inset))
        elif normalized == "state":
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(icon_rect.center().x(), icon_rect.top() + 1.0),
                        QPointF(icon_rect.right() - 1.0, icon_rect.center().y()),
                        QPointF(icon_rect.center().x(), icon_rect.bottom() - 1.0),
                        QPointF(icon_rect.left() + 1.0, icon_rect.center().y()),
                    ]
                )
            )
        elif normalized == "release":
            painter.drawEllipse(icon_rect.adjusted(1.2, 1.2, -1.2, -1.2))
            painter.drawLine(
                QPointF(icon_rect.center().x(), icon_rect.top() + 1.2),
                QPointF(icon_rect.center().x(), icon_rect.top() - 1.2),
            )
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            radius = max(2.0, icon_rect.width() * 0.22)
            painter.drawEllipse(icon_rect.center(), radius, radius)

        painter.restore()

    def _draw_svg_action_icon(
        self,
        painter: QPainter,
        icon_name: str,
        icon_rect: QRectF,
    ) -> bool:
        icon = self._action_icon(icon_name)
        if icon.isNull():
            return False

        target_rect = QRect(
            round(icon_rect.left()),
            round(icon_rect.top()),
            max(1, round(icon_rect.width())),
            max(1, round(icon_rect.height())),
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        icon.paint(
            painter,
            target_rect,
            Qt.AlignmentFlag.AlignCenter,
            QIcon.Mode.Normal,
            QIcon.State.Off,
        )
        painter.restore()
        return True

    def _action_icon(self, icon_name: str) -> QIcon:
        normalized = str(icon_name or "action").strip().lower().replace("-", "_")
        if normalized in self._action_icon_cache:
            return self._action_icon_cache[normalized]

        asset_name = _ACTION_ICON_ASSETS.get(
            normalized,
            _ACTION_ICON_ASSETS["action"],
        )
        icon = load_icon(asset_name, surface="timeline")
        self._action_icon_cache[normalized] = icon
        return icon

    def _draw_interval_item_badge(
        self,
        painter: QPainter,
        item: TimelineTrackItem,
        item_rect: QRectF,
    ) -> None:
        if not item.badge_color:
            return
        badge_size = min(8.0, max(4.0, item_rect.height() - 4.0))
        badge_rect = QRectF(
            item_rect.right() - badge_size - 2.0,
            item_rect.top() + 2.0,
            badge_size,
            badge_size,
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#0f172a"), 0.8))
        painter.setBrush(QColor(item.badge_color))
        painter.drawEllipse(badge_rect)
        painter.restore()

    def _draw_filmstrip_items(
        self,
        painter: QPainter,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> None:
        painter.setPen(QPen(self.palette().mid().color(), 1.0))
        painter.setBrush(self.palette().base())
        painter.drawRoundedRect(content_rect, 6.0, 6.0)
        item_rects = self._build_filmstrip_item_rects(track_slice, content_rect)
        for item, item_rect in zip(track_slice.items, item_rects):
            inner_rect = item_rect.adjusted(0.5, 0.5, -0.5, -0.5)
            if item.thumbnail_image is not None and not item.thumbnail_image.isNull():
                painter.drawImage(inner_rect, item.thumbnail_image)
            else:
                thumbnail_state = str(
                    dict(item.visual_metadata or {}).get("thumbnail_state") or ""
                )
                if thumbnail_state == "loading":
                    self._draw_filmstrip_loading_placeholder(painter, inner_rect)
                elif thumbnail_state == "failed":
                    self._draw_filmstrip_failed_placeholder(painter, inner_rect)
                else:
                    self._draw_filmstrip_missing_placeholder(painter, inner_rect)

            if item.emphasis:
                painter.setPen(QPen(QColor("#f8fafc"), 1.4))
                painter.drawRoundedRect(
                    item_rect.adjusted(0.6, 0.6, -0.6, -0.6),
                    2.0,
                    2.0,
                )
            painter.setPen(Qt.PenStyle.NoPen)

            annotation_label = getattr(item, "annotation_label", "")
            if annotation_label:
                self._draw_filmstrip_annotation_label(
                    painter, item_rect, annotation_label,
                    annotation_empty=bool(
                        item.visual_metadata.get("annotation_empty", False)
                    ),
                )

    def _draw_filmstrip_missing_placeholder(
        self,
        painter: QPainter,
        inner_rect: QRectF,
    ) -> None:
        painter.fillRect(inner_rect, self.palette().alternateBase())
        painter.setPen(self.palette().mid().color())
        painter.drawLine(inner_rect.topLeft(), inner_rect.bottomRight())
        painter.drawLine(inner_rect.topRight(), inner_rect.bottomLeft())

    def _draw_filmstrip_loading_placeholder(
        self,
        painter: QPainter,
        inner_rect: QRectF,
    ) -> None:
        painter.fillRect(inner_rect, self.palette().base())
        painter.setPen(QPen(QColor(56, 189, 248, 72), 1.3))
        x_pos = inner_rect.left() - inner_rect.height()
        while x_pos < inner_rect.right():
            painter.drawLine(
                QPointF(x_pos, inner_rect.bottom()),
                QPointF(x_pos + inner_rect.height(), inner_rect.top()),
            )
            x_pos += 18.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#60a5fa"))
        bar_rect = QRectF(
            inner_rect.left() + 3.0,
            inner_rect.bottom() - 5.0,
            max(4.0, inner_rect.width() - 6.0),
            2.0,
        )
        painter.drawRoundedRect(bar_rect, 1.0, 1.0)

    def _draw_filmstrip_failed_placeholder(
        self,
        painter: QPainter,
        inner_rect: QRectF,
    ) -> None:
        painter.fillRect(inner_rect, self.palette().base())
        painter.setPen(QPen(QColor("#ef4444"), 1.1))
        painter.drawLine(inner_rect.topLeft(), inner_rect.bottomRight())
        painter.drawLine(inner_rect.topRight(), inner_rect.bottomLeft())

    def _draw_filmstrip_annotation_label(
        self,
        painter: QPainter,
        item_rect: QRectF,
        label: str,
        *,
        annotation_empty: bool = False,
    ) -> None:
        """Draw a compact annotation description below a filmstrip thumbnail."""
        font = painter.font()
        font.setPixelSize(max(8, int(font.pixelSize() * 0.78)) if font.pixelSize() > 0 else 9)
        painter.setFont(font)
        from PySide6.QtGui import QFontMetrics
        metrics = QFontMetrics(font)
        max_label_width = max(20.0, item_rect.width() - 2.0)
        elided = metrics.elidedText(label, Qt.TextElideMode.ElideRight, int(max_label_width))
        label_height = float(metrics.height())
        label_rect = QRectF(
            item_rect.left(),
            item_rect.bottom() + 1.0,
            item_rect.width(),
            label_height + 1.0,
        )
        # Muted for a frame without markup, accent for existing markup. The
        # state comes from the provider; the label text is translated.
        text_color = QColor("#64748b") if annotation_empty else QColor("#a78bfa")
        painter.setPen(text_color)
        painter.drawText(
            label_rect,
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
            elided,
        )
        painter.setPen(Qt.PenStyle.NoPen)

    def _measure_filmstrip_item_size(
        self,
        item,
        content_rect: QRectF,
    ) -> tuple[float, float]:
        max_height = max(18.0, content_rect.height() - 8.0)
        if item.thumbnail_image is not None and not item.thumbnail_image.isNull():
            image_width = float(item.thumbnail_image.width())
            image_height = float(item.thumbnail_image.height())
            if image_width > 0.0 and image_height > 0.0:
                scale = min(max_height / image_height, 1.0)
                return max(28.0, image_width * scale), max(18.0, image_height * scale)
        return max(28.0, max_height * (16.0 / 9.0)), max_height

    def _build_filmstrip_item_rects(
        self,
        track_slice: TimelineTrackSlice,
        content_rect: QRectF,
    ) -> list[QRectF]:
        sizes = [
            self._measure_filmstrip_item_size(item, content_rect)
            for item in track_slice.items
        ]
        if not sizes:
            return []
        gap = 1.0
        x_cursor = content_rect.left() + 1.0
        rects: list[QRectF] = []
        for width, height in sizes:
            item_top = content_rect.center().y() - height / 2.0
            if x_cursor >= content_rect.right():
                break
            draw_width = min(width, max(0.0, content_rect.right() - x_cursor - 1.0))
            if draw_width < 12.0:
                break
            rects.append(QRectF(x_cursor, item_top, draw_width, height))
            x_cursor += width + gap
        return rects

    def _build_filmstrip_item_rect(
        self,
        item,
        content_rect: QRectF,
    ) -> QRectF:
        width, height = self._measure_filmstrip_item_size(item, content_rect)
        item_left = content_rect.left() + 1.0
        item_top = content_rect.center().y() - height / 2.0
        return QRectF(item_left, item_top, width, height)

    def _filmstrip_ruler_height(self) -> float:
        return 0.0

    def _draw_filmstrip_ruler(
        self,
        painter: QPainter,
        content_rect: QRectF,
    ) -> None:
        ticks = self._build_filmstrip_ruler_ticks(content_rect)
        if not ticks:
            return
        label_bottom = content_rect.top() + self._filmstrip_ruler_height() - 2.0
        for frame_index, x_pos, label, major in ticks:
            del frame_index
            tick_top = content_rect.top() + (6.0 if major else 9.0)
            tick_bottom = content_rect.top() + self._filmstrip_ruler_height()
            painter.setPen(QPen(self.palette().text().color() if major else self.palette().mid().color(), 1.0))
            painter.drawLine(QPointF(x_pos, tick_top), QPointF(x_pos, tick_bottom))
            if label and not self._compact_mode:
                painter.setPen(self.palette().text().color())
                painter.drawText(
                    QRectF(x_pos + 3.0, content_rect.top(), 42.0, label_bottom - content_rect.top()),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                    label,
                )

    def _build_filmstrip_ruler_ticks(
        self,
        content_rect: QRectF,
    ) -> list[tuple[int, float, str, bool]]:
        if self._frame_projection is not None and self._frame_projection.is_filtered:
            first, last = self._frame_projection.position_range(self._visible_start_frame, self._visible_end_frame)
            if last < first:
                return []
            step = max(1, (last - first + 1) // max(2, int(content_rect.width() // 90)))
            positions = list(range(first, last + 1, step))
            if positions[-1] != last:
                positions.append(last)
            frames = [self._frame_projection.frame_at_position(p) for p in positions]
            return [(frame, self._frame_to_x(frame, content_rect), f"F{frame + 1}", True) for frame in frames]
        visible_span = max(1, self._visible_end_frame - self._visible_start_frame + 1)
        step = self._normalize_tick_step(
            max(1, visible_span // max(2, int(content_rect.width() // 90.0))),
        )
        first_tick = (self._visible_start_frame // step) * step
        if first_tick < self._visible_start_frame:
            first_tick += step
        ticks: list[tuple[int, float, str, bool]] = []
        for frame_index in range(first_tick, self._visible_end_frame + 1, step):
            x_pos = self._frame_to_x(frame_index, content_rect)
            label = f"F{frame_index + 1}"
            ticks.append((frame_index, x_pos, label, True))
        if not ticks or ticks[0][0] != self._visible_start_frame:
            ticks.insert(
                0,
                (
                    self._visible_start_frame,
                    self._frame_to_x(self._visible_start_frame, content_rect),
                    f"F{self._visible_start_frame + 1}",
                    True,
                ),
            )
        if ticks[-1][0] != self._visible_end_frame:
            ticks.append(
                (
                    self._visible_end_frame,
                    self._frame_to_x(self._visible_end_frame, content_rect),
                    f"F{self._visible_end_frame + 1}",
                    True,
                )
            )
        return ticks

    def _normalize_tick_step(self, raw_step: int) -> int:
        step = max(1, int(raw_step))
        magnitude = 1
        while magnitude * 10 < step:
            magnitude *= 10
        for factor in (1, 2, 5, 10):
            candidate = magnitude * factor
            if candidate >= step:
                return candidate
        return magnitude * 10

    def _build_playhead_head(
        self,
        x: float,
        top_y: float,
    ) -> QPolygonF:
        return QPolygonF(
            [
                QPointF(x, top_y),
                QPointF(x - 5.0, top_y - 7.0),
                QPointF(x + 5.0, top_y - 7.0),
            ]
        )

    def _fit_image_rect(self, image, target_rect: QRectF) -> QRectF:
        image_width = max(1.0, float(image.width()))
        image_height = max(1.0, float(image.height()))
        scale = min(
            target_rect.width() / image_width,
            target_rect.height() / image_height,
        )
        width = image_width * scale
        height = image_height * scale
        left = target_rect.left() + (target_rect.width() - width) / 2.0
        top = target_rect.top() + (target_rect.height() - height) / 2.0
        return QRectF(left, top, width, height)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            palette = self.palette()
            painter.fillRect(self.rect(), palette.window())
            for track_slice, row_rect, content_rect in self._iter_track_layouts():
                selected = track_slice.descriptor.track_id == self._selected_track_id
                painter.fillRect(row_rect, palette.alternateBase())
                header_rect = QRectF(row_rect.left(), row_rect.top(), self.track_header_width() - 4,
                                     row_rect.height())
                painter.fillRect(header_rect, palette.window())
                if selected:
                    highlight = QColor(palette.highlight().color())
                    highlight.setAlpha(36)
                    painter.fillRect(header_rect, highlight)
                if selected:
                    painter.fillRect(QRectF(0, row_rect.top(), 3, row_rect.height()), palette.highlight())
                painter.setPen(palette.text().color())
                title_rect = header_rect.adjusted(8, 3, -6, -3)
                title = self.fontMetrics().elidedText(track_slice.descriptor.title,
                                                      Qt.TextElideMode.ElideRight, int(title_rect.width()))
                painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, title)
                if track_slice.summary and row_rect.height() >= self.fontMetrics().height() * 2 + 8:
                    summary_rect = title_rect.adjusted(0, self.fontMetrics().height() + 2, 0, 0)
                    summary = self.fontMetrics().elidedText(track_slice.summary,
                                                           Qt.TextElideMode.ElideRight, int(summary_rect.width()))
                    painter.drawText(summary_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, summary)
                painter.fillRect(content_rect, palette.base())
                if track_slice.descriptor.render_mode == "filmstrip":
                    self._draw_filmstrip_items(painter, track_slice, content_rect)
                else:
                    self._draw_interval_items(painter, track_slice, content_rect)
                if (self._visible_start_frame <= self._current_frame <= self._visible_end_frame
                        and (self._frame_projection is None or self._frame_projection.contains(self._current_frame))):
                    current_x = self._frame_to_x(self._current_frame, content_rect)
                    painter.setPen(QPen(palette.highlight().color(), 1.6))
                    painter.drawLine(QPointF(current_x, row_rect.top()), QPointF(current_x, row_rect.bottom() + 4))

    def _build_filmstrip_content_rect(self, row_rect: QRectF) -> QRectF:
        horizontal_inset = float(self.track_header_width())
        top_inset = 1.0 if self._compact_mode else 2.0
        bottom_inset = 3.0 if self._compact_mode else 4.0
        return QRectF(
            row_rect.left() + horizontal_inset,
            row_rect.top() + top_inset,
            max(1.0, row_rect.width() - horizontal_inset - 12.0),
            max(8.0, row_rect.height() - top_inset - bottom_inset),
        )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._navigation_press is not None:
            delta = event.position().x() - self._navigation_press.x()
            if self._navigation_pan_active or abs(delta) >= QApplication.startDragDistance():
                self._navigation_pan_active = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                span = max(1, self._visible_end_frame - self._visible_start_frame)
                if self._frame_projection is not None:
                    span = max(1, self._frame_projection.count_in_range(self._visible_start_frame, self._visible_end_frame) - 1)
                width = max(1, self.width() - self.track_header_width() - 12)
                self.viewport_pan_requested.emit(round(-delta * span / width))
            event.accept()
            return
        if (
            self._media_drag_hit is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            if (
                not self._media_drag_active
                and self._media_drag_distance(event.position())
                >= QApplication.startDragDistance()
            ):
                self._media_drag_active = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._media_drag_active:
                self._media_drag_current_position = QPointF(event.position())
                self._media_drag_target_index = self._media_clip_drop_index(
                    event.position()
                )
                self.update()
                event.accept()
                return
        self._update_hover_state(event.position())
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            for track, row_rect, _content_rect in self._iter_track_layouts():
                if row_rect.contains(event.position()):
                    self.set_selected_track(track.descriptor.track_id)
                    self.track_chosen_by_pointer.emit(track.descriptor.track_id)
                    if event.position().x() < self.track_header_width():
                        self._reset_media_drag()
                        event.accept()
                        return
                    break
            hit = self._hit_test_item(event.position())
            if hit is not None and event.modifiers() & (
                    Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                self._reset_media_drag()
                self.frames_picked.emit(int(hit.item.start_frame), int(hit.item.end_frame), event.modifiers())
                event.accept()
                return
            if self._interaction_tool == "navigation":
                self._navigation_press = QPointF(event.position())
                self._navigation_pan_active = False
                self._reset_media_drag()
                event.accept()
                return
            if hit is not None and hit.item.anchor_frame is not None:
                if self._is_media_clip_hit(hit):
                    self._start_media_drag_candidate(hit, event.position())
                else:
                    self._reset_media_drag()
                self.go_to_frame_requested.emit(int(hit.item.anchor_frame))
                self.track_item_clicked.emit(hit.track_id, dict(hit.item.metadata))
                event.accept()
                return
            self._reset_media_drag()
        if event.button() == Qt.MouseButton.RightButton:
            self._reset_media_drag()
            hit = self._hit_test_item(event.position())
            if hit is not None and hit.item.anchor_frame is not None:
                self.set_selected_track(hit.track_id)
                self.track_chosen_by_pointer.emit(hit.track_id)
                self.go_to_frame_requested.emit(int(hit.item.anchor_frame))
                metadata = dict(hit.item.metadata)
                self.track_item_clicked.emit(hit.track_id, metadata)
                self.track_item_context_menu_requested.emit(
                    hit.track_id,
                    metadata,
                    self._event_global_position(event),
                )
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._navigation_press is not None:
            was_pan = self._navigation_pan_active
            self._navigation_press = None
            self._navigation_pan_active = False
            self.set_interaction_tool(self._interaction_tool)
            if not was_pan:
                hit = self._hit_test_item(event.position())
                if hit is not None and hit.item.anchor_frame is not None:
                    self.go_to_frame_requested.emit(int(hit.item.anchor_frame))
                    self.track_item_clicked.emit(hit.track_id, dict(hit.item.metadata))
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._media_drag_hit is not None:
            was_active = self._media_drag_active
            payload = self._media_drag_payload()
            source_index = self._media_drag_source_index
            target_index = self._media_drag_target_index
            self._reset_media_drag()
            if (
                was_active
                and source_index >= 0
                and target_index >= 0
                and target_index not in {source_index, source_index + 1}
            ):
                self.media_clip_reorder_requested.emit(payload)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _event_global_position(self, event: QMouseEvent) -> QPoint:
        global_position = getattr(event, "globalPosition", None)
        if callable(global_position):
            return global_position().toPoint()
        return event.globalPos()

    def leaveEvent(self, event) -> None:
        self.unsetCursor()
        self.setToolTip("")
        super().leaveEvent(event)
