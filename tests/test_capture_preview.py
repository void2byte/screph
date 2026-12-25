from threading import Event, get_ident

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.application import capture_preview
from screen_selector.selector.application.capture_preview import CapturePreviewPreparer
from screen_selector.selector.persistence.source_material_identity import image_identity


def test_pixmap_preview_matches_durable_material_identity_and_preserves_alpha(qtbot, tmp_path):
    from PySide6.QtGui import QPixmap
    from screen_selector.selector.persistence.source_material_identity import decode_source_material

    ready = []
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    try:
        for index, (format_name, size, translucent) in enumerate((
            ('PNG', (80, 42), False), ('JPEG', (81, 43), False), ('PNG', (6, 4), True),
        )):
            image = QImage(*size, QImage.Format_RGBA8888)
            image.fill(QColor(255, 0, 0, 127 if translucent else 255))
            image.setDotsPerMeterX(3780)
            image.setDotsPerMeterY(3780)
            path = tmp_path / f'frame-{index}.{format_name.lower()}'
            assert image.save(str(path), format_name)
            material = decode_source_material(path.read_bytes())
            actual = QPixmap(str(path)).toImage()
            preparer.submit(actual, {'preview_timeline_context': {'frame_index': index}})
            qtbot.waitUntil(lambda: len(ready) == index + 1)
            published = ready[-1]
            assert published.image.format() == QImage.Format_RGBA8888
            assert published.image == material
            assert published.image.pixelColor(0, 0).alpha() == material.pixelColor(0, 0).alpha()
            assert published.digest == image_identity(material)
    finally:
        preparer.close()


def test_frame_publication_failure_stops_loading_and_next_frame_recovers(qtbot):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtWidgets import QWidget
    from screen_selector.selector.application.capture_bridge import CaptureBridge

    parent = QWidget()
    qtbot.addWidget(parent)
    parent.show()
    manager = SimpleNamespace(timeline_id="timeline", timeline_revision=1, current_frame=2)
    owner = SimpleNamespace(canvas_workspace=parent, screen_capture_widget=SimpleNamespace(
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager))))
    bridge = CaptureBridge(owner)
    prepared = SimpleNamespace(metadata={"preview_is_selection": True,
        "preview_timeline_context": {"timeline_id": "timeline", "timeline_revision": 1, "frame_index": 2}})
    bridge._publish_preview_source = Mock(side_effect=ValueError("invalid annotation context"))
    bridge._apply_action_cv_overlay_for_frame = Mock()
    bridge._set_loading_frame(2)
    bridge._publish_prepared_preview(prepared)
    assert not bridge._frame_loading_overlay._timer.isActive()
    assert bridge._frame_loading_overlay._error == "invalid annotation context"
    bridge._publish_preview_source.side_effect = None
    bridge._set_loading_frame(2)
    bridge._publish_prepared_preview(prepared)
    assert bridge._loading_frame is None
    assert not bridge._frame_loading_overlay.isVisible()


def test_stale_frame_preview_cannot_clear_a_new_loading_indicator(qtbot):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from screen_selector.selector.application.capture_bridge import CaptureBridge
    manager = SimpleNamespace(timeline_id="timeline", timeline_revision=1, current_frame=3)
    owner = SimpleNamespace(screen_capture_widget=SimpleNamespace(
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager))))
    bridge = CaptureBridge(owner)
    bridge._loading_frame = 3
    bridge._publish_preview_source = Mock()
    bridge._publish_prepared_preview(SimpleNamespace(metadata={"preview_is_selection": True,
        "preview_timeline_context": {"timeline_id": "timeline", "timeline_revision": 1, "frame_index": 2}}))
    assert bridge._loading_frame == 3
    bridge._publish_preview_source.assert_not_called()
    manager.current_frame = 2
    manager.timeline_revision = 2
    bridge._loading_frame = 2
    bridge._publish_prepared_preview(SimpleNamespace(metadata={"preview_is_selection": True,
        "preview_timeline_context": {"timeline_id": "timeline", "timeline_revision": 1, "frame_index": 2}}))
    assert bridge._loading_frame == 2
    bridge._publish_preview_source.assert_not_called()


def _image(color):
    image = QImage(64, 48, QImage.Format_RGBA8888)
    image.fill(QColor(color))
    return image


