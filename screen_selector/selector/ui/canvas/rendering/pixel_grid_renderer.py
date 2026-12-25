"""OpenCV-style, viewport-culled pixel grid rendering."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen


def _default_light_grid_color() -> QColor:
    return QColor(255, 255, 255, 209)


def _default_dark_grid_color() -> QColor:
    return QColor(0, 0, 0, 184)


@dataclass(frozen=True)
class PixelGridLineStyle:
    """Visual style for one pixel-grid line class."""

    dash_length_block_fraction: float
    width_device_px: float = 1.0
    dark_color: QColor = field(default_factory=_default_dark_grid_color)
    light_color: QColor = field(default_factory=_default_light_grid_color)


@dataclass(frozen=True)
class PixelGridStyle:
    """Dash styles for minor, five-pixel and ten-pixel grid lines."""

    minor: PixelGridLineStyle
    mid: PixelGridLineStyle
    major: PixelGridLineStyle

    @classmethod
    def default(cls) -> PixelGridStyle:
        reference_cell_size = 16.0
        return cls(
            minor=PixelGridLineStyle(
                dash_length_block_fraction=0.25 / reference_cell_size,
                width_device_px=0.25,
            ),
            mid=PixelGridLineStyle(
                dash_length_block_fraction=1.25 / (reference_cell_size * 5.0),
                width_device_px=0.5,
            ),
            major=PixelGridLineStyle(
                dash_length_block_fraction=5.75 / (reference_cell_size * 10.0),
                width_device_px=0.75,
            ),
        )


class PixelGridRenderer:
    """Draw phase-stable, two-tone pixel boundaries in screen space.

    Geometry and RGB value blocks follow OpenCV HighGUI.  The grid itself uses
    alternating light/dark dashes so shared edges remain visible on both dark
    and bright pixels without sampling or assigning an edge to either cell.
    """

    GRID_THRESHOLD = 12.0
    GRID_OFF_THRESHOLD = 10.0
    VALUE_THRESHOLD = 30.0
    VALUE_OFF_THRESHOLD = 26.0
    LIGHT_GRID_COLOR = _default_light_grid_color()
    DARK_GRID_COLOR = _default_dark_grid_color()

    def __init__(self, style: PixelGridStyle | None = None) -> None:
        self.style = style or PixelGridStyle.default()
        self._grid_active = False
        self._values_active = False
        # Laid-out value texts of one font: a zoom step relays them out once.
        self._value_texts = {}
        self._value_texts_font = None

    def grid_visible_for_scale(self, scale: float) -> bool:
        if self._grid_active:
            self._grid_active = scale >= self.GRID_OFF_THRESHOLD
        else:
            self._grid_active = scale >= self.GRID_THRESHOLD
        return self._grid_active

    def values_visible_for_scale(self, scale: float) -> bool:
        if self._values_active:
            self._values_active = scale >= self.VALUE_OFF_THRESHOLD
        else:
            self._values_active = scale >= self.VALUE_THRESHOLD
        return self._values_active

    def draw(
        self,
        painter: QPainter,
        *,
        image: QImage | None,
        scale: float,
        dirty_widget_rect: QRect,
        show_values: bool,
    ) -> None:
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError(f"Pixel-grid scale must be finite and positive: {scale!r}")
        grid_visible = self.grid_visible_for_scale(scale)
        values_visible = self.values_visible_for_scale(scale)
        if image is None or image.isNull() or not grid_visible:
            return

        image_widget_rect = QRectF(
            0.0,
            0.0,
            image.width() * scale,
            image.height() * scale,
        )
        visible_widget_rect = QRectF(dirty_widget_rect).intersected(image_widget_rect)
        if visible_widget_rect.isEmpty():
            return

        left = max(0, int(math.floor(visible_widget_rect.left() / scale)))
        top = max(0, int(math.floor(visible_widget_rect.top() / scale)))
        right = min(
            image.width(),
            int(math.ceil(visible_widget_rect.right() / scale)),
        )
        bottom = min(
            image.height(),
            int(math.ceil(visible_widget_rect.bottom() / scale)),
        )
        if right <= left or bottom <= top:
            return

        painter.save()
        painter.resetTransform()
        painter.setClipRect(
            visible_widget_rect,
            Qt.ClipOperation.IntersectClip,
        )
        self.draw_screen_grid(
            painter,
            visible_rect=visible_widget_rect,
            grid_origin=QPointF(0.0, 0.0),
            cell_width=scale,
            cell_height=scale,
        )
        if show_values and values_visible:
            self._draw_values(
                painter,
                image=image,
                scale=scale,
                left=left,
                top=top,
                right=right,
                bottom=bottom,
            )
        painter.restore()

    def draw_screen_grid(
        self,
        painter: QPainter,
        *,
        visible_rect: QRectF,
        grid_origin: QPointF,
        cell_width: float,
        cell_height: float,
    ) -> None:
        """Draw one-screen-pixel lines aligned to a repeated cell lattice."""
        if visible_rect.isEmpty():
            return
        if (
            not math.isfinite(cell_width)
            or not math.isfinite(cell_height)
            or cell_width <= 0
            or cell_height <= 0
        ):
            raise ValueError(
                "Pixel-grid cell dimensions must be finite and positive: "
                f"{cell_width!r} x {cell_height!r}"
            )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setClipRect(
            visible_rect,
            Qt.ClipOperation.IntersectClip,
        )
        device = painter.device()
        dpr = float(device.devicePixelRatioF()) if device is not None else 1.0
        dpr = max(1.0, dpr)

        first_x_index = math.ceil((visible_rect.left() - grid_origin.x()) / cell_width)
        first_y_index = math.ceil((visible_rect.top() - grid_origin.y()) / cell_height)
        first_x = grid_origin.x() + first_x_index * cell_width
        first_y = grid_origin.y() + first_y_index * cell_height
        epsilon = 1e-6

        x = first_x
        x_index = first_x_index
        while x <= visible_rect.right() + epsilon:
            role = self._grid_line_role(x_index)
            line_style = self._style_for_role(role)
            dash_length = self._dash_length_for_role(
                role,
                cell_span=cell_height,
            )
            dash_period = dash_length * 2.0
            vertical_start = self._phase_anchored_start(
                visible_rect.top(),
                grid_origin.y(),
                dpr,
                dash_period,
            )
            snapped_x = self._snap_to_device_pixel(x, dpr)
            line = (
                QPointF(snapped_x, vertical_start),
                QPointF(snapped_x, visible_rect.bottom()),
            )
            dark_pen, light_pen = self._make_dash_pens(
                line_style,
                dash_length,
            )
            painter.setPen(dark_pen)
            painter.drawLine(*line)
            painter.setPen(light_pen)
            painter.drawLine(*line)
            x += cell_width
            x_index += 1

        y = first_y
        y_index = first_y_index
        while y <= visible_rect.bottom() + epsilon:
            role = self._grid_line_role(y_index)
            line_style = self._style_for_role(role)
            dash_length = self._dash_length_for_role(
                role,
                cell_span=cell_width,
            )
            dash_period = dash_length * 2.0
            horizontal_start = self._phase_anchored_start(
                visible_rect.left(),
                grid_origin.x(),
                dpr,
                dash_period,
            )
            snapped_y = self._snap_to_device_pixel(y, dpr)
            line = (
                QPointF(horizontal_start, snapped_y),
                QPointF(visible_rect.right(), snapped_y),
            )
            dark_pen, light_pen = self._make_dash_pens(
                line_style,
                dash_length,
            )
            painter.setPen(dark_pen)
            painter.drawLine(*line)
            painter.setPen(light_pen)
            painter.drawLine(*line)
            y += cell_height
            y_index += 1
        painter.restore()

    def _make_dash_pens(
        self,
        line_style: PixelGridLineStyle,
        dash_length_device_px: float,
    ) -> tuple[QPen, QPen]:
        return (
            self._make_dash_pen(
                line_style,
                dash_length_device_px,
                line_style.dark_color,
                0.0,
            ),
            self._make_dash_pen(
                line_style,
                dash_length_device_px,
                line_style.light_color,
                dash_length_device_px,
            ),
        )

    def _make_dash_pen(
        self,
        line_style: PixelGridLineStyle,
        dash_length_device_px: float,
        color: QColor,
        offset: float,
    ) -> QPen:
        self._validate_line_style(line_style)
        if not math.isfinite(dash_length_device_px) or dash_length_device_px <= 0:
            raise ValueError(
                "Pixel-grid resolved dash length must be finite and "
                f"positive: {dash_length_device_px!r}"
            )
        pen = QPen(color)
        pen.setCosmetic(True)
        pen.setWidthF(line_style.width_device_px)
        pen.setStyle(Qt.PenStyle.CustomDashLine)
        dash_units = dash_length_device_px / line_style.width_device_px
        pen.setDashPattern([dash_units, dash_units])
        pen.setDashOffset(offset / line_style.width_device_px)
        return pen

    def _dash_length_for_grid_line(
        self,
        grid_line_index: int,
        *,
        cell_span: float = 16.0,
    ) -> float:
        return self._dash_length_for_role(
            self._grid_line_role(grid_line_index),
            cell_span=cell_span,
        )

    def _dash_length_for_role(self, role: str, *, cell_span: float) -> float:
        if not math.isfinite(cell_span) or cell_span <= 0:
            raise ValueError(
                "Pixel-grid dash cell span must be finite and positive: "
                f"{cell_span!r}"
            )
        return (
            self._style_for_role(role).dash_length_block_fraction
            * self._block_span_for_role(role)
            * cell_span
        )

    def _line_style_for_grid_line(
        self,
        grid_line_index: int,
    ) -> PixelGridLineStyle:
        return self._style_for_role(self._grid_line_role(grid_line_index))

    @staticmethod
    def _grid_line_role(grid_line_index: int) -> str:
        if grid_line_index % 10 == 0:
            return "major"
        if grid_line_index % 5 == 0:
            return "mid"
        return "minor"

    def _style_for_role(self, role: str) -> PixelGridLineStyle:
        if role == "major":
            return self.style.major
        if role == "mid":
            return self.style.mid
        if role == "minor":
            return self.style.minor
        raise ValueError(f"Unknown pixel-grid line role: {role!r}")

    @staticmethod
    def _block_span_for_role(role: str) -> float:
        if role == "major":
            return 10.0
        if role == "mid":
            return 5.0
        if role == "minor":
            return 1.0
        raise ValueError(f"Unknown pixel-grid line role: {role!r}")

    @staticmethod
    def _validate_line_style(line_style: PixelGridLineStyle) -> None:
        if (
            not math.isfinite(line_style.dash_length_block_fraction)
            or line_style.dash_length_block_fraction <= 0
        ):
            raise ValueError(
                "Pixel-grid dash fraction must be finite and positive: "
                f"{line_style.dash_length_block_fraction!r}"
            )
        if (
            not math.isfinite(line_style.width_device_px)
            or line_style.width_device_px <= 0
        ):
            raise ValueError(
                "Pixel-grid line width must be finite and positive: "
                f"{line_style.width_device_px!r}"
            )

    @classmethod
    def _phase_anchored_start(
        cls,
        visible_start: float,
        image_origin: float,
        dpr: float,
        dash_period: float,
    ) -> float:
        distance_device = (visible_start - image_origin) * dpr
        phase_device = distance_device % dash_period
        return visible_start - phase_device / dpr

    @staticmethod
    def _snap_to_device_pixel(value: float, dpr: float) -> float:
        return (round(value * dpr) + 0.5) / dpr

    def _draw_values(
        self,
        painter: QPainter,
        *,
        image: QImage,
        scale: float,
        left: int,
        top: int,
        right: int,
        bottom: int,
    ) -> None:
        """Draw each visible pixel's values, centred in its cell.

        A deep zoom shows a few hundred cells with three numbers each; a
        rectangle-aligned ``drawText`` lays out every number again on every
        paint. Each number's width is measured once per font, and numbers are
        drawn at their baseline (where the aligned call put them), grouped by
        pen.
        """
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self.configure_value_font(painter, scale)
        font = painter.font()
        if font.key() != self._value_texts_font:
            self._value_texts, self._value_texts_font = {}, font.key()
        texts = self._value_texts
        metrics = painter.fontMetrics()
        font = (metrics, float(metrics.height()), float(metrics.ascent()))
        cells = [(x, y, image.pixelColor(x, y).getRgb()) for y in range(top, bottom)
                 for x in range(left, right)]
        if image.isGrayscale():
            for x, y, (value, _g, _b, _a) in cells:
                brightness = value - 127 if value > 127 else 127 + value
                painter.setPen(QPen(QColor(brightness, brightness, brightness)))
                self._draw_value(painter, texts, font, value, x * scale, y * scale, scale, scale)
        else:
            third = scale / 3.0
            for channel, color in enumerate((Qt.GlobalColor.red, Qt.GlobalColor.green, Qt.GlobalColor.blue)):
                painter.setPen(QPen(QColor(color), 1.0))
                for x, y, rgba in cells:
                    self._draw_value(painter, texts, font, rgba[channel], x * scale,
                                     y * scale + channel * third, scale, third)
        painter.restore()

    @staticmethod
    def _draw_value(painter, texts, font, value, left, top, width, height) -> None:
        metrics, line_height, ascent = font
        known = texts.get(value)
        if known is None:
            text = str(value)
            known = texts[value] = (text, float(metrics.horizontalAdvance(text)))
        painter.drawText(QPointF(left + (width - known[1]) / 2.0,
                                 top + (height - line_height) / 2.0 + ascent), known[0])

    def configure_value_font(
        self,
        painter: QPainter,
        displayed_pixel_size: float,
    ) -> None:
        font = QFont(painter.font())
        font.setPixelSize(int(10 + (displayed_pixel_size - self.VALUE_THRESHOLD) / 5.0))
        painter.setFont(font)

    @staticmethod
    def draw_rgb_value_sections(
        painter: QPainter,
        cell: QRectF,
        color: QColor,
    ) -> None:
        r, g, b, _alpha = color.getRgb()
        channel_height = cell.height() / 3.0
        for index, (value, text_color) in enumerate(
            (
                (r, QColor(Qt.GlobalColor.red)),
                (g, QColor(Qt.GlobalColor.green)),
                (b, QColor(Qt.GlobalColor.blue)),
            )
        ):
            painter.setPen(QPen(text_color, 1.0))
            channel_rect = QRectF(
                cell.x(),
                cell.y() + index * channel_height,
                cell.width(),
                channel_height,
            )
            painter.drawText(
                channel_rect,
                Qt.AlignmentFlag.AlignCenter,
                str(value),
            )

    @staticmethod
    def draw_grayscale_value(
        painter: QPainter,
        cell: QRectF,
        color: QColor,
    ) -> None:
        value = color.red()
        text_brightness = value - 127 if value > 127 else 127 + value
        painter.setPen(
            QPen(
                QColor(
                    text_brightness,
                    text_brightness,
                    text_brightness,
                )
            )
        )
        painter.drawText(
            cell,
            Qt.AlignmentFlag.AlignCenter,
            str(value),
        )
