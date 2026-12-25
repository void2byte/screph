"""Every image an open project refers to survives the background saves made on other frames."""

import hashlib
import json

from PySide6.QtGui import QColor, QImage

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.persistence.source_material_identity import image_identity
from tests.test_selector_source_publication import _Canvas


def _show(canvas, color):
    image = QImage(96, 64, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    canvas.image_source = CanvasImageSource.from_qimage(image, context=CanvasImageContext(
        source_image_ref=f"{color}.png", source_image_sha256=image_identity(image), raw_size_px={"w": 96, "h": 64}))
    canvas.canvas_view.base_pixmap = canvas.image_source.image


def test_background_saves_keep_the_images_of_the_other_frames(tmp_path):
    canvas = _Canvas()
    manager = canvas.manager
    target = tmp_path / "project.json"

    def images():
        rows = json.loads(target.read_text(encoding="utf-8"))["source_images"]
        for row in rows:
            assert hashlib.sha256((tmp_path / row["path"]).read_bytes()).hexdigest() == row["sha256"]
        assert {row["path"]: row["sha256"] for row in manager.get_current_capture_context()["source_images"]} == {
            row["path"]: row["sha256"] for row in rows}
        return {row["sha256"] for row in rows}

    assert manager.save_annotations(str(target))
    known = images()
    for color in ("red", "green", "red", "blue", "green"):
        _show(canvas, color)
        assert manager.save_annotations_from_snapshot(manager.capture_auto_save_snapshot(), str(target))
        assert known <= images()
        known = images()
    assert len(known) == 4
