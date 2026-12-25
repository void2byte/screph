"""Embedded pixel-exact magnifier for selector image inspection."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.magnifier_zoom import (
    MagnifierZoomSettings,
)
from screen_selector.selector.domain.pixel_probe import PixelProbe
from screen_selector.selector.application.magnifier_overlay_provider import (
    MagnifierOverlaySnapshot,
)
from screen_selector.selector.ui.canvas.rendering.pixel_grid_renderer import (PixelGridRenderer)


@dataclass(frozen=True, slots=True)
class MagnifierMode:
    key: str
    minimum_source_size: int
    relative_weight: float
    show_values: bool = False


MAGNIFIER_MODES: dict[str, MagnifierMode] = {
    "context": MagnifierMode("context", 31, 0.5),
    "detail": MagnifierMode("detail", 15, 1.0),
    "values": MagnifierMode("values", 9, 5.0, show_values=True),
}


@dataclass(frozen=True, slots=True)
class MagnifierLayout:
    columns: int
    rows: int
    cell_size: float
    origin_x: float
    origin_y: float
    source_left: int
    source_top: int

    @property
    def target_width(self) -> float:
        return self.columns * self.cell_size

    @property
    def target_height(self) -> float:
        return self.rows * self.cell_size

    @property
    def target_rect(self) -> QRectF:
        return QRectF(
            self.origin_x,
            self.origin_y,
            self.target_width,
            self.target_height,
        )

    def cell_rect(self, column: int, row: int) -> QRectF:
        return QRectF(
            self.origin_x + column * self.cell_size,
            self.origin_y + row * self.cell_size,
            self.cell_size,
            self.cell_size,
        )

    def cells(self) -> Iterator[tuple[int, int, QRectF]]:
        for row in range(self.rows):
            source_y = self.source_top + row
            for column in range(self.columns):
                yield (
                    self.source_left + column,
                    source_y,
                    self.cell_rect(column, row),
                )

    @property
    def center_cell_rect(self) -> QRectF:
        return self.cell_rect(self.columns // 2, self.rows // 2)


class MagnifierView(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorMagnifierView")
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.setMinimumHeight(252)
        self._source: CanvasImageSource | None = None
        self._source_is_grayscale = False
        self._probe = PixelProbe()
        self._pixel_grid_renderer = PixelGridRenderer()
        self._mode = MAGNIFIER_MODES["detail"]
        self._canvas_scale = CANVAS_ZOOM.default
        self._zoom_settings = MagnifierZoomSettings()
        self._grid_enabled = True
        self._crosshair_enabled = True
        self._frames_enabled = True
        self._overlay_provider: Callable[[], MagnifierOverlaySnapshot] | None = None

    def set_source(self, source: CanvasImageSource | None) -> None:
        self._source = source
        self._source_is_grayscale = bool(
            source is not None and source.image.isGrayscale()
        )
        self.update()

    def set_probe(self, probe: PixelProbe) -> None:
        self._probe = probe
        self.update()

    def set_mode(self, mode: str) -> None:
        key = str(mode or "").strip().lower()
        if key not in MAGNIFIER_MODES:
            raise ValueError(f"Unsupported magnifier mode: {mode!r}")
        self._mode = MAGNIFIER_MODES[key]
        self.update()

    def set_canvas_scale(self, scale: float) -> None:
        resolved_scale = CANVAS_ZOOM.clamp(scale)
        if resolved_scale == self._canvas_scale:
            return
        self._canvas_scale = resolved_scale
        self.update()

    def set_zoom_settings(self, settings: MagnifierZoomSettings) -> None:
        if not isinstance(settings, MagnifierZoomSettings):
            raise TypeError("MagnifierZoomSettings is required")
        if settings == self._zoom_settings:
            return
        self._zoom_settings = settings
        self.update()

    def effective_zoom_factor(self) -> float:
        return self._zoom_settings.effective_zoom(
            self._canvas_scale,
            mode_weight=self._mode.relative_weight,
        )

    def _resolve_layout(self, probe: PixelProbe) -> MagnifierLayout:
        if probe.x is None or probe.y is None:
            raise ValueError("Magnifier layout requires a resolved pixel probe")
        cell_size = self.effective_zoom_factor()
        minimum = self._mode.minimum_source_size
        columns = self._odd_count_covering(self.width(), cell_size, minimum)
        rows = self._odd_count_covering(self.height(), cell_size, minimum)
        target_width = columns * cell_size
        target_height = rows * cell_size
        return MagnifierLayout(
            columns=columns,
            rows=rows,
            cell_size=cell_size,
            origin_x=(self.width() - target_width) / 2.0,
            origin_y=(self.height() - target_height) / 2.0,
            source_left=probe.x - columns // 2,
            source_top=probe.y - rows // 2,
        )

    @staticmethod
    def _odd_count_covering(
        span: int,
        cell_size: float,
        minimum: int,
    ) -> int:
        count = max(minimum, math.ceil(span / cell_size))
        return count if count % 2 else count + 1

    def set_grid_enabled(self, enabled: bool) -> None:
        self._grid_enabled = bool(enabled)
        self.update()

    def set_crosshair_enabled(self, enabled: bool) -> None:
        self._crosshair_enabled = bool(enabled)
        self.update()

    def set_frames_enabled(self, enabled: bool) -> None:
        self._frames_enabled = bool(enabled)
        self.update()

    def set_overlay_provider(
        self,
        provider: Callable[[], MagnifierOverlaySnapshot] | None,
    ) -> None:
        self._overlay_provider = provider
        self.update()

    def paintEvent(self, event) -> None:
        del event
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.palette().base())
            source = self._source
            probe = self._probe
            if source is None:
                painter.setPen(self.palette().text().color())
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    self.tr("Нет изображения"),
                )
                return
            if not probe.inside_image or probe.x is None or probe.y is None:
                painter.setPen(self.palette().text().color())
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    self.tr("Наведите курсор на изображение"),
                )
                return

            mode = self._mode
            layout = self._resolve_layout(probe)

            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            self._draw_source_image(painter, source, layout)

            if self._grid_enabled:
                self._pixel_grid_renderer.draw_screen_grid(
                    painter,
                    visible_rect=layout.target_rect,
                    grid_origin=QPointF(
                        layout.origin_x - layout.source_left * layout.cell_size,
                        layout.origin_y - layout.source_top * layout.cell_size,
                    ),
                    cell_width=layout.cell_size,
                    cell_height=layout.cell_size,
                )

            if self._frames_enabled and self._overlay_provider is not None:
                snapshot = self._overlay_provider()
                self._draw_annotation_frames(
                    painter,
                    snapshot,
                    layout,
                )

            # Values are deliberately drawn after frames so thin boundaries never
            # cover the RGB text in values mode.
            if mode.show_values and layout.cell_size >= 20:
                self._pixel_grid_renderer.configure_value_font(
                    painter,
                    layout.cell_size,
                )
                for source_x, source_y, cell in layout.cells():
                    if not (
                        0 <= source_x < source.width
                        and 0 <= source_y < source.height
                    ):
                        continue
                    self._draw_cell_value(
                        painter,
                        cell,
                        source.image.pixelColor(source_x, source_y),
                    )

            center_rect = layout.center_cell_rect
            if self._crosshair_enabled:
                cross_pen = QPen(QColor(255, 0, 0, 180), 1)
                cross_pen.setCosmetic(True)
                painter.setPen(cross_pen)
                center = center_rect.center()
                painter.drawLine(
                    QPointF(center.x(), layout.target_rect.top()),
                    QPointF(center.x(), layout.target_rect.bottom()),
                )
                painter.drawLine(
                    QPointF(layout.target_rect.left(), center.y()),
                    QPointF(layout.target_rect.right(), center.y()),
                )

            center_pen = QPen(QColor(255, 190, 0), 2)
            center_pen.setCosmetic(True)
            painter.setPen(center_pen)
            painter.drawRect(center_rect)

    @staticmethod
    def _draw_source_image(
        painter: QPainter,
        source: CanvasImageSource,
        layout: MagnifierLayout,
    ) -> None:
        """Paint source pixels and extend border pixels outside the image."""

        image = source.image
        source_left = layout.source_left
        source_top = layout.source_top
        source_right = source_left + layout.columns
        source_bottom = source_top + layout.rows
        visible_left = max(0, source_left)
        visible_top = max(0, source_top)
        visible_right = min(source.width, source_right)
        visible_bottom = min(source.height, source_bottom)

        def target_rect(
            left: float,
            top: float,
            right: float,
            bottom: float,
        ) -> QRectF:
            return QRectF(
                layout.origin_x + (left - source_left) * layout.cell_size,
                layout.origin_y + (top - source_top) * layout.cell_size,
                (right - left) * layout.cell_size,
                (bottom - top) * layout.cell_size,
            )

        center_x = min(
            source.width - 1,
            max(0, source_left + layout.columns // 2),
        )
        center_y = min(
            source.height - 1,
            max(0, source_top + layout.rows // 2),
        )
        painter.fillRect(layout.target_rect, image.pixelColor(center_x, center_y))

        visible_source = QRectF(
            visible_left,
            visible_top,
            visible_right - visible_left,
            visible_bottom - visible_top,
        )
        painter.drawImage(
            target_rect(
                visible_left,
                visible_top,
                visible_right,
                visible_bottom,
            ),
            image,
            visible_source,
        )

        if source_left < 0:
            painter.drawImage(
                target_rect(source_left, visible_top, 0, visible_bottom),
                image,
                QRectF(0, visible_top, 1, visible_bottom - visible_top),
            )
        if source_right > source.width:
            painter.drawImage(
                target_rect(
                    source.width,
                    visible_top,
                    source_right,
                    visible_bottom,
                ),
                image,
                QRectF(
                    source.width - 1,
                    visible_top,
                    1,
                    visible_bottom - visible_top,
                ),
            )
        if source_top < 0:
            painter.drawImage(
                target_rect(visible_left, source_top, visible_right, 0),
                image,
                QRectF(visible_left, 0, visible_right - visible_left, 1),
            )
        if source_bottom > source.height:
            painter.drawImage(
                target_rect(
                    visible_left,
                    source.height,
                    visible_right,
                    source_bottom,
                ),
                image,
                QRectF(
                    visible_left,
                    source.height - 1,
                    visible_right - visible_left,
                    1,
                ),
            )

        corners = (
            (
                source_left < 0 and source_top < 0,
                target_rect(source_left, source_top, 0, 0),
                0,
                0,
            ),
            (
                source_right > source.width and source_top < 0,
                target_rect(source.width, source_top, source_right, 0),
                source.width - 1,
                0,
            ),
            (
                source_left < 0 and source_bottom > source.height,
                target_rect(source_left, source.height, 0, source_bottom),
                0,
                source.height - 1,
            ),
            (
                source_right > source.width and source_bottom > source.height,
                target_rect(
                    source.width,
                    source.height,
                    source_right,
                    source_bottom,
                ),
                source.width - 1,
                source.height - 1,
            ),
        )
        for required, rect, x, y in corners:
            if required:
                painter.fillRect(rect, image.pixelColor(x, y))

    @staticmethod
    def _draw_annotation_frames(
        painter: QPainter,
        snapshot: MagnifierOverlaySnapshot,
        layout: MagnifierLayout,
    ) -> None:
        painter.save()
        painter.setClipRect(layout.target_rect)

        def draw_frames(frames: tuple[QRectF, ...], color: QColor, style) -> None:
            pen = QPen(color, 1.0, style)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for frame in frames:
                target = QRectF(
                    layout.origin_x
                    + (frame.x() - layout.source_left) * layout.cell_size,
                    layout.origin_y
                    + (frame.y() - layout.source_top) * layout.cell_size,
                    frame.width() * layout.cell_size,
                    frame.height() * layout.cell_size,
                )
                painter.drawRect(target)

        draw_frames(
            snapshot.existing_frames,
            QColor(0, 190, 255, 190),
            Qt.PenStyle.SolidLine,
        )
        draw_frames(
            snapshot.draft_frames,
            QColor(255, 170, 0, 230),
            Qt.PenStyle.DashLine,
        )
        painter.restore()

    def _draw_cell_value(
        self,
        painter: QPainter,
        cell: QRectF,
        color: QColor,
    ) -> None:
        if self._source_is_grayscale:
            self._pixel_grid_renderer.draw_grayscale_value(
                painter,
                cell,
                color,
            )
        else:
            self._pixel_grid_renderer.draw_rgb_value_sections(
                painter,
                cell,
                color,
            )
