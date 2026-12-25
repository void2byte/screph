"""Hover preview identity, bounded work, worker decoding and owner isolation."""
from pathlib import Path
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.cv.timeline import hover_preview_source as module
from screen_selector.cv.timeline.stored_thumbnail_loader import read_thumbnail


def _image(color="red", width=1600, height=900):
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor(color))
    return image


class _Source(QObject):
    external_frame_ready = Signal(int)
    external_frame_state_changed = Signal(object)
    timeline_revision_changed = Signal(object)
    frames_cleared = Signal()
    storage_frame_ready = Signal(int)

    def __init__(self, video=False):
        super().__init__()
        self.external_source_generation = 1
        self.timeline_revision = 1
        self.images = {}
        self.video = video
        self.storage_pending = False
        self.requests = []
        self.reads = []

    def get_timeline_preview_source(self, index):
        self.reads.append(index)
        return self.images.get(index)

    def video_frame_request_for_index(self, index):
        return {"frame_index": index} if self.video else None

    def request_timeline_thumbnail_frame(self, index):
        self.requests.append(index)
        return True

    def get_frame(self, _index):
        raise AssertionError("Hover must never synchronously decode a frame")

    def request_external_frame(self, _index):
        raise AssertionError("Hover must never change the selected preview")


class _ManualLoader(QObject):
    ready = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.calls = []

    def submit(self, key, source, target_size):
        assert not self.busy
        self.busy = True
        self.calls.append((key, source, target_size))
        return True

    def complete(self, error=None):
        key, source, size = self.calls[-1]
        self.busy = False
        self.ready.emit(key, None if error else read_thumbnail(source, size), error)

    def close(self):
        pass


@pytest.fixture
def make_provider(qtbot, monkeypatch):
    monkeypatch.setattr(module, "StoredThumbnailLoader", _ManualLoader)
    owned = []

    def create(source):
        provider = module.TimelineHoverPreviewSource(source)
        ready, failed = [], []
        provider.ready.connect(lambda frame, image: ready.append((frame, image)))
        provider.failed.connect(lambda frame, error: failed.append((frame, error)))
        owned.append(provider)
        return provider, ready, failed

    yield create
    for provider in owned:
        provider.close()


def test_latest_request_wins_and_queue_is_bounded(make_provider, qtbot):
    source = _Source()
    source.images = {index: _image(width=80, height=45) for index in range(100)}
    provider, ready, failed = make_provider(source)
    provider.request(0, QSize(500, 500))
    qtbot.waitUntil(lambda: provider._loader.busy)
    for index in range(1, 100):
        provider.request(index, QSize(500, 500))
    provider._loader.complete()
    qtbot.waitUntil(lambda: len(provider._loader.calls) == 2)
    assert source.reads == [0, 99]
    assert ready == []
    provider._loader.complete()
    assert [frame for frame, _ in ready] == [99]
    assert failed == []


def test_external_video_does_not_seek_and_ignores_unrelated_ready(make_provider, qtbot):
    source = _Source(video=True)
    provider, ready, failed = make_provider(source)
    provider.request(3, QSize(500, 400))
    qtbot.waitUntil(lambda: source.requests == [3])
    provider.request(7, QSize(500, 400))
    source.external_frame_ready.emit(90)
    assert source.requests == [3]
    source.images[3] = _image("blue")
    source.external_frame_ready.emit(3)
    qtbot.waitUntil(lambda: source.requests == [3, 7])
    assert not provider._loader.calls  # Superseded pixels were never resized.
    source.images[7] = _image("green")
    source.external_frame_ready.emit(7)
    qtbot.waitUntil(lambda: provider._loader.busy)
    provider._loader.complete()
    assert [frame for frame, _ in ready] == [7]
    assert ready[0][1].size() == QSize(500, 281)
    assert not failed


def test_generation_change_and_out_of_order_error_cannot_publish(make_provider, qtbot):
    source = _Source(video=True)
    provider, ready, failed = make_provider(source)
    provider.request(3, QSize(500, 400))
    qtbot.waitUntil(lambda: source.requests == [3])
    source.external_source_generation += 1
    provider.request(3, QSize(500, 400))
    qtbot.waitUntil(lambda: source.requests == [3, 3])
    source.external_frame_state_changed.emit({"frame_index": 3, "source_generation": 1,
                                             "state": "failed", "error": "old error"})
    assert failed == []
    source.images[3] = _image("blue")
    source.external_frame_ready.emit(3)
    qtbot.waitUntil(lambda: provider._loader.busy)
    source.external_source_generation += 1
    provider._loader.complete()
    assert ready == failed == []


