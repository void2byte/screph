"""Automatic storage: retention, resource pressure, failures and Qt shutdown."""
from pathlib import Path
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.capture.domain.frame_store import (
    AdaptiveFrameBudget, CapturedFrameStore, FrameEncoding, MiB,
)
from screen_selector.capture.domain.frame_manager import FrameManager


class Budget:
    def __init__(self, limit):
        self.limit = limit

    def bytes(self, _resident, **_kwargs):
        return self.limit


def image(color="red", size=64):
    result = QImage(size, size, QImage.Format_RGB32)
    result.fill(QColor(color))
    return result


def test_adaptive_budget_reserves_memory_and_never_preallocates_ceiling():
    memory = SimpleNamespace(total=16 * 1024 * MiB, available=8 * 1024 * MiB)
    budget = AdaptiveFrameBudget(sample=lambda: memory)
    assert budget.bytes(0) == 1024 * MiB
    memory.available = 2 * 1024 * MiB
    low = budget.bytes(0, force=True)
    assert 0 < low < 128 * MiB
    memory.available = 256 * MiB
    assert budget.bytes(0, force=True) == 0


def test_all_frames_survive_cache_eviction_and_memory_pressure(qapp, tmp_path):
    budget = Budget(64 * 64 * 4 * 2)
    store = CapturedFrameStore(budget=budget)
    directory = store.begin(tmp_path)
    keys = []
    colors = ["red", "green", "blue", "white", "black"]
    for color in colors:
        source = image(color)
        keys.append(store.append(source, FrameEncoding(strip_alpha=False)))
        source.fill(QColor("yellow"))
        store.flush()
    assert len(list(directory.glob("*.png"))) == len(colors)
    assert store.diagnostics()["resident_bytes"] <= budget.limit
    budget.limit = 0
    store.maintain()
    assert store.diagnostics()["resident_bytes"] == 0
    assert [store.image(key).pixelColor(0, 0).name() for key in keys] == [
        QColor(color).name() for color in colors
    ]
    assert store.diagnostics()["resident_bytes"] == 0