def test_preview_coalesces_without_blocking_gui_and_preserves_snapshot(qtbot, monkeypatch):
    entered, release = Event(), Event()
    gui_thread = get_ident()
    calls, ready, ticks = [], [], []

    def digest(image):
        assert get_ident() != gui_thread
        calls.append(image.pixelColor(0, 0).name())
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
        return image_identity(image)

    monkeypatch.setattr(capture_preview, "image_identity", digest)
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    timer = QTimer()
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    metadata = {"capture_origin": {"x": 12}}
    image = _image("red")
    try:
        preparer.submit(image, metadata)
        qtbot.waitUntil(entered.is_set)
        image.fill(QColor("black"))
        metadata["capture_origin"]["x"] = 90
        for color in ("green", "yellow", "blue"):
            preparer.submit(_image(color), {"color": color})
        qtbot.waitUntil(lambda: len(ticks) >= 4)
        assert not ready
        release.set()
        qtbot.waitUntil(lambda: len(ready) == 2)
        assert calls == ["#ff0000", "#0000ff"]
        assert ready[0].metadata["capture_origin"]["x"] == 12
        assert ready[-1].metadata == {"color": "blue"}
        assert ready[-1].digest == image_identity(_image("blue"))
    finally:
        release.set()
        timer.stop()
        preparer.close()


def test_invalidated_preview_cannot_overwrite_a_new_source(qtbot, monkeypatch):
    entered, release = Event(), Event()
    ready = []

    def digest(image):
        entered.set()
        assert release.wait(3)
        return "prepared"

    monkeypatch.setattr(capture_preview, "image_identity", digest)
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    try:
        preparer.submit(_image("red"), {})
        qtbot.waitUntil(entered.is_set)
        preparer.submit(_image("green"), {})
        preparer.invalidate()
        preparer.submit(_image("blue"), {})
        release.set()
        qtbot.waitUntil(lambda: len(ready) == 1)
        assert ready[0].image.pixelColor(0, 0) == QColor("blue")
    finally:
        release.set()
        preparer.close()


def test_closed_preview_ignores_late_completion(qtbot, monkeypatch):
    entered, release = Event(), Event()
    ready = []

    def digest(image):
        entered.set()
        assert release.wait(3)
        return "prepared"

    monkeypatch.setattr(capture_preview, "image_identity", digest)
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    try:
        preparer.submit(_image("red"), {})
        qtbot.waitUntil(entered.is_set)
        preparer.close()
        release.set()
        qtbot.waitUntil(lambda: preparer._running is None)
        assert not ready
    finally:
        release.set()


def test_preview_encode_failure_is_reported_and_next_frame_can_succeed(qtbot, monkeypatch):
    calls, ready, errors = [], [], []

    def digest(image):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("bad image")
        return "prepared"

    monkeypatch.setattr(capture_preview, "image_identity", digest)
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    preparer.failed.connect(errors.append)
    preparer.submit(_image("red"), {})
    qtbot.waitUntil(lambda: len(errors) == 1)
    preparer.submit(_image("blue"), {})
    qtbot.waitUntil(lambda: len(ready) == 1)
    assert str(errors[0]) == "bad image"
    preparer.close()


def test_revisiting_frame_publishes_the_same_identity_with_current_metadata(qtbot, monkeypatch):
    from screen_selector.selector.persistence import project_cv_store

    encodes, ready = [], []
    monkeypatch.setattr(project_cv_store, "qimage_to_png_bytes",
                        lambda *args, **kwargs: encodes.append(args) or b"")
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    try:
        for index, color in enumerate(("red", "blue", "red")):
            preparer.submit(_image(color), {"selection": index})
            qtbot.waitUntil(lambda: len(ready) == index + 1)
        assert not encodes  # ADR-050: no PNG encoding identifies a frame
        assert ready[-1].metadata == {"selection": 2}
        assert ready[-1].digest == ready[0].digest == image_identity(_image("red"))
        assert ready[1].digest != ready[0].digest
    finally:
        preparer.close()


def test_disk_decode_does_not_block_gui_and_reports_unreadable_frames(qtbot, monkeypatch, tmp_path):
    from screen_selector.selector.application import capture_preview

    path = tmp_path / "frame.png"
    assert _image("blue").save(str(path))
    gui_thread = get_ident()
    entered, release = Event(), Event()
    ready, errors, ticks = [], [], []

    def slow_read(filename):
        assert get_ident() != gui_thread
        entered.set()
        assert release.wait(5)
        return QImage(filename)

    monkeypatch.setattr(capture_preview, "QImage", slow_read)
    preparer = CapturePreviewPreparer()
    preparer.ready.connect(ready.append)
    preparer.failed.connect(errors.append)
    try:
        preparer.submit(path, {"selection": 4})
        qtbot.waitUntil(entered.is_set)
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        assert not ready
        release.set()
        qtbot.waitUntil(lambda: bool(ready))
        assert ready[0].image.pixelColor(0, 0) == QColor("blue")
        assert ready[0].metadata == {"selection": 4}
        preparer.submit(tmp_path / "missing.png", {})
        qtbot.waitUntil(lambda: bool(errors))
        assert len(ready) == 1
    finally:
        release.set()
        preparer.close()
        qtbot.waitUntil(lambda: preparer._running is None)
