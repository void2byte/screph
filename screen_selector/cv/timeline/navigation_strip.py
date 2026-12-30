from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPaintEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip

from ui_common.agent_glow import draw_agent_border, draw_agent_cursor

from .agent_marks import PlacedAgentMark, TimelineAgentMark, draw_agent_marks, place_agent_marks
from .time_projection import uses_source_clock
from .timeline_canvas import TimelineCanvas
from .compact_markers import compact_frame_landmarks


class TimelineNavigationStrip(TimelineCanvas):
    agent_mark_activated = Signal(str)  # the key of the agent whose mark was clicked

    _ACTION_CV_COLORS = {
        "muted": "#64748b",
        "neutral": "#475569",
        "info": "#38bdf8",
        "warning": "#f59e0b",
        "accent": "#a855f7",
        "success": "#22c55e",
        "danger": "#ef4444",
    }

    def __init__(self, thumbnail_source: object | None = None, parent=None):
        super().__init__(parent)
        self._thumbnail_source = thumbnail_source
        self._compact_mode = False
        self._collapsed = False
        self._clip_spans = ()
        self._agent_marks: tuple[TimelineAgentMark, ...] = ()
        self._scope_total_count = 0
        self._scope_hidden_playhead = False
        self._action_cv_pulse_on = False
        self._action_cv_pulse_timer = QTimer(self)
        self._action_cv_pulse_timer.setInterval(650)
        self._action_cv_pulse_timer.timeout.connect(self._toggle_action_cv_pulse)
        self._loading_pulse = 0
        self._loading_pulse_timer = QTimer(self)
        self._loading_pulse_timer.setInterval(180)
        self._loading_pulse_timer.timeout.connect(self._advance_loading_pulse)
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._update_compact_accessibility()

    def _has_annotation_source(self) -> bool:
        getter = getattr(self._thumbnail_source, "has_frame_annotation_source", None)
        return callable(getter) and getter()

    def _annotation_label_height(self) -> float:
        if not self._has_annotation_source():
            return 0.0
        return float(max(10, int(self.fontMetrics().height() * 0.82)) + 2)

    def _get_frame_annotation_summary(self, frame_index: int) -> str:
        getter = getattr(self._thumbnail_source, "get_frame_annotation_summary", None)
        if not callable(getter):
            return ""
        try:
            return str(getter(int(frame_index)) or "")
        except Exception:
            return ""

    def _frame_has_annotations(self, frame_index: int) -> bool:
        getter = getattr(self._thumbnail_source, "frame_has_annotations", None)
        if not callable(getter):
            return True
        try:
            return bool(getter(int(frame_index)))
        except Exception:
            return True

    def sizeHint(self) -> QSize:
        if self._collapsed:
            return QSize(320, self.fontMetrics().height() + 8)
        base = 44 if self._compact_mode else 60
        return QSize(320, base + int(self._annotation_label_height()))

    def set_collapsed(self, collapsed):
        self._collapsed = bool(collapsed)
        self.setMinimumHeight(self.sizeHint().height())
        if collapsed:
            self._loading_pulse_timer.stop()
            self._action_cv_pulse_timer.stop()
        self.updateGeometry()
        self.update()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self.updateGeometry()
        self.update()

    def _timeline_rect(self) -> QRectF:
        if self._collapsed:
            count_width = self.fontMetrics().horizontalAdvance(self._compact_count_text())
            return QRectF(12.0, 3.0, max(24.0, self.width() - 32.0 - count_width),
                          max(2.0, self.height() - 6.0))
        return QRectF(
            float(self._track_header_width or 12),
            3.0 if self._compact_mode else 4.0,
            max(1.0, self.width() - (self._track_header_width or 12) - 12.0),
            max(24.0, self.height() - (6.0 if self._compact_mode else 8.0)),
        )

    def _compact_count_text(self) -> str:
        shown = self._frame_projection.display_count
        if self._frame_projection.is_filtered:
            # "Frames: 1" beside "Frame 1 / 3" read as a contradiction; name the filter.
            total = max(self._scope_total_count, self._frame_count)
            return self.tr("Показано: {shown} из {total}").format(shown=shown, total=total)
        return self.tr("Кадров: {count}").format(count=shown)

    def _compact_landmarks(self, rect):
        start, end = self._effective_visible_range()
        first, last = self._frame_projection.position_range(start, end)
        if last < first:
            return None
        landmarks = compact_frame_landmarks(first, last, rect.width())
        return replace(landmarks, frames=tuple(self._frame_projection.frame_at_position(p) for p in landmarks.frames))

    def _selection_overlay_rect(self) -> QRectF:
        rect = self._timeline_rect()
        return rect if self._collapsed else rect.adjusted(0, self._ruler_height(), 0, 0)

    def _on_ruler(self, position: QPointF) -> bool:
        rect = self._timeline_rect()
        return (not self._collapsed and rect.contains(position)
                and position.y() <= rect.top() + self._ruler_height())

    def _on_insertion_cursor(self, position: QPointF) -> bool:
        # The short mark in the ruler has no drag handle over the thumbnails.
        if self._collapsed or self._cursor_accent != "gap":
            return False
        rect = self._timeline_rect()
        if not rect.contains(position) or self._agent_mark_at(position) is not None:
            return False
        cursor_x = self._cursor_line_x(rect)
        return cursor_x is not None and abs(position.x() - cursor_x) <= 5

    def _cursor_line_x(self, rect: QRectF) -> float | None:
        cursor_x = self.gap_x(self._cursor_gap)
        if cursor_x is None:
            return None
        return max(rect.left() + 1.0, min(cursor_x, rect.right() - 1.0))

    def _compact_count_rect(self) -> QRectF:
        rect = self._timeline_rect()
        return QRectF(rect.right() + 8.0, 0.0,
                      max(0.0, self.width() - rect.right() - 20.0), self.height())

    def set_frame_scope_summary(self, *, total_count: int, hidden_playhead: bool) -> None:
        """Describe the filtered view to assistive technology like the screen does."""
        summary = (max(0, int(total_count)), bool(hidden_playhead))
        if summary == (self._scope_total_count, self._scope_hidden_playhead):
            return
        self._scope_total_count, self._scope_hidden_playhead = summary
        self._update_compact_accessibility()

    def _update_compact_accessibility(self) -> None:
        self.setAccessibleName(self.tr("Таймлайн кадров"))
        shown = self._frame_projection.display_count
        total = max(self._scope_total_count, self._frame_count)
        counts = (
            self.tr("Показано кадров: {shown} из {total}.").format(shown=shown, total=total)
            if self._frame_projection.is_filtered
            else self.tr("Всего кадров: {count}.").format(count=total)
        )
        parts = [counts]
        if self._scope_hidden_playhead:
            parts.append(self.tr("Текущий кадр скрыт фильтром и не отмечен на ленте."))
        parts.append(self.tr(
            "Нажмите точку для перехода к кадру. "
            "При плотной последовательности увеличьте масштаб, чтобы видеть отдельные кадры."
        ))
        parts += [mark.description for mark in self._agent_marks]
        self.setAccessibleDescription(" ".join(parts))

    def set_frame_count(self, frame_count: int) -> None:
        super().set_frame_count(frame_count)
        self._update_compact_accessibility()

    def set_frame_projection(self, projection) -> None:
        super().set_frame_projection(projection)
        self._update_compact_accessibility()

    def changeEvent(self, event):
        if event.type() in {QEvent.Type.LanguageChange, QEvent.Type.FontChange}:
            self._update_compact_accessibility()
            if self._collapsed:
                self.setMinimumHeight(self.sizeHint().height())
            self.updateGeometry()
            self.update()
        super().changeEvent(event)

    def compact_navigation_snapshot(self) -> dict:
        """Read-only geometry for bounded Test Lab evidence; no thumbnail reads."""
        rect = self._timeline_rect()
        start, end = self._effective_visible_range()
        landmarks = self._compact_landmarks(rect)
        return {"collapsed": self._collapsed, "frame_count": self._frame_count,
                "count_text": self._compact_count_text(), "visible_start": start, "visible_end": end,
                "individual": landmarks.individual if landmarks else True,
                "count_rect": [self._compact_count_rect().x(), self._compact_count_rect().y(),
                               self._compact_count_rect().width(), self._compact_count_rect().height()],
                "markers": [{"frame": frame, "x": self._x_from_frame(frame),
                             "y": rect.center().y()} for frame in landmarks.frames] if landmarks else []}

    # -- agents

    def set_agent_marks(self, marks) -> None:
        """The frames the agents read. The strip keeps its frame, viewport and selection."""
        marks = tuple(marks)
        if marks != self._agent_marks:
            self._agent_marks = marks
            self._update_compact_accessibility()
            self.update()

    def placed_agent_marks(self) -> tuple[PlacedAgentMark, ...]:
        marks = [mark for mark in self._agent_marks if self._frame_projection.contains(mark.frame)]
        if not marks:
            return ()
        rect = self._timeline_rect()
        area = rect.adjusted(1, 0, -1, 0) if self._collapsed else rect.adjusted(
            2, self._ruler_height() + 4, -2, -2 - self._annotation_label_height())
        return place_agent_marks(marks, area, self._effective_visible_range(), self._agent_badge_center, self.font())

    def _agent_badge_center(self, mark: TimelineAgentMark, width: float) -> float:
        rect = self._timeline_rect()
        x = self._x_from_frame(mark.frame)
        if self._collapsed or self._pixels_per_frame(rect) < self._individual_cell_width(rect):
            # A centred badge would completely obscure the cursor on the compact strip.
            if mark.focused:
                delta = width / 2 + 5.
                return x + delta if x + delta + width / 2 <= rect.right() else x - delta
            return x
        cell = self.frame_marker_rect(mark.frame)
        space = (cell.width() - self._thumbnail_width(rect)) / 2
        if space >= width + 6.:
            return x + (self._thumbnail_width(rect) + width) / 2 + 3.
        return x

    def _agent_frame(self) -> int | None:
        start, end = self._effective_visible_range()
        return next((mark.frame for mark in self._agent_marks if mark.focused
                     and start <= mark.frame <= end and self._frame_projection.contains(mark.frame)), None)

    def _agent_mark_at(self, position) -> TimelineAgentMark | None:
        return next((item.mark for item in reversed(self.placed_agent_marks()) if item.rect.contains(position)), None)

    def _click_agent_mark(self, pressed, released, modifiers) -> bool:
        mark = self._agent_mark_at(released)
        if mark is None or modifiers != Qt.KeyboardModifier.NoModifier or self._agent_mark_at(pressed) != mark:
            return False
        self.agent_mark_activated.emit(mark.key)
        return True

    def _on_overlay_clicked(self, global_position, modifiers) -> None:
        position = self.mapFromGlobal(global_position)
        if not self._click_agent_mark(position, position, modifiers):
            super()._on_overlay_clicked(global_position, modifiers)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            mark = self._agent_mark_at(QPointF(event.pos()))
            if mark is not None:
                QToolTip.showText(event.globalPos(), mark.description, self)
                return True
        return super().event(event)

    def mouseReleaseEvent(self, event):
        # A press on a mark still starts a selection when the pointer moves on; only a click belongs to the mark.
        if (self._pending_left_press and event.button() == Qt.MouseButton.LeftButton
                and self._press_position is not None
                and self._click_agent_mark(self._press_position, event.position(), event.modifiers())):
            self._reset_pointer_interaction_state()
            event.accept()
            return
        # Pixel interpolation is intentionally coarse for a dense sequence.
        # A click on a displayed dot resolves its exact frame; a drag continues
        # through the existing range-selection path without snapping.
        if (self._collapsed and self._pending_left_press
                and event.button() == Qt.MouseButton.LeftButton and self._press_position is not None):
            for marker in self.compact_navigation_snapshot()["markers"]:
                center = QPointF(marker["x"], marker["y"])
                pressed, released = self._press_position - center, event.position() - center
                if pressed.manhattanLength() <= 6 and released.manhattanLength() <= 6:
                    self._click_frame(marker["frame"], event.modifiers())
                    self._reset_pointer_interaction_state()
                    event.accept()
                    return
        super().mouseReleaseEvent(event)

    def mousePressEvent(self, event):
        # The count is a read-only label rather than an extension of the seek
        # rail. Keep the small edge-marker hit allowance inside its gap.
        if (self._collapsed and event.button() == Qt.MouseButton.LeftButton
                and not self._timeline_rect().adjusted(-6, 0, 6, 0).contains(event.position())):
            event.ignore()
            return
        super().mousePressEvent(event)

    def set_clip_spans(self, items) -> None:
        spans = tuple((item.start_frame, item.end_frame, item.color) for item in items)
        if self._clip_spans != spans:
            self._clip_spans = spans
            self.update()

    def _draw_clip_spans(self, painter: QPainter, rect: QRectF) -> None:
        """A narrow colour rail below the ruler, also visible on the collapsed strip."""
        if not self._clip_spans or not self._frame_projection.display_count:
            return
        top = rect.bottom() - 3 if self._collapsed else rect.top() + self._ruler_height() + 1
        for start, end, color in self._clip_spans:
            first, last = self._frame_projection.position_range(start, end)
            if first > last:
                continue
            left = self._edge_x(self._frame_projection.frame_at_position(first))
            right = self._edge_x(self._frame_projection.frame_at_position(last) + 1)
            if right > left:
                painter.fillRect(QRectF(left, top, right - left, 3), QColor(color))

    def _draw_compact_navigation(self, painter: QPainter, rect: QRectF) -> None:
        palette = self.palette()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.mid())
        painter.drawRoundedRect(rect, 3.0, 3.0)
        self._draw_clip_spans(painter, rect)
        painter.setPen(palette.text().color())
        painter.drawText(self._compact_count_rect(), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         self._compact_count_text())
        if not self._frame_projection.display_count:
            return
        start, end = self._effective_visible_range()
        landmarks = self._compact_landmarks(rect)
        if landmarks is None:
            return
        if landmarks.individual:
            divider = QColor(palette.text().color())
            divider.setAlpha(140)
            painter.setPen(QPen(divider, 1.0))
            for next_frame in landmarks.frames[1:]:
                x = self._edge_x(next_frame)
                painter.drawLine(QPointF(x, rect.top() + 2), QPointF(x, rect.bottom() - 2))
        for frame in landmarks.frames:
            active = frame == self._current_frame
            painter.setPen(QPen(palette.highlight().color() if active else palette.text().color(), 1.5))
            painter.setBrush(palette.highlight() if active else palette.base())
            radius = 4.0 if active else 3.0
            painter.drawEllipse(QPointF(self._x_from_frame(frame), rect.center().y()), radius, radius)
        if self._frame_projection.contains(self._current_frame):
            painter.setPen(QPen(palette.highlight().color(), 2.0))
            x = self._x_from_frame(self._current_frame)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

    def _thumbnail_source_ready(self) -> bool:
        getter = getattr(self._thumbnail_source, "has_timeline_thumbnail_source", None)
        visibility_getter = getattr(
            self._thumbnail_source,
            "has_timeline_filmstrip_enabled",
            None,
        )
        return (
            callable(getter)
            and getter()
            and (not callable(visibility_getter) or visibility_getter())
        )

    def _thumbnail_height(self, rect: QRectF) -> int:
        return max(18, int(rect.height() - 2.0))

    def _thumbnail_width(self, rect: QRectF) -> int:
        height = max(18, self._thumbnail_height(rect) - int(self._ruler_height()))
        return max(28, int(round(height * (16.0 / 9.0))))

    def _tile_count(self, rect: QRectF) -> int:
        width = self._thumbnail_width(rect)
        gap = 1
        return max(1, int((rect.width() + gap) // (width + gap)))

    def _ruler_height(self) -> float:
        return float(self.fontMetrics().height() + 7)

    def _visible_span(self) -> int:
        start_frame, end_frame = self._effective_visible_range()
        return self._frame_projection.count_in_range(start_frame, end_frame)

    def _pixels_per_frame(self, rect: QRectF) -> float:
        return rect.width() / float(max(1, self._visible_span()))

    def _thumbnail_stride(self, rect: QRectF) -> float:
        return float(self._thumbnail_width(rect)) + 1.0

    def minimum_visible_frame_count(self) -> int:
        """Bound zoom by the expanded filmstrip, including while collapsed."""
        height = self.height() if not self._collapsed else (
            (44 if self._compact_mode else 60) + int(self._annotation_label_height())
        )
        rect = QRectF(0, 0, max(1, self.width() - (self._track_header_width or 12) - 12),
                      max(24, height - (6 if self._compact_mode else 8)))
        # Every visible frame owns a whole cell at least one thumbnail wide.
        return max(1, math.ceil(rect.width() / self._thumbnail_stride(rect)))

    def frame_marker_rect(self, frame_index: int) -> QRectF:
        """The frame's own cell, shared by focus, tiles and hover presentation."""
        if self._collapsed:
            return super().frame_marker_rect(frame_index)
        start, end = self._effective_visible_range()
        if not self._frame_projection.contains(frame_index) or not start <= frame_index <= end:
            return QRectF()
        rect = self._selection_overlay_rect()
        left = self._edge_x(frame_index)
        right = self._edge_x(frame_index + 1)
        return QRectF(left, rect.top() + 1, max(0, right - left), max(1, rect.height() - 2))

    def current_frame_rect(self) -> QRectF:
        return self.frame_marker_rect(self._current_frame)

    def _individual_cell_width(self, rect: QRectF) -> float:
        """The narrowest frame cell that still shows that frame's own image."""
        return max(40.0, self._thumbnail_width(rect) * 0.45)

    @staticmethod
    def _draw_thumbnail(painter: QPainter, tile_rect: QRectF, image: QImage, *, centered: bool = True) -> QRectF:
        """Draw the image with its proportions kept and return the exact painted bounds.

        The tile is filled with the middle of the image while at least half of
        it stays visible. A very different shape (a tall or a banner-like
        snip) is fitted inside whole: centred in a frame's own cell, or from
        the left edge where the tile starts a run of frames.
        """
        if image.width() <= 0 or image.height() <= 0 or tile_rect.width() <= 0 or tile_rect.height() <= 0:
            return QRectF()
        shape = (tile_rect.width() / tile_rect.height()) / (image.width() / image.height())
        if 0.5 <= shape <= 2.0:
            if shape < 1.0:  # the tile is narrower than the image: its sides are cut
                visible = image.width() * shape
                source = QRectF((image.width() - visible) / 2, 0, visible, image.height())
            else:
                visible = image.height() / shape
                source = QRectF(0, (image.height() - visible) / 2, image.width(), visible)
            painter.drawImage(tile_rect, image, source)
            return tile_rect
        scale = min(tile_rect.width() / image.width(), tile_rect.height() / image.height())
        width, height = image.width() * scale, image.height() * scale
        left = tile_rect.center().x() - width / 2 if centered else tile_rect.left()
        bounds = QRectF(left, tile_rect.center().y() - height / 2, width, height)
        painter.drawImage(bounds, image)
        return bounds

    def _frame_runs(self, rect: QRectF, first: int, last: int, stride: float) -> list[tuple[int, float, float]]:
        """Runs of whole frame cells, each at least one thumbnail wide.

        Returns ``(first frame, left, right)`` per run. Past individual scale
        one image stands for a run, so it starts at the boundary of the frame
        it shows and no image straddles a boundary between two runs.
        """
        projection = self._frame_projection
        start_frame, end_frame = self._effective_visible_range()
        runs: list[tuple[int, float, float]] = []
        if uses_source_clock(self._time_map, start_frame, end_frame, projection):
            # Cells follow presentation time: take frames up to the one that
            # reaches a thumbnail's width from the run's own boundary.
            frame = start_frame
            while frame <= end_frame:
                left = self._edge_x(frame)
                reach = self._frame_from_x(left + stride - 0.5) if left + stride < rect.right() else end_frame
                run_last = max(frame, min(end_frame, reach))
                runs.append((frame, left, self._edge_x(run_last + 1)))
                frame = run_last + 1
            return runs
        # Even cells: runs of one length start at multiples of that length, so
        # every image keeps its frame while the view scrolls.
        length = max(1, math.ceil((stride - 0.5) / max(1e-9, self._pixels_per_frame(rect))))
        position = (first // length) * length
        while position <= last:
            run_last = min(projection.display_count - 1, position + length - 1)
            runs.append((
                projection.frame_at_position(position),
                self._edge_x(projection.frame_at_position(position), bounded=False),
                self._edge_x(projection.frame_at_position(run_last) + 1, bounded=False),
            ))
            position += length
        return runs

    def _normalize_tick_step(self, raw_step: float) -> int:
        step = max(1, int(round(raw_step)))
        magnitude = 1
        while magnitude * 10 < step:
            magnitude *= 10
        for factor in (1, 2, 5, 10):
            candidate = magnitude * factor
            if candidate >= step:
                return candidate
        return magnitude * 10

    def _build_ruler_ticks(self, rect: QRectF) -> list[tuple[int, float, bool, str]]:
        start_frame, end_frame = self._effective_visible_range()
        first, last = self._frame_projection.position_range(start_frame, end_frame)
        if last < first:
            return []
        pixels_per_frame = max(0.001, self._pixels_per_frame(rect))
        major_step = self._normalize_tick_step(90.0 / pixels_per_frame)
        minor_step = max(1, major_step // 2)
        ticks: list[tuple[int, float, bool, str]] = []

        first_minor = (first // minor_step) * minor_step
        if first_minor < first:
            first_minor += minor_step
        # A tick marks the boundary before its frame, so the number that
        # follows it stands above that frame's own cell.
        for position in range(first_minor, last + 1, minor_step):
            frame_index = self._frame_projection.frame_at_position(position)
            x_pos = self._edge_x(frame_index)
            is_major = (
                frame_index == start_frame
                or frame_index == end_frame
                or position % major_step == 0
            )
            label = f"F{frame_index + 1}" if is_major else ""
            ticks.append((frame_index, x_pos, is_major, label))
        if not ticks or ticks[0][0] != start_frame:
            ticks.insert(0, (start_frame, self._edge_x(start_frame), True, f"F{start_frame + 1}"))
        if ticks[-1][0] != end_frame:
            ticks.append((end_frame, self._edge_x(end_frame), True, f"F{end_frame + 1}"))
        return ticks

    def _format_ruler_label(self, frame_index: int) -> str:
        if self._frame_count <= 0:
            return "0"
        total_digits = len(str(max(1, self._frame_count)))
        if self._time_map is not None:
            timing = self._time_map.frame_timing(frame_index)
            timestamp = self._timestamp_for_frame(frame_index)
            prefix = "≈" if timing.timestamp_quality == "derived_cfr" else ""
            if timestamp is None:
                return f"{frame_index + 1} · —"
            minutes, remainder = divmod(timestamp, 60_000)
            seconds, milliseconds = divmod(remainder, 1000)
            return f"{frame_index + 1} · {prefix}{minutes:02}:{seconds:02}.{milliseconds:03}"
        return str(frame_index + 1).zfill(total_digits)

    def _label_rect(
        self,
        x_pos: float,
        label: str,
        rect: QRectF,
        metrics: QFontMetrics,
    ) -> QRectF:
        label_width = float(metrics.horizontalAdvance(label) + 6)
        available_left = rect.left() + 2.0
        available_right = rect.right() - label_width - 2.0
        label_left = min(max(x_pos + 3.0, available_left), max(available_left, available_right))
        return QRectF(label_left, rect.top(), label_width, self._ruler_height() - 1.0)

    def _visible_ruler_labels(
        self,
        rect: QRectF,
        metrics: QFontMetrics | None = None,
    ) -> list[tuple[float, str, QRectF]]:
        font_metrics = metrics or QFontMetrics(self.font())
        visible_labels: list[tuple[float, str, QRectF]] = []
        # Nothing precedes the first number, so it is always shown.
        previous_right = float("-inf")
        for _frame_index, x_pos, is_major, label in self._build_ruler_ticks(rect):
            if not is_major:
                continue
            compact_label = self._format_ruler_label(_frame_index)
            label_rect = self._label_rect(x_pos, compact_label, rect, font_metrics)
            if label_rect.left() <= previous_right + 4.0:
                continue
            visible_labels.append((x_pos, compact_label, label_rect))
            previous_right = label_rect.right()
        return visible_labels

    def _draw_ruler(self, painter: QPainter, rect: QRectF) -> None:
        ruler_height = self._ruler_height()
        if ruler_height <= 0.0:
            return
        ruler_bottom = rect.top() + ruler_height
        label_positions = {
            round(x_pos, 3): (label, label_rect)
            for x_pos, label, label_rect in self._visible_ruler_labels(
                rect,
                QFontMetrics(painter.font()),
            )
        }
        for _frame_index, x_pos, is_major, label in self._build_ruler_ticks(rect):
            tick_top = rect.top() + (3.0 if is_major else 7.0)
            painter.setPen(QPen(self.palette().text().color() if is_major else self.palette().mid().color(), 1.0))
            painter.drawLine(QPointF(x_pos, tick_top), QPointF(x_pos, ruler_bottom))
            label_info = label_positions.get(round(x_pos, 3))
            if label and label_info:
                compact_label, label_rect = label_info
                painter.setPen(self.palette().text().color())
                painter.drawText(
                    label_rect,
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                    compact_label,
                )

    def _tile_frames(self, rect: QRectF) -> list[tuple[QRectF, int]]:
        start_frame, end_frame = self._effective_visible_range()
        if self._frame_projection.display_count <= 0:
            return []
        natural_tile_width = float(self._thumbnail_width(rect))
        stride = self._thumbnail_stride(rect)
        annotation_h = self._annotation_label_height()
        top = rect.top() + self._ruler_height() + 1.0
        height = max(18.0, rect.height() - self._ruler_height() - 2.0 - annotation_h)
        tiles: list[tuple[QRectF, int]] = []
        first, last = self._frame_projection.position_range(start_frame, end_frame)
        if last < first:
            return []
        if self._pixels_per_frame(rect) >= self._individual_cell_width(rect):
            # While a cell can show a legible image, every frame has its own:
            # the image sits in the frame's cell, under the frame's number.
            # Sparse sources leave space instead of repeating the same image.
            for position in range(first, last + 1):
                frame = self._frame_projection.frame_at_position(position)
                left, right = self._edge_x(frame), self._edge_x(frame + 1)
                width = min(natural_tile_width, max(1.0, right - left - 1))
                tiles.append((QRectF((left + right - width) / 2, top, width, height), frame))
            return tiles

        # One image per run of frames; the count stays bounded by viewport width.
        for frame, left, right in self._frame_runs(rect, first, last, stride):
            width = min(natural_tile_width, right - left - 1.0)
            if width >= 12.0:
                tiles.append((QRectF(left + 0.5, top, width, height), frame))
        return tiles

    def _schedule_thumbnail_prepare(self, reason: str) -> None:
        if self._collapsed:
            return
        scheduler = getattr(
            self._thumbnail_source,
            "schedule_timeline_thumbnail_prepare",
            None,
        )
        if callable(scheduler) and self._thumbnail_source_ready():
            scheduler(reason)

    def _get_thumbnail(self, frame_index: int, rect: QRectF) -> QImage | None:
        getter = getattr(self._thumbnail_source, "peek_timeline_thumbnail", None)
        if not callable(getter):
            return None
        return getter(
            frame_index,
            thumbnail_width=self._thumbnail_width(rect),
            thumbnail_height=self._thumbnail_height(rect),
        )

    def _build_playhead_head(self, x: float, top_y: float) -> QPolygonF:
        return QPolygonF(
            [
                QPointF(x, top_y),
                QPointF(x - 5.0, top_y + 7.0),
                QPointF(x + 5.0, top_y + 7.0),
            ]
        )

    def _action_cv_frame_highlights(self) -> dict[int, dict]:
        getter = getattr(self._thumbnail_source, "get_action_cv_frame_highlights", None)
        if not callable(getter):
            return {}
        try:
            payload = getter()
        except Exception:
            return {}
        if not isinstance(payload, dict):
            return {}
        highlights: dict[int, dict] = {}
        for frame_index, item in payload.items():
            if not isinstance(item, dict):
                continue
            try:
                highlights[int(frame_index)] = dict(item)
            except (TypeError, ValueError):
                continue
        return highlights

    def _toggle_action_cv_pulse(self) -> None:
        self._action_cv_pulse_on = not self._action_cv_pulse_on
        self.update()

    def _advance_loading_pulse(self) -> None:
        self._loading_pulse = (self._loading_pulse + 1) % 12
        self.update()

    def _sync_action_cv_pulse_timer(self, has_highlights: bool) -> None:
        if has_highlights:
            if not self._action_cv_pulse_timer.isActive():
                self._action_cv_pulse_on = True
                self._action_cv_pulse_timer.start()
            return
        if self._action_cv_pulse_timer.isActive():
            self._action_cv_pulse_timer.stop()
        if self._action_cv_pulse_on:
            self._action_cv_pulse_on = False

    def _sync_loading_pulse_timer(self, has_loading_tiles: bool) -> None:
        if has_loading_tiles:
            if not self._loading_pulse_timer.isActive():
                self._loading_pulse_timer.start()
            return
        if self._loading_pulse_timer.isActive():
            self._loading_pulse_timer.stop()
        if self._loading_pulse:
            self._loading_pulse = 0

    def _highlight_color(self, payload: dict) -> QColor:
        explicit = str(payload.get("color") or "").strip()
        token = str(payload.get("color_token") or "").strip()
        return QColor(explicit or self._ACTION_CV_COLORS.get(token, "#38bdf8"))

    def _draw_action_cv_frame_highlight(
        self,
        painter: QPainter,
        tile_rect: QRectF,
        payload: dict,
    ) -> None:
        color = self._highlight_color(payload)
        if not color.isValid():
            color = QColor("#38bdf8")
        fill = QColor(color)
        fill.setAlpha(58 if self._action_cv_pulse_on else 34)
        stroke = QColor(color)
        stroke.setAlpha(255 if self._action_cv_pulse_on else 215)
        highlight_rect = tile_rect.adjusted(1.0, 1.0, -1.0, -1.0)
        if highlight_rect.width() <= 2.0 or highlight_rect.height() <= 2.0:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(stroke, 2.0 if self._action_cv_pulse_on else 1.35))
        painter.setBrush(fill)
        painter.drawRoundedRect(highlight_rect, 3.0, 3.0)

        marker_width = min(max(9.0, highlight_rect.width() * 0.2), 22.0)
        marker_rect = QRectF(
            highlight_rect.left() + 2.0,
            highlight_rect.top() + 2.0,
            marker_width,
            3.0,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(stroke)
        painter.drawRoundedRect(marker_rect, 1.5, 1.5)
        painter.restore()

    def _thumbnail_load_state(self, frame_index: int) -> str:
        state_getter = getattr(self._thumbnail_source, "get_external_frame_state", None)
        if callable(state_getter):
            try:
                payload = state_getter(int(frame_index))
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                state = str(payload.get("state") or "")
                if state in {"queued", "decoding"}:
                    return "loading"
                if state == "failed":
                    return "failed"
        loading_getter = getattr(
            self._thumbnail_source,
            "is_timeline_frame_loading",
            None,
        )
        if callable(loading_getter):
            try:
                if loading_getter(int(frame_index)):
                    return "loading"
            except Exception:
                return "unknown"
        error_getter = getattr(self._thumbnail_source, "get_timeline_frame_error", None)
        if callable(error_getter):
            try:
                if str(error_getter(int(frame_index)) or ""):
                    return "failed"
            except Exception:
                return "unknown"
        return "unknown"

    def _draw_missing_thumbnail(self, painter: QPainter, tile_rect: QRectF) -> None:
        painter.fillRect(tile_rect, self.palette().alternateBase())
        painter.setPen(self.palette().mid().color())
        painter.drawLine(tile_rect.topLeft(), tile_rect.bottomRight())
        painter.drawLine(tile_rect.topRight(), tile_rect.bottomLeft())

    def _draw_loading_thumbnail(self, painter: QPainter, tile_rect: QRectF) -> None:
        painter.fillRect(tile_rect, self.palette().base())
        stripe_color = QColor(self.palette().highlight().color())
        stripe_color.setAlpha(58)
        painter.setPen(QPen(stripe_color, 1.4))
        offset = (self._loading_pulse * 3) % 18
        x_pos = tile_rect.left() - tile_rect.height() + float(offset)
        while x_pos < tile_rect.right():
            painter.drawLine(
                QPointF(x_pos, tile_rect.bottom()),
                QPointF(x_pos + tile_rect.height(), tile_rect.top()),
            )
            x_pos += 18.0

        bar_rect = QRectF(
            tile_rect.left() + 3.0,
            tile_rect.bottom() - 5.0,
            max(4.0, tile_rect.width() - 6.0),
            2.0,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        base = QColor(self.palette().highlight().color())
        base.setAlpha(130)
        painter.setBrush(base)
        painter.drawRoundedRect(bar_rect, 1.0, 1.0)
        segment_width = max(8.0, bar_rect.width() * 0.28)
        segment_left = bar_rect.left() + (
            (bar_rect.width() + segment_width)
            * (self._loading_pulse / 11.0)
            - segment_width
        )
        segment_rect = QRectF(segment_left, bar_rect.top(), segment_width, bar_rect.height())
        segment_rect = segment_rect.intersected(bar_rect)
        if segment_rect.width() > 1.0:
            painter.setBrush(self.palette().highlight())
            painter.drawRoundedRect(segment_rect, 1.0, 1.0)

    def _draw_failed_thumbnail(self, painter: QPainter, tile_rect: QRectF) -> None:
        painter.fillRect(tile_rect, self.palette().base())
        painter.setPen(QPen(QColor("#ef4444"), 1.2))
        painter.drawLine(tile_rect.topLeft(), tile_rect.bottomRight())
        painter.drawLine(tile_rect.topRight(), tile_rect.bottomLeft())
        corner = QRectF(tile_rect.left() + 2.0, tile_rect.top() + 2.0, 7.0, 7.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ef4444"))
        painter.drawEllipse(corner)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._schedule_thumbnail_prepare("navigation_resize")

    def _draw_annotation_labels(
        self,
        painter: QPainter,
        tiles: list[tuple[QRectF, int]],
        rect: QRectF,
    ) -> None:
        """Draw short annotation description below each filmstrip thumbnail."""
        font = painter.font()
        px = font.pixelSize()
        font.setPixelSize(max(8, int(px * 0.78)) if px > 0 else 9)
        painter.save()
        painter.setFont(font)
        metrics = QFontMetrics(font)
        label_h = float(metrics.height())
        painter.setClipRect(rect.adjusted(1.0, 1.0, -1.0, -1.0))
        for tile_rect, frame_index in tiles:
            label = self._get_frame_annotation_summary(frame_index)
            if not label:
                continue
            max_w = max(20.0, tile_rect.width() - 2.0)
            elided = metrics.elidedText(
                label, Qt.TextElideMode.ElideRight, int(max_w),
            )
            label_rect = QRectF(
                tile_rect.left(),
                tile_rect.bottom() + 1.0,
                tile_rect.width(),
                label_h + 1.0,
            )
            # The muted state comes from the provider, not from translated text.
            painter.setPen(
                QColor("#a78bfa") if self._frame_has_annotations(frame_index)
                else QColor("#64748b"),
            )
            painter.drawText(
                label_rect,
                int(
                    Qt.AlignmentFlag.AlignHCenter
                    | Qt.AlignmentFlag.AlignTop
                ),
                elided,
            )
        painter.restore()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            rect = self._timeline_rect()
            agent = self._agent_frame()
            if self._collapsed:
                self._draw_compact_navigation(painter, rect)
                if agent is not None:
                    draw_agent_cursor(painter, rect, self._x_from_frame(agent))
                draw_agent_marks(painter, self.placed_agent_marks(), self.palette(), self.font())
                return
            action_cv_highlights = self._action_cv_frame_highlights()
            self._sync_action_cv_pulse_timer(bool(action_cv_highlights))
            painter.fillRect(self.rect(), self.palette().window())
            painter.setPen(QPen(self.palette().mid().color(), 1.0))
            painter.setBrush(self.palette().base())
            painter.drawRoundedRect(rect, 6.0, 6.0)
            if self._track_header_width:
                painter.setPen(self.palette().text().color())
                painter.drawText(QRectF(8, rect.top(), self._track_header_width - 16, rect.height()),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.tr("Кадры"))
            self._draw_ruler(painter, rect)

            tiles = self._tile_frames(rect)
            agent_tile = QRectF()
            if self._frame_count > 0 and self._thumbnail_source_ready():
                has_loading_tiles = any(
                    self._thumbnail_load_state(frame_index) == "loading"
                    for _tile_rect, frame_index in tiles
                )
                self._sync_loading_pulse_timer(has_loading_tiles)
                painter.setClipRect(rect.adjusted(1.0, 1.0, -1.0, -1.0))
                individual = self._pixels_per_frame(rect) >= self._individual_cell_width(rect)
                for tile_rect, frame_index in tiles:
                    painted = tile_rect  # A loading tile already has its own bounds at individual scale.
                    image = self._get_thumbnail(frame_index, rect)
                    if image is not None and not image.isNull():
                        painted = self._draw_thumbnail(painter, tile_rect, image, centered=individual)
                    else:
                        state = self._thumbnail_load_state(frame_index)
                        if state == "loading":
                            self._draw_loading_thumbnail(painter, tile_rect)
                        elif state == "failed":
                            self._draw_failed_thumbnail(painter, tile_rect)
                        else:
                            self._draw_missing_thumbnail(painter, tile_rect)
                    if individual and frame_index == agent:
                        agent_tile = painted
                painter.setClipping(False)
            else:
                self._sync_loading_pulse_timer(False)

            self._draw_clip_spans(painter, rect)
            if self._frame_count > 0 and action_cv_highlights:
                painter.setClipRect(rect.adjusted(1.0, 1.0, -1.0, -1.0))
                for tile_rect, frame_index in tiles:
                    payload = action_cv_highlights.get(int(frame_index))
                    if payload:
                        self._draw_action_cv_frame_highlight(painter, tile_rect, payload)
                painter.setClipping(False)

            if self._frame_count > 0 and self._has_annotation_source() and tiles:
                self._draw_annotation_labels(painter, tiles, rect)
            self._draw_hidden_frames(painter, rect)

            if self._selection_ranges and self._frame_count > 0:
                for selection_start, selection_end, is_draft in self._selection_ranges:
                    if self._selection_rect(selection_start, selection_end).isEmpty():
                        continue
                    first, last = self._frame_projection.position_range(selection_start, selection_end)
                    selection_left = self._edge_x(self._frame_projection.frame_at_position(first))
                    selection_right = self._edge_x(self._frame_projection.frame_at_position(last) + 1)
                    selection_rect = QRectF(
                        min(selection_left, selection_right),
                        rect.top() + self._ruler_height() + 1.0,
                        max(6.0, abs(selection_right - selection_left)),
                        max(1.0, rect.height() - self._ruler_height() - 2.0),
                    )
                    painter.setPen(QPen(QColor("#22c55e"), 1.0))
                    painter.setBrush(QColor(34, 197, 94, 70 if is_draft else 110))
                    painter.drawRoundedRect(selection_rect, 4.0, 4.0)

            self._draw_frame_focus(painter, rect)
            if agent is not None:
                if agent_tile.width() >= 16. and agent_tile.height() >= 10.:
                    draw_agent_border(painter, agent_tile, 6.)
                else:
                    draw_agent_cursor(painter, self._selection_overlay_rect(), self._x_from_frame(agent))
            draw_agent_marks(painter, self.placed_agent_marks(), self.palette(), self.font())
            self._draw_insertion_cursor(painter, rect)

    def hidden_gaps(self) -> tuple[tuple[float, int], ...]:
        """Boundaries of the visible cells behind which the filter hides frames, with their number."""
        projection, rect = self._frame_projection, self._timeline_rect()
        first, last = projection.position_range(*self._effective_visible_range())
        if (not projection.is_filtered or last < first
                or self._pixels_per_frame(rect) < self._individual_cell_width(rect)):
            return ()
        total = max(self._scope_total_count, self._frame_count)
        gaps = []
        for position in range(first, last + 2):
            before = projection.frame_at_position(position - 1) if position else -1
            after = projection.frame_at_position(position) if position < projection.display_count else total
            if after - before > 1:
                edge = self._edge_x(after if position <= last else before + 1)
                gaps.append((edge, after - before - 1))
        return tuple(gaps)

    def _draw_hidden_frames(self, painter: QPainter, rect: QRectF) -> None:
        """Say on the strip itself where the filter hides frames and how many."""
        if self._collapsed or not self._frame_projection.is_filtered:
            return
        body = rect.adjusted(1, self._ruler_height() + 1, -1, -1)
        total = max(self._scope_total_count, self._frame_count)
        if not self._frame_projection.display_count:
            if total:
                painter.setPen(self.palette().text().color())
                painter.drawText(body, Qt.AlignmentFlag.AlignCenter,
                                 self.tr("Кадров с разметкой нет, скрыты все: {count}").format(count=total))
            return
        metrics = self.fontMetrics()
        cell_width = self._pixels_per_frame(rect)
        for x, count in self.hidden_gaps():
            line = self.palette().text().color()
            painter.setPen(QPen(line, 1.2, Qt.PenStyle.DashLine))
            line_x = max(body.left(), min(x, body.right()))
            painter.drawLine(QPointF(line_x, body.top()), QPointF(line_x, body.bottom()))
            text = self.tr("скрыто {count}").format(count=count)
            if metrics.horizontalAdvance(text) + 12 > cell_width * 0.6:
                text = f"+{count}"
            width, height = metrics.horizontalAdvance(text) + 12.0, metrics.height() + 4.0
            left = max(body.left() + 2, min(x - width / 2, body.right() - width - 2))
            badge = QRectF(left, body.center().y() - height / 2, width, height)
            painter.setBrush(self.palette().window())
            painter.setPen(QPen(line, 1.0))
            painter.drawRoundedRect(badge, height / 2, height / 2)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def cursor_presentation(self) -> dict:
        """Read-only geometry of the frame focus and the cursor between frames."""
        cell = self.frame_marker_rect(self._current_frame)
        return {"gap": self._cursor_gap, "accent": self._cursor_accent,
                "cursor_x": self.gap_x(self._cursor_gap), "current_frame": self._current_frame,
                "cell": None if cell.isEmpty() else [cell.left(), cell.top(), cell.width(), cell.height()]}

    def _draw_frame_focus(self, painter: QPainter, rect: QRectF) -> None:
        """Mark the current frame; the accent is on it unless a boundary was chosen."""
        if not (self._frame_projection.contains(self._current_frame)
                and self._visible_start_frame <= self._current_frame <= self._visible_end_frame):
            return
        accented = self._cursor_accent != "gap"
        focus_rect = self.frame_marker_rect(self._current_frame).intersected(rect)
        focus_color = QColor(self.palette().highlight().color())
        focus_fill = QColor(focus_color)
        focus_fill.setAlpha(38 if accented else 14)
        if not accented:
            focus_color.setAlpha(130)
        width = 2.5 if accented else 1.2
        painter.setPen(QPen(focus_color, width))
        painter.setBrush(focus_fill)
        if focus_rect.width() > 3:
            inset = width / 2.0
            painter.drawRect(focus_rect.adjusted(inset, inset, -inset, -inset))
        else:
            painter.drawLine(focus_rect.topLeft(), focus_rect.bottomLeft())

    def _draw_insertion_cursor(self, painter: QPainter, rect: QRectF) -> None:
        """Draw the cursor on its boundary between frames.

        It is always present. A boundary chosen on the ruler gets a bright
        line across the whole strip; after a frame was chosen the cursor
        stays as a thin mark in the ruler at that frame's right edge.
        """
        cursor_x = self._cursor_line_x(rect)
        if cursor_x is None:
            return
        accented = self._cursor_accent == "gap"
        color = QColor(self.palette().highlight().color())
        if not accented:
            color.setAlpha(170)
        painter.setPen(QPen(color, 2.6 if accented else 1.2))
        bottom = rect.bottom() - 1.0 if accented else rect.top() + self._ruler_height()
        painter.drawLine(QPointF(cursor_x, rect.top()), QPointF(cursor_x, bottom))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(self._build_playhead_head(cursor_x, rect.top() + 1.0))
