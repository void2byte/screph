from __future__ import annotations

from importlib import import_module
from importlib.util import find_spec

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QRegion
from PySide6.QtWidgets import QWidget


class TimelineSelectionNativeOverlay(QWidget):
    region_preview_changed = Signal(int, int)
    region_change_finished = Signal(int, int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        if find_spec("pyqtgraph") is None:
            raise RuntimeError(
                "Advanced timeline requires 'pyqtgraph' for native interval editing."
            )
        self._pg = import_module("pyqtgraph")
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._frame_count = 0
        self._plot_widget = self._pg.PlotWidget(self)
        self._plot_widget.setMenuEnabled(False)
        self._plot_widget.hideButtons()
        self._plot_widget.setMouseEnabled(x=False, y=False)
        self._plot_widget.setBackground(None)
        self._plot_widget.setFrameStyle(0)
        self._plot_widget.getPlotItem().hideAxis("left")
        self._plot_widget.getPlotItem().hideAxis("bottom")
        self._plot_widget.getViewBox().setDefaultPadding(0.0)
        self._plot_widget.getViewBox().setMouseEnabled(x=False, y=False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._region_item = None
        self._syncing_region = False
        self.hide()

    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        self._update_view_range()

    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self._visible_start_frame = int(start_frame)
        self._visible_end_frame = int(end_frame)
        self._update_view_range()

    def update_timeline_rect(self, rect: QRectF) -> None:
        left = int(round(rect.left()))
        top = int(round(rect.top()))
        width = max(1, int(round(rect.width())))
        height = max(1, int(round(rect.height())))
        self.setGeometry(left, top, width, height)
        self._plot_widget.setGeometry(0, 0, width, height)

    def set_active_interval(
        self,
        start_frame: int | None,
        end_frame: int | None,
        is_draft: bool,
    ) -> None:
        if start_frame is None or end_frame is None or self._frame_count <= 0:
            self._clear_region()
            self.clearMask()
            self.hide()
            return

        region = [float(min(start_frame, end_frame)), float(max(start_frame, end_frame))]
        pen = self._pg.mkPen(QColor("#22c55e"), width=1)
        hover_pen = self._pg.mkPen(QColor("#4ade80"), width=1)
        brush = self._pg.mkBrush(QColor(34, 197, 94, 70 if is_draft else 110))
        hover_brush = self._pg.mkBrush(QColor(34, 197, 94, 90 if is_draft else 130))
        if self._region_item is None:
            self._region_item = self._pg.LinearRegionItem(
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
        self._update_interaction_mask(region)
        self.show()
        self.raise_()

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

    def _update_view_range(self) -> None:
        end_frame = max(self._visible_start_frame, self._visible_end_frame)
        self._plot_widget.setXRange(
            float(self._visible_start_frame),
            float(end_frame if end_frame > self._visible_start_frame else self._visible_start_frame + 1),
            padding=0.0,
        )
        self._plot_widget.setYRange(0.0, 1.0, padding=0.0)

    def _on_region_changed(self, *_args) -> None:
        if self._syncing_region or self._region_item is None:
            return
        start_frame, end_frame = self._region_to_frames(self._region_item.getRegion())
        self.region_preview_changed.emit(start_frame, end_frame)
        self._update_interaction_mask([float(start_frame), float(end_frame)])

    def _on_region_change_finished(self, *_args) -> None:
        if self._syncing_region or self._region_item is None:
            return
        start_frame, end_frame = self._region_to_frames(self._region_item.getRegion())
        self.region_change_finished.emit(start_frame, end_frame)
        self._update_interaction_mask([float(start_frame), float(end_frame)])

    def _region_to_frames(self, region: tuple[float, float] | list[float]) -> tuple[int, int]:
        start_value = int(round(min(region[0], region[1])))
        end_value = int(round(max(region[0], region[1])))
        if self._frame_count <= 0:
            return 0, 0
        return (
            max(0, min(start_value, self._frame_count - 1)),
            max(0, min(end_value, self._frame_count - 1)),
        )

    def _update_interaction_mask(self, region: list[float]) -> None:
        if self.width() <= 0 or self.height() <= 0:
            return
        start_frame, end_frame = self._region_to_frames(region)
        start_x = self._frame_to_x(start_frame)
        end_x = self._frame_to_x(end_frame)
        left = int(round(min(start_x, end_x))) - 10
        right = int(round(max(start_x, end_x))) + 10
        bounded_left = max(0, left)
        bounded_right = min(self.width(), max(bounded_left + 1, right))
        self.setMask(
            QRegion(QRect(bounded_left, 0, bounded_right - bounded_left, self.height()))
        )

    def _frame_to_x(self, frame_index: int) -> float:
        if self._frame_count <= 1:
            return 0.0
        visible_start = float(self._visible_start_frame)
        visible_end = float(max(self._visible_start_frame + 1, self._visible_end_frame))
        if visible_end <= visible_start:
            return 0.0
        ratio = max(
            0.0,
            min((float(frame_index) - visible_start) / (visible_end - visible_start), 1.0),
        )
        return ratio * float(self.width())