def test_cancel_close_and_replacement_reject_late_decode(make_provider, qtbot):
    source = _Source()
    source.images[0] = _image()
    provider, ready, failed = make_provider(source)
    provider.request(0, QSize(400, 400))
    qtbot.waitUntil(lambda: provider._loader.busy)
    provider.cancel()
    provider._loader.complete()
    assert ready == []
    provider.invalidate()
    provider.request(0, QSize(400, 400))
    qtbot.waitUntil(lambda: provider._loader.busy)
    replacement = _Source()
    replacement.images[0] = _image("blue")
    provider.set_sources(replacement)
    provider.request(0, QSize(400, 400))
    provider._loader.complete()
    qtbot.waitUntil(lambda: len(provider._loader.calls) == 3)
    assert ready == []
    provider.close()
    provider._loader.complete()
    assert ready == failed == []


def test_storage_pending_and_missing_frame_never_reuse_previous_image(make_provider, qtbot):
    source = _Source()
    source.storage_pending = True
    provider, ready, failed = make_provider(source)
    provider.request(0, QSize(500, 400))
    qtbot.waitUntil(lambda: provider._waiting == "storage")
    source.images[0] = _image()
    source.storage_pending = False
    source.storage_frame_ready.emit(0)
    qtbot.waitUntil(lambda: provider._loader.busy)
    provider._loader.complete()
    provider.request(1, QSize(500, 400))
    qtbot.waitUntil(lambda: bool(failed))
    assert [frame for frame, _ in ready] == [0]
    assert failed[0][0] == 1


def test_real_failed_storage_completes_only_its_hovered_frame(make_provider, qtbot, monkeypatch, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path, fmt="JPEG")
    entered = [Event(), Event()]
    release = [Event(), Event()]
    calls = []

    def failed_write(_entry):
        index = len(calls)
        calls.append(index)
        entered[index].set()
        assert release[index].wait(5)
        raise OSError(f"write failure {index}")

    monkeypatch.setattr(manager._frame_store, "_write", failed_write)
    provider = None
    try:
        manager.add_frame(QPixmap.fromImage(_image()))
        manager.add_frame(QPixmap.fromImage(_image("blue")))
        qtbot.waitUntil(entered[0].is_set)
        provider, ready, failed = make_provider(manager)
        provider.request(1, QSize(500, 400))
        qtbot.waitUntil(lambda: provider._waiting == "storage")
        release[0].set()
        qtbot.waitUntil(entered[1].is_set)
        manager._poll_storage()
        assert manager.get_frame_storage_state(0)["state"] == "failed"
        assert provider._waiting == "storage"
        assert not failed  # The preceding frame's storage_failed is unrelated.
        release[1].set()
        qtbot.waitUntil(lambda: bool(failed))
        assert failed[0][0] == 1
        assert "write failure 1" in failed[0][1]
        assert not ready
        assert provider._active is provider._waiting is provider._current is None
        assert not provider._pump_timer.isActive()
    finally:
        for event in release:
            event.set()
        if provider is not None:
            provider.close()
        qtbot.waitUntil(lambda: not manager.storage_pending)
        manager.cleanup_storage()


@pytest.mark.parametrize("state", ["failed", "cancelled", "stale"])
def test_external_terminal_state_releases_latest_pending_request(make_provider, qtbot, state):
    source = _Source(video=True)
    provider, ready, failed = make_provider(source)
    provider.request(3, QSize(500, 400))
    qtbot.waitUntil(lambda: source.requests == [3])
    provider.request(7, QSize(500, 400))
    source.external_frame_state_changed.emit({"frame_index": 3, "source_generation": 1,
                                             "state": state, "error": "old request stopped"})
    qtbot.waitUntil(lambda: source.requests == [3, 7])
    assert not ready and not failed
    source.external_frame_state_changed.emit({"frame_index": 7, "source_generation": 1,
                                             "state": state, "error": "current request stopped"})
    assert failed == [(7, "current request stopped")]
    assert provider._active is provider._waiting is provider._current is None
    assert not provider._pump_timer.isActive()


def test_external_admission_rejection_is_terminal(make_provider, qtbot, monkeypatch):
    source = _Source(video=True)
    monkeypatch.setattr(source, "request_timeline_thumbnail_frame", lambda _frame: False)
    provider, ready, failed = make_provider(source)
    provider.request(3, QSize(500, 400))
    qtbot.waitUntil(lambda: bool(failed))
    assert failed[0][0] == 3
    assert not ready
    assert provider._active is provider._waiting is provider._current is None
    assert not provider._pump_timer.isActive()


