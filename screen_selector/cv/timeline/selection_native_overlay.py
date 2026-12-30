from __future__ import annotations

from importlib.util import find_spec

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QRegion
from PySide6.QtWidgets import QWidget
from .time_projection import frame_for_time_ratio, frame_ratio_for_time_map
from .frame_projection import TimelineFrameProjection


class TimelineSelectionNativeOverlay(QWidget):
    region_preview_changed = Signal(int, int)
    region_change_finished = Signal(int, int)
    context_menu_requested = Signal(object)
    clicked = Signal(object, object)  # global position, keyboard modifiers: a press which moved nothing

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        if find_spec("pyqtgraph") is None:
            raise RuntimeError(
                "Advanced timeline requires 'pyqtgraph' for native interval editing."
            )
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._frame_count = 0
        self._frame_projection = TimelineFrameProjection(0)
        self._time_map = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._plot_widget = None
        self._region_item = None
        self._syncing_region = False
        self._emitting_region_preview = False
        self._active_start_frame: int | None = None
        self._active_end_frame: int | None = None
        self._active_is_draft = False
        self._press_position = None
        self.installEventFilter(self)
        self.hide()

    def _create_plot(self) -> None:
        from pyqtgraph import PlotWidget

        self._plot_widget = PlotWidget(self)
        self._plot_widget.setGeometry(self.rect())
        self._plot_widget.setMenuEnabled(False)
        self._plot_widget.hideButtons()
        self._plot_widget.setMouseEnabled(x=False, y=False)
        self._plot_widget.setBackground(None)
        self._plot_widget.setFrameStyle(0)
        self._plot_widget.setStyleSheet("background: transparent; border: none;")
        self._plot_widget.setAutoFillBackground(False)
        self._plot_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._plot_widget.viewport().setAutoFillBackground(False)
        self._plot_widget.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._plot_widget.getPlotItem().hideAxis("left")
        self._plot_widget.getPlotItem().hideAxis("bottom")
        self._plot_widget.getViewBox().setDefaultPadding(0.0)
        self._plot_widget.getViewBox().setMouseEnabled(x=False, y=False)
        self._plot_widget.installEventFilter(self)
        self._plot_widget.viewport().installEventFilter(self)

    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        if not self._frame_projection.is_filtered:
            self._frame_projection = TimelineFrameProjection(self._frame_count)
        self._update_view_range()

    def set_frame_projection(self, projection):
        self._frame_projection = projection
        self._frame_count = projection.frame_count
        self._update_view_range()

    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self._visible_start_frame = int(start_frame)
        self._visible_end_frame = int(end_frame)
        self._update_view_range()

    def set_time_map(self, time_map) -> None:
        if time_map is self._time_map:
            return
        self._time_map = time_map
        self._update_view_range()

    def _plot_value_for_frame(self, frame):
        start, end = self._visible_start_frame, self._visible_end_frame
        ratio = frame_ratio_for_time_map(self._time_map, start, end, frame, bounded=False,
                                         projection=self._frame_projection)
        return start + ratio * max(1, end - start)

    def _plot_value_for_edge(self, frame_edge):
        """Plot coordinate of the boundary before ``frame_edge``."""
        start, end = self._visible_start_frame, self._visible_end_frame
        ratio = frame_ratio_for_time_map(self._time_map, start, end, frame_edge, edge=True,
                                         bounded=False, projection=self._frame_projection)
        return start + ratio * max(1, end - start)

    def _plot_region_for_frames(self, first_frame, last_frame):
        """An interval covers whole frames: boundary before the first to after the last."""
        return [self._plot_value_for_edge(first_frame), self._plot_value_for_edge(last_frame + 1)]

    def update_timeline_rect(self, rect: QRectF) -> None:
        left = int(round(rect.left()))
        top = int(round(rect.top()))
        width = max(1, int(round(rect.width())))
        height = max(1, int(round(rect.height())))
        self.setGeometry(left, top, width, height)
        if self._plot_widget is not None:
            self._plot_widget.setGeometry(self.rect())
        self._update_view_range()

    def set_active_interval(
        self,
        start_frame: int | None,
        end_frame: int | None,
        is_draft: bool,
    ) -> None:
        if start_frame is None or end_frame is None or not self._frame_projection.display_count:
            self._active_start_frame = None
            self._active_end_frame = None
            self._active_is_draft = False
            self._clear_region()
            self.clearMask()
            self.hide()
            return

        self._active_start_frame = int(min(start_frame, end_frame))
        self._active_end_frame = int(max(start_frame, end_frame))
        self._active_is_draft = bool(is_draft)
        if self._emitting_region_preview:
            return
        bounds = self._display_active_bounds()
        if bounds is None:
            self._clear_region()
            self.hide()
            return
        # A plain timeline does not need a graphics scene. Build it on the
        # first actual interval, including a draft received during a drag.
        import pyqtgraph as pg

        if self._plot_widget is None:
            self._create_plot()
        region = self._plot_region_for_frames(bounds[0], bounds[1])
        pen = pg.mkPen(QColor("#22c55e"), width=1)
        hover_pen = pg.mkPen(QColor("#4ade80"), width=1)
        brush = pg.mkBrush(QColor(34, 197, 94, 70 if is_draft else 110))
        hover_brush = pg.mkBrush(QColor(34, 197, 94, 90 if is_draft else 130))
        if self._region_item is None:
            self._region_item = pg.LinearRegionItem(
                values=region,
                orientation="vertical",
                movable=False,
                swapMode="sort",
                pen=pen,
                hoverPen=hover_pen,
                brush=brush,
                hoverBrush=hover_brush,
            )
            self._region_item.sigRegionChanged.connect(self._on_region_changed)
            self._region_item.sigRegionChangeFinished.connect(
                self._on_region_change_finished
            )
            self._plot_widget.addItem(self._region_item)
        else:
            self._syncing_region = True
            self._region_item.setRegion(region)
            self._syncing_region = False

        self._apply_region_style(
            pen=pen,
            hover_pen=hover_pen,
            brush=brush,
            hover_brush=hover_brush,
        )
        self._region_item.setMovable(not is_draft)
        self._update_view_range()
        self.raise_()

    def eventFilter(self, watched: object, event: object) -> bool:
        if (
            event is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and getattr(event, "button", lambda: None)() == Qt.MouseButton.RightButton
        ):
            if (
                self._active_start_frame is not None
                and self._active_end_frame is not None
                and not self._active_is_draft
            ):
                global_position_getter = getattr(event, "globalPosition", None)
                if callable(global_position_getter):
                    global_position = global_position_getter()
                else:
                    fallback_global_position = getattr(
                        event,
                        "globalPos",
                        lambda: self.mapToGlobal(self.rect().center()),
                    )
                    global_position = fallback_global_position()
                self.context_menu_requested.emit(global_position)
                accept = getattr(event, "accept", None)
                if callable(accept):
                    accept()
                return True
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._press_position = event.globalPosition()
        elif event.type() == QEvent.Type.MouseButtonRelease and self._press_position is not None:
            moved, self._press_position = event.globalPosition() - self._press_position, None
            if moved.manhattanLength() < 3 and not self._active_is_draft:
                self.clicked.emit(event.globalPosition(), event.modifiers())
        return super().eventFilter(watched, event)

    def _apply_region_style(self, *, pen, hover_pen, brush, hover_brush) -> None:
        if self._region_item is None:
            return
        self._region_item.setBrush(brush)
        self._region_item.setHoverBrush(hover_brush)
        for line in getattr(self._region_item, "lines", ()):
            set_pen = getattr(line, "setPen", None)
            if callable(set_pen):
                set_pen(pen)
            set_hover_pen = getattr(line, "setHoverPen", None)
            if callable(set_hover_pen):
                set_hover_pen(hover_pen)

    def _clear_region(self) -> None:
        if self._region_item is None:
            return
        self._plot_widget.removeItem(self._region_item)
        self._region_item = None

    def _display_active_bounds(self):
        if self._active_start_frame is None or self._active_end_frame is None:
            return None
        first, last = self._frame_projection.position_range(self._active_start_frame, self._active_end_frame)
        if last < first:
            return None
        return self._frame_projection.frame_at_position(first), self._frame_projection.frame_at_position(last)

    def _update_view_range(self) -> None:
        if self._emitting_region_preview:
            return
        if self._plot_widget is None:
            return
        end_frame = max(self._visible_start_frame, self._visible_end_frame)
        self._plot_widget.setXRange(
            float(self._visible_start_frame),
            float(end_frame if end_frame > self._visible_start_frame else self._visible_start_frame + 1),
            padding=0.0,
        )
        self._plot_widget.setYRange(0.0, 1.0, padding=0.0)
        if self._active_start_frame is not None and self._active_end_frame is not None:
            bounds = self._display_active_bounds()
            if bounds is None:
                self.hide()
                return
            region = self._plot_region_for_frames(bounds[0], bounds[1])
            if self._region_item is not None:
                self._syncing_region = True
                try:
                    self._region_item.setRegion(region)
                finally:
                    self._syncing_region = False
            self._update_interaction_mask(
                region, frame_bounds=(self._active_start_frame, self._active_end_frame)
            )

    def _on_region_changed(self, *_args) -> None:
        if self._syncing_region or self._region_item is None:
            return
        start_frame, end_frame = self._region_to_frames(self._region_item.getRegion())
        self._emitting_region_preview = True
        try:
            self.region_preview_changed.emit(start_frame, end_frame)
        finally:
            self._emitting_region_preview = False
        self._update_interaction_mask(self._region_item.getRegion(), frame_bounds=(start_frame, end_frame))

    def _on_region_change_finished(self, *_args) -> None:
        if self._syncing_region or self._region_item is None:
            return
        start_frame, end_frame = self._region_to_frames(self._region_item.getRegion())
        self.region_change_finished.emit(start_frame, end_frame)
        self._update_interaction_mask(self._region_item.getRegion(), frame_bounds=(start_frame, end_frame))

    def _region_to_frames(self, region: tuple[float, float] | list[float]) -> tuple[int, int]:
        start, end = self._visible_start_frame, self._visible_end_frame
        span = max(1, end - start)
        # The region edges lie on frame boundaries: step inside the first and
        # the last covered cell before asking which frame holds the position.
        low, high = (min(region) - start) / span, (max(region) - start) / span
        inset = min(1e-6, max(0.0, (high - low) / 4))
        start_value = frame_for_time_ratio(self._time_map, start, end, low + inset, bounded=False,
                                          projection=self._frame_projection)
        end_value = frame_for_time_ratio(self._time_map, start, end, high - inset, bounded=False,
                                        projection=self._frame_projection)
        if self._frame_count <= 0:
            return 0, 0
        return (
            max(0, min(start_value, self._frame_count - 1)),
            max(0, min(end_value, self._frame_count - 1)),
        )

    def _update_interaction_mask(self, region: list[float], *, frame_bounds=None) -> None:
        if self.width() <= 0 or self.height() <= 0:
            return
        start_frame, end_frame = frame_bounds if frame_bounds is not None else self._region_to_frames(region)
        if (
            not self._frame_projection.count_in_range(start_frame, end_frame)
            or end_frame < self._visible_start_frame
            or start_frame > self._visible_end_frame
        ):
            self.hide()
            return
        start_x = self._edge_to_x(start_frame)
        end_x = self._edge_to_x(end_frame + 1)
        left = int(round(min(start_x, end_x))) - 10
        right = int(round(max(start_x, end_x))) + 10
        bounded_left = max(0, left)
        bounded_right = min(self.width(), max(bounded_left + 1, right))
        self.setMask(
            QRegion(QRect(bounded_left, 0, bounded_right - bounded_left, self.height()))
        )
        self.show()

    def _frame_to_x(self, frame_index: int) -> float:
        if self._frame_count <= 0:
            return 0.0
        ratio = frame_ratio_for_time_map(self._time_map, self._visible_start_frame,
                                         self._visible_end_frame, frame_index,
                                         projection=self._frame_projection)
        return ratio * float(self.width())

    def _edge_to_x(self, frame_edge: int) -> float:
        if self._frame_count <= 0:
            return 0.0
        ratio = frame_ratio_for_time_map(self._time_map, self._visible_start_frame,
                                         self._visible_end_frame, frame_edge, edge=True,
                                         projection=self._frame_projection)
        return ratio * float(self.width())
