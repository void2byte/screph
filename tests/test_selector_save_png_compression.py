"""The persisted 0..9 PNG setting reaches Qt through its inverse quality scale."""

import hashlib
import json
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application.screenshot_service import ScreenshotService
from screen_selector.selector.persistence.project_cv_store import (
    qimage_to_png_bytes,
)
from screen_selector.selector.settings_access import png_compression_level_to_qt_quality
from test_selector_source_publication import _Canvas


@pytest.mark.parametrize("level", range(10))
def test_png_setting_matches_qt_zlib_compression_level(level):
    quality = png_compression_level_to_qt_quality(level)
    assert (100 - quality) * 9 // 91 == level


@pytest.mark.parametrize("invalid", [-1, 10, True, 6.5, "6", None])
def test_png_setting_conversion_refuses_invalid_level(invalid):
    with pytest.raises(ValueError, match="integer from 0 to 9"):
        png_compression_level_to_qt_quality(invalid)


def _rgba(image):
    normalized = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return bytes(normalized.constBits())


@pytest.mark.parametrize("level,quality", [(0, 100), (6, 33), (9, 0)])
def test_real_save_uses_setting_quality_and_preserves_source_pixels(
    tmp_path, monkeypatch, level, quality
):
    from screen_selector.selector.persistence import source_image_context_writer

    canvas = _Canvas()
    canvas.main_window_logic.settings_manager.get_setting = (
        lambda key, default=None, **kwargs: level if key == "files.png_compression" else default
    )
    expected_pixels = _rgba(canvas.image_source.image)
    calls = []
    encoder = source_image_context_writer.qimage_to_png_bytes

    def measured(image, *, png_quality):
        calls.append(png_quality)
        return encoder(image, png_quality=png_quality)

    monkeypatch.setattr(source_image_context_writer, "qimage_to_png_bytes", measured)
    path = tmp_path / "saved.json"
    assert canvas.manager.save_annotations(str(path), project_name="PNG setting")
    assert calls == [quality]
    source = json.loads(path.read_bytes())["source_images"][0]
    published = (tmp_path / source["path"]).read_bytes()
    assert hashlib.sha256(published).hexdigest() == source["sha256"]
    assert _rgba(QImage.fromData(published, "PNG")) == expected_pixels
    assert canvas.image_source.context.source_image_sha256 == source["sha256"]


@pytest.mark.parametrize("level,quality", [(0, 100), (6, 33), (9, 0)])
def test_segment_screenshot_uses_setting_quality_without_pixel_loss(
    tmp_path, qapp, level, quality
):
    rgba = np.zeros((31, 45, 4), dtype=np.uint8)
    rgba[:, :, 0] = np.arange(45, dtype=np.uint8)
    rgba[:, :, 1] = np.arange(31, dtype=np.uint8)[:, None]
    rgba[:, :, 2:] = (157, 211)
    settings = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: level)
    service = ScreenshotService(SimpleNamespace(settings_manager=settings), str(tmp_path))
    path = service.save_segment_rgba_view("element", rgba)
    assert path
    expected = QImage(rgba.data, 45, 31, 45 * 4, QImage.Format.Format_RGBA8888).copy()
    published = Path(path).read_bytes()
    assert published == qimage_to_png_bytes(expected, png_quality=quality)
    assert _rgba(QImage.fromData(published, "PNG")) == rgba.tobytes()


def test_encoder_default_remains_exact_identity_encoding():
    image = QImage(12, 9, QImage.Format.Format_RGBA8888)
    image.fill(QColor(11, 57, 123, 200))
    assert qimage_to_png_bytes(image) == qimage_to_png_bytes(image, png_quality=0)