def test_scaled_image_cache_is_bounded_and_size_is_part_of_identity(make_provider, qtbot):
    source = _Source()
    source.images = {index: _image(width=800, height=600) for index in range(15)}
    provider, ready, failed = make_provider(source)
    for index in range(15):
        provider.request(index, QSize(500, 500))
        qtbot.waitUntil(lambda: provider._loader.busy)
        provider._loader.complete()
    assert len(provider._cache) == provider.CACHE_LIMIT
    provider.request(14, QSize(600, 600))
    qtbot.waitUntil(lambda: provider._loader.busy)
    provider._loader.complete()
    assert ready[-1][1].size() == QSize(600, 450)
    assert not failed


def test_real_capture_append_keeps_existing_preview_identity(make_provider, qtbot, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path)
    try:
        manager.add_frame(QPixmap.fromImage(_image()))
        manager.flush_storage()
        provider, ready, failed = make_provider(manager)
        provider.request(0, QSize(500, 400))
        qtbot.waitUntil(lambda: provider._loader.busy)
        provider._loader.complete()
        key = next(iter(provider._cache))
        manager.add_frame(QPixmap.fromImage(_image("blue")))
        assert key in provider._cache
        assert provider._current is not None
        manager.flush_storage()
        assert not failed
    finally:
        manager.cleanup_storage()


def test_owner_resolves_image_sequence_slices_and_captured_images(qtbot, tmp_path, monkeypatch):
    paths = [tmp_path / f"frame-{index}.png" for index in range(3)]
    for index, path in enumerate(paths):
        assert _image(width=30 + index, height=20).save(str(path))
    manager = FrameManager()
    try:
        assert manager.set_external_media_sources([
            {"kind": "image_folder", "path": str(tmp_path),
             "resolved_frame_paths": [str(path) for path in paths],
             "source_start_frame": 1, "segment_frame_count": 2},
            {"kind": "image_file", "path": str(paths[0])},
        ], 32, True, 0.8)
        monkeypatch.setattr(manager, "get_frame", lambda *_: pytest.fail("Synchronous decode"))
        assert manager.get_timeline_preview_source(0) == paths[1]
        assert manager.get_timeline_preview_source(1) == paths[2]
        assert manager.get_timeline_preview_source(2) == paths[0]
        video = tmp_path / "video.mp4"
        video.touch()
        assert manager.set_external_media_sources([
            {"kind": "video_file", "path": str(video), "frame_count": 10,
             "fps": 30, "width": 1600, "height": 900},
        ], 32, True, 0.8)
        assert manager.get_timeline_preview_source(5) is None
        assert manager.video_frame_request_for_index(5)["local_frame_index"] == 5
        manager.clear_external_source()
        manager.configure_storage(output_dir=tmp_path / "captures")
        manager.add_frame(QPixmap.fromImage(_image()))
        preview = manager.get_timeline_preview_source(0)
        assert preview is None and manager.storage_pending or isinstance(preview, (QImage, Path))
        manager.flush_storage()
        assert isinstance(manager.get_timeline_preview_source(0), (QImage, Path))
    finally:
        manager.cleanup_storage()


def test_path_decode_runs_off_gui_thread_at_popup_resolution(qtbot, monkeypatch, tmp_path):
    import screen_selector.cv.timeline.stored_thumbnail_loader as loader_module
    path = tmp_path / "large.png"
    assert _image(width=1600, height=900).save(str(path))
    main_thread = get_ident()
    thread_ids = []
    original = loader_module.read_thumbnail

    def tracked(source, target_size):
        thread_ids.append(get_ident())
        return original(source, target_size)

    monkeypatch.setattr(loader_module, "read_thumbnail", tracked)
    source = _Source()
    source.images[0] = path
    provider = module.TimelineHoverPreviewSource(source)
    try:
        with qtbot.waitSignal(provider.ready, timeout=3000) as result:
            provider.request(0, QSize(600, 500))
        assert result.args[1].size() == QSize(600, 337)
        assert thread_ids and all(thread != main_thread for thread in thread_ids)
    finally:
        provider.close()


def test_provider_can_be_destroyed_while_worker_finishes(qtbot, monkeypatch):
    import screen_selector.cv.timeline.stored_thumbnail_loader as loader_module
    entered, release, finished = Event(), Event(), Event()
    original = loader_module.read_thumbnail

    def blocked(source, target_size):
        entered.set()
        assert release.wait(3)
        result = original(source, target_size)
        finished.set()
        return result

    monkeypatch.setattr(loader_module, "read_thumbnail", blocked)
    source = _Source()
    source.images[0] = _image()
    provider = module.TimelineHoverPreviewSource(source)
    ready = []
    provider.ready.connect(lambda *_: ready.append(True))
    provider.request(0, QSize(500, 400))
    qtbot.waitUntil(entered.is_set)
    try:
        provider.close()
        with qtbot.waitSignal(provider.destroyed):
            provider.deleteLater()
    finally:
        release.set()
    qtbot.waitUntil(finished.is_set)
    assert ready == []
