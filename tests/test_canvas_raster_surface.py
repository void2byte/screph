from dataclasses import FrozenInstanceError
from pathlib import Path

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPixmap
import pytest

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.rendering.raster_surface import (CanvasRasterSurface)


def _image(width: int = 4, height: int = 3, color: str = "red") -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    return image


def test_raster_surface_has_no_widget_or_paint_event_dependency() -> None:
    source = Path(
        "screen_selector/selector/ui/canvas/rendering/raster_surface.py"
    ).read_text(encoding="utf-8")
    assert "QWidget" not in source
    assert "QPainter" not in source
    assert "paintEvent" not in source


def test_source_surface_owns_pixmap_copy_and_clears_display(qapp) -> None:
    surface = CanvasRasterSurface()
    pixmap = QPixmap.fromImage(_image())
    surface.set_base_pixmap(pixmap)
    pixmap.fill(QColor("blue"))

    assert surface.has_source
    assert surface.snapshot().width == 4
    assert surface.snapshot().height == 3
    assert surface.base_image.devicePixelRatio() == 1.0
    assert surface.base_image.pixelColor(0, 0) == QColor("red")

    display = _image(color="green")
    surface.set_display_image(display, active=True)
    assert surface.visible_display_image().pixelColor(0, 0) == QColor("green")
    assert surface.paint_pixmap() is surface.display_pixmap

    surface.set_base_pixmap(QPixmap.fromImage(_image(color="yellow")))
    assert surface.display_image is None
    assert surface.display_transform_active is False
    assert surface.paint_pixmap() is surface.base_pixmap


def test_image_source_and_context_are_owned_by_surface(qapp) -> None:
    context = CanvasImageContext.from_capture_context(
        {
            "capture_rect": {"x": 10, "y": 20, "w": 8, "h": 6},
            "image_size_px": {"w": 4, "h": 3},
        }
    )
    source = CanvasImageSource.from_qimage(_image(), context=context)
    surface = CanvasRasterSurface()
    surface.set_image_source(source)
    surface.set_image_context(context)

    assert surface.base_image is source.image
    mapper = surface.coordinate_mapper(scale_factor=2.0)
    assert mapper.widget_to_canvas(QPointF(6, 4)) == QPointF(3, 2)
    assert surface.snapshot().image_context is context


def test_display_requires_source_and_exact_geometry(qapp) -> None:
    surface = CanvasRasterSurface()
    with pytest.raises(RuntimeError, match="without a canvas source"):
        surface.set_display_image(_image(), active=True)

    surface.set_base_pixmap(QPixmap.fromImage(_image()))
    with pytest.raises(ValueError, match="size must match"):
        surface.set_display_image(_image(2, 2), active=True)
    assert surface.display_image is None
    assert surface.visible_display_image() is surface.base_image


def test_clearing_source_resets_all_raster_channels(qapp) -> None:
    surface = CanvasRasterSurface()
    surface.set_base_pixmap(QPixmap.fromImage(_image()))
    surface.set_display_image(_image(color="green"), active=True)
    surface.clear_source()
    snapshot = surface.snapshot()
    assert not snapshot.has_source
    assert (snapshot.width, snapshot.height) == (0, 0)
    assert surface.base_pixmap is None
    assert surface.base_image is None
    assert surface.display_pixmap is None
    assert surface.display_image is None
    assert snapshot.display_transform_active is False


def test_snapshot_is_immutable() -> None:
    snapshot = CanvasRasterSurface().snapshot()
    with pytest.raises(FrozenInstanceError):
        snapshot.width = 10
