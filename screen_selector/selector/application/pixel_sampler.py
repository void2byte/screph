"""Exact, allocation-light pixel sampling for selector image inspection."""

from __future__ import annotations

import math

from PySide6.QtCore import QCoreApplication, QPointF

from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.pixel_probe import PixelProbe


class PixelSampler:
    def sample(
        self,
        source: CanvasImageSource | None,
        position: QPointF,
    ) -> PixelProbe:
        image_x = float(position.x())
        image_y = float(position.y())
        if source is None:
            return PixelProbe(
                image_x=image_x,
                image_y=image_y,
                error_code="source_image_missing",
                error_message=QCoreApplication.translate(
                    "PixelSampler",
                    "Исходное изображение холста недоступно.",
                ),
            )

        x = math.floor(image_x)
        y = math.floor(image_y)
        coordinate_space = str(
            source.context.coordinate_contract().get("space")
            or "screenshot_raw_px"
        )
        common = {
            "image_x": image_x,
            "image_y": image_y,
            "source_ref": source.source_ref,
            "frame_ref": source.frame_ref,
            "coordinate_space": coordinate_space,
        }
        if x < 0 or y < 0 or x >= source.width or y >= source.height:
            return PixelProbe(available=True, inside_image=False, **common)

        color = source.image.pixelColor(x, y)
        if not color.isValid():
            return PixelProbe(
                available=False,
                inside_image=True,
                x=x,
                y=y,
                error_code="pixel_color_invalid",
                error_message=QCoreApplication.translate(
                    "PixelSampler",
                    "Не удалось прочитать цвет пикселя ({x}, {y}).",
                ).format(x=x, y=y),
                **common,
            )

        r, g, b, alpha = color.getRgb()
        hue, saturation, value, _hsv_alpha = color.getHsv()
        if hue < 0:
            hue = 0
        saturation_percent = int(round((saturation / 255.0) * 100.0))
        value_percent = int(round((value / 255.0) * 100.0))
        opencv_hue = max(0, min(179, int(round(hue / 2.0))))
        return PixelProbe(
            available=True,
            inside_image=True,
            x=x,
            y=y,
            rgba=(int(r), int(g), int(b), int(alpha)),
            hsv_degrees=(int(hue), saturation_percent, value_percent),
            hsv_opencv=(opencv_hue, int(saturation), int(value)),
            **common,
        )