def test_slow_disk_bounds_accepted_bytes_without_losing_existing_frames(qtbot, tmp_path, monkeypatch):
    store = CapturedFrameStore(budget=Budget(64 * 64 * 4 * 2))
    store.begin(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = store._write

    def slow(entry):
        entered.set()
        assert release.wait(5)
        return original(entry)

    monkeypatch.setattr(store, "_write", slow)
    try:
        first = store.append(image("red"), FrameEncoding())
        qtbot.waitUntil(entered.is_set)
        second = store.append(image("blue"), FrameEncoding())
        with pytest.raises(BufferError, match="Уже принятые кадры"):
            store.append(image("green"), FrameEncoding())
        assert store.pending == 2
        assert store.image(first).pixelColor(0, 0) == QColor("red")
        assert store.image(second).pixelColor(0, 0) == QColor("blue")
    finally:
        release.set()
        store.flush()
    assert store.state(first)["state"] == store.state(second)["state"] == "written"


def test_failed_disk_write_is_explicit_and_keeps_unsaved_frame(qapp, tmp_path, monkeypatch):
    store = CapturedFrameStore(budget=Budget(MiB))
    store.begin(tmp_path)

    def fail(_entry):
        raise OSError("disk full")

    monkeypatch.setattr(store, "_write", fail)
    key = store.append(image(), FrameEncoding())
    with pytest.raises(OSError, match="disk full"):
        store.flush()
    assert store.state(key)["state"] == "failed"
    assert store.image(key).pixelColor(0, 0) == QColor("red")
    with pytest.raises(OSError, match="disk full"):
        store.append(image("blue"), FrameEncoding())
    assert store.take_errors()


def test_manager_stop_is_nonblocking_and_old_indices_stay_available(qtbot, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path)
    manager._frame_store._budget = Budget(MiB)
    for color in ("red", "blue", "green"):
        manager.add_frame(QPixmap.fromImage(image(color)), metadata={"color": color})
    settled = []
    manager.storage_settled.connect(lambda: settled.append(True))
    manager.finish_storage()
    assert settled == []
    qtbot.waitUntil(lambda: bool(settled), timeout=5000)
    assert manager.get_frame_count() == 3
    assert manager.get_frame_metadata(0) == {"color": "red"}
    assert all(Path(manager.get_frame_path(i)).is_file() for i in range(3))
    manager._frame_store._budget = Budget(0)
    manager._frame_store.maintain()
    assert manager.get_frame(0).toImage().pixelColor(0, 0) == QColor("red")
    manager.clear_frames()
    manager.cleanup_storage()


def test_normal_qt_quit_drains_accepted_frames_without_gui_join(tmp_path):
    script = r'''
from pathlib import Path
import sys, time
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap
from screen_selector.capture.domain.frame_manager import FrameManager
app = QApplication([])
manager = FrameManager()
manager.configure_storage(output_dir=sys.argv[1])
manager._frame_store._budget.bytes = lambda resident: 1024 * 1024
write = manager._frame_store._write
def slow(entry):
    time.sleep(.1)
    return write(entry)
manager._frame_store._write = slow
frame = QPixmap(16, 16)
frame.fill()
for _ in range(3):
    manager.add_frame(frame)
QTimer.singleShot(0, app.quit)
app.exec()
assert not manager.storage_pending
assert all(Path(manager.get_frame_path(i)).is_file() for i in range(3))
print("drained")
'''
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "drained" in result.stdout


def test_replaced_series_is_not_poisoned_by_late_old_write_failure(qtbot, tmp_path, monkeypatch):
    store = CapturedFrameStore(budget=Budget(MiB))
    store.begin(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = store._write

    def write(entry):
        if entry.key == 0:
            entered.set()
            assert release.wait(5)
            raise OSError("old series failure")
        return original(entry)

    monkeypatch.setattr(store, "_write", write)
    try:
        store.append(image(), FrameEncoding())
        qtbot.waitUntil(entered.is_set)
        store.begin(tmp_path)
        store.clear(reset_series=False)
        current = store.append(image("blue"), FrameEncoding())
    finally:
        release.set()
        store.flush()
    assert not store.take_errors()
    assert store.state(current)["state"] == "written"
    assert store.image(current).pixelColor(0, 0) == QColor("blue")


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_preview_pixels_match_saved_encoding_before_and_after_eviction(qtbot, tmp_path, monkeypatch, fmt):
    store = CapturedFrameStore(budget=Budget(MiB))
    store.begin(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = store._write

    def slow(entry):
        entered.set()
        assert release.wait(5)
        return original(entry)

    monkeypatch.setattr(store, "_write", slow)
    try:
        key = store.append(image("royalblue"), FrameEncoding(fmt=fmt, grayscale=True))
        qtbot.waitUntil(entered.is_set)
        pending = store.image(key)
        if fmt == "JPEG":
            assert pending is None  # Never publish pixels before lossy encoding.
        else:
            pixel = pending.pixelColor(0, 0)
            assert pixel.red() == pixel.green() == pixel.blue()
        assert store.preview_source(key) is None
    finally:
        release.set()
        store.flush()
    cached = store.image(key)
    assert isinstance(store.preview_source(key), QImage)
    store._budget = Budget(0)
    store.maintain()
    path = store.preview_source(key)
    assert isinstance(path, Path)
    assert store.image(key) == cached == QImage(str(path))


def test_static_filename_template_cannot_overwrite_previous_frames(qapp, tmp_path):
    store = CapturedFrameStore(budget=Budget(MiB))
    directory = store.begin(tmp_path)
    keys = [store.append(image(color), FrameEncoding(filename_template="frame"))
            for color in ("red", "blue", "green")]
    store.flush()
    assert len(list(directory.glob("*.png"))) == len(keys)
    assert len({store.state(key)["path"] for key in keys}) == len(keys)


def test_new_series_diagnostics_count_only_its_own_written_frames(qapp, tmp_path):
    store = CapturedFrameStore(budget=Budget(MiB))
    store.begin(tmp_path)
    for _ in range(3):
        store.append(image(), FrameEncoding())
    store.flush()
    store.begin(tmp_path)
    store.clear(reset_series=False)
    store.append(image("blue"), FrameEncoding())
    store.flush()
    assert store.diagnostics()["written_frames"] == 1


def test_failed_series_creation_preserves_the_previous_timeline(qapp, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path)
    manager._frame_store._budget = Budget(MiB)
    manager.add_frame(QPixmap.fromImage(image()))
    manager.flush_storage()
    previous_path = manager.get_frame_path(0)
    invalid_root = tmp_path / "not-a-directory"
    invalid_root.write_text("blocked")
    with pytest.raises(OSError):
        manager.begin_storage_series(invalid_root, replace_frames=True)
    assert manager.get_frame_count() == 1
    assert manager.get_frame_path(0) == previous_path
    assert manager.get_frame(0).toImage().pixelColor(0, 0) == QColor("red")
    manager.cleanup_storage()
