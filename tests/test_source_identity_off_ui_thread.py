"""Capture preview identifies frames by their pixels in a worker (ADR-050)."""

import threading

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application import capture_preview
from screen_selector.selector.application.capture_preview import CapturePreviewPreparer
from screen_selector.selector.persistence.source_material_identity import (
    decode_source_material, image_identity,
)


def _image(color, size=24):
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    return image


def _record_identity_threads(monkeypatch):
    calls = []
    original = capture_preview.image_identity

    def recording(image):
        calls.append(threading.get_ident())
        return original(image)

    monkeypatch.setattr(capture_preview, "image_identity", recording)
    return calls


def _show(preparer, published, qtbot, source):
    count = len(published) + 1
    preparer.submit(source, {})
    qtbot.waitUntil(lambda: len(published) == count, timeout=5000)
    return published[-1]


def test_preparer_computes_the_identity_off_the_gui_thread(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "frame.png"
    assert _image("gold", 40).save(str(path))
    calls = _record_identity_threads(monkeypatch)
    ui_thread = threading.get_ident()
    preparer = CapturePreviewPreparer()
    published = []
    preparer.ready.connect(published.append)
    try:
        from_file = _show(preparer, published, qtbot, path)
        from_memory = _show(preparer, published, qtbot, _image("indigo", 40))
        assert len(calls) == 2 and ui_thread not in calls
        assert from_file.digest == image_identity(decode_source_material(path.read_bytes()))
        assert from_memory.digest == image_identity(_image("indigo", 40))
    finally:
        preparer.close()
        QThreadPool.globalInstance().waitForDone(3000)


def test_returning_to_a_frame_publishes_the_same_identity(qtbot, tmp_path):
    colors = ("orange", "teal", "navy", "olive", "maroon")
    paths = []
    for color in colors:
        paths.append(tmp_path / f"{color}.png")
        assert _image(color, 40).save(str(paths[-1]))
    preparer = CapturePreviewPreparer()
    published = []
    preparer.ready.connect(published.append)
    try:
        first = [_show(preparer, published, qtbot, path) for path in paths]
        again = [_show(preparer, published, qtbot, path) for path in paths]
        assert [item.digest for item in again] == [item.digest for item in first]
        assert len({item.digest for item in first}) == len(paths)

        # A project timeline delivers decoded images, not files.
        decoded = _show(preparer, published, qtbot, QImage(str(paths[0])))
        assert decoded.digest == first[0].digest

        # Other pixels under the same name are another frame.
        assert _image("black", 40).save(str(paths[0]))
        replaced = _show(preparer, published, qtbot, paths[0])
        assert replaced.digest != first[0].digest

        # The same pixels in a differently encoded file are the same frame.
        assert _image("teal", 40).save(str(paths[1]), "PNG", 100)
        assert _show(preparer, published, qtbot, paths[1]).digest == first[1].digest
    finally:
        preparer.close()
        QThreadPool.globalInstance().waitForDone(3000)
