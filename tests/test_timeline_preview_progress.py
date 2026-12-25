"""Preview coverage, progress under frequent updates and capture cache identity."""

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.cv.timeline.settings import TimelineModuleSettings


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    owned = []

    def create(source):
        widget = CVAdvancedTimelineWidget(
            frame_source=source, settings=TimelineModuleSettings(presentation_mode="expanded"),
        )
        qtbot.addWidget(widget)
        owned.append(widget)
        widget.set_compact_mode(True)
        widget.resize(1200, 200)
        widget.set_frame_count(source.get_frame_count())
        widget.show()
        return widget

    yield create
    for widget in owned:
        widget.cleanup()


def _frame(color, width=64, height=36):
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor(color))
    return QPixmap.fromImage(image)


@pytest.mark.parametrize("frame_count", [3, 1000])
def test_visible_previews_fill_while_updates_continue(timeline, qtbot, frame_count):
    class Source:
        calls = []

        def get_frame_count(self):
            return frame_count

        def get_frame(self, index):
            self.calls.append(index)
            return _frame("royalblue")

    source = Source()
    widget = timeline(source)
    qtbot.waitExposed(widget)
    producer = QTimer(widget)
    producer.setInterval(5)
    producer.timeout.connect(lambda: widget.schedule_timeline_thumbnail_prepare("playback"))
    producer.start()

    def filled():
        frames, width, height = widget._visible_timeline_thumbnail_request()
        return bool(frames) and all(
            widget.peek_timeline_thumbnail(index, width, height) is not None
            for index in frames
        )

    qtbot.waitUntil(filled, timeout=2000)
    assert producer.isActive()
    frames, width, height = widget._visible_timeline_thumbnail_request()
    assert len(set(source.calls)) < 100  # Cost follows viewport, not source length.
    assert len(source.calls) == len(set(source.calls))
    rect = widget.timeline_canvas._timeline_rect()
    tiles = widget.timeline_canvas._tile_frames(rect)
    assert len(tiles) == len({frame for _, frame in tiles})
    assert all(tile.width() <= widget.timeline_canvas._thumbnail_width(rect)
               for tile, _ in tiles)
    if frame_count > len(tiles):
        assert tiles[0][0].left() <= rect.left() + 1
        assert tiles[-1][0].right() >= rect.right() - 1
    producer.stop()


def test_append_and_repeated_snapshot_keep_prepared_thumbnails(timeline):
    source = FrameManager()
    source.add_frame(_frame("red"))
    widget = timeline(source)
    thumbnail = widget.get_timeline_thumbnail(0)
    revision = widget._frame_thumbnail_revision
    source.add_frame(_frame("green"))
    widget.set_frame_count(2)
    widget.apply_backend_snapshot({"frame_count": 2, "source_type": "screen"})
    assert widget._frame_thumbnail_revision == revision
    assert widget.peek_timeline_thumbnail(0) is thumbnail


def test_disk_retention_keeps_first_thumbnail_when_memory_cache_fills(timeline, tmp_path):
    source = FrameManager()
    source.configure_storage(memory_limit_mb=1, output_dir=tmp_path)
    source.add_frame(_frame("red", 512, 256))
    source.flush_storage()
    source.add_frame(_frame("green", 512, 256))
    source.flush_storage()
    widget = timeline(source)
    assert widget.get_timeline_thumbnail(0).pixelColor(0, 0) == QColor("red")
    source.add_frame(_frame("blue", 512, 256))
    source.flush_storage()
    assert source.get_frame_count() == 3
    assert widget.peek_timeline_thumbnail(0) is not None
    assert widget.get_timeline_thumbnail(0).pixelColor(0, 0) == QColor("red")


def test_saved_jpeg_retries_preview_and_disk_reads_stay_off_gui(timeline, qtbot, tmp_path, monkeypatch):
    from threading import Event, get_ident
    from screen_selector.cv.timeline import stored_thumbnail_loader

    source = FrameManager()
    source.configure_storage(output_dir=tmp_path, fmt="JPEG")
    write_entered, write_release = Event(), Event()
    read_entered, read_release = Event(), Event()
    gui_thread = get_ident()
    write = source._frame_store._write
    read = stored_thumbnail_loader.read_thumbnail

    def delayed_write(entry):
        write_entered.set()
        assert write_release.wait(5)
        return write(entry)

    def delayed_read(path, target_size=None):
        assert get_ident() != gui_thread
        read_entered.set()
        assert read_release.wait(5)
        return read(path, target_size)

    monkeypatch.setattr(source._frame_store, "_write", delayed_write)
    monkeypatch.setattr(stored_thumbnail_loader, "read_thumbnail", delayed_read)
    widget = None
    try:
        source.add_frame(_frame("royalblue"))
        qtbot.waitUntil(write_entered.is_set)
        widget = timeline(source)
        assert widget.get_timeline_thumbnail(0) is None
        write_release.set()
        source.flush_storage()
        # Force a cold disk read, including when the source cache budget is zero.
        monkeypatch.setattr(source._frame_store._budget, "bytes", lambda *_a, **_kw: 0)
        source._frame_store.maintain()
        source._poll_storage()
        qtbot.waitUntil(read_entered.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        read_release.set()
        frames, width, height = widget._visible_timeline_thumbnail_request()
        qtbot.waitUntil(lambda: widget.peek_timeline_thumbnail(0, width, height) is not None)
    finally:
        write_release.set()
        read_release.set()
        source.flush_storage()
        if widget is not None:
            qtbot.waitUntil(lambda: not widget._stored_thumbnail_loader.busy)
        source.cleanup_storage()
