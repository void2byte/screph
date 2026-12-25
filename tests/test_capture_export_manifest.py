from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from screen_selector.capture.application.export_controller import (
    ExportController,
    ExportFramesRequest,
    ExportJob,
    FrameExportSelection,
)


class _FakeFrameManager(QObject):
    frame_added = Signal(int)

    def __init__(self, frames=None):
        super().__init__()
        self._frames = list(frames or [])

    def get_frame_count(self) -> int:
        return len(self._frames)

    def get_current_frame_number(self) -> int:
        return 0

    def get_frame(self, index: int):
        return self._frames[index] if 0 <= index < len(self._frames) else None

    def is_uncached_video_frame(self, _index: int) -> bool:
        return False


class _FakeCaptureSettings(QObject):
    auto_save_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.fps = 12
        self.auto_save = False
        self.export_settings = SimpleNamespace(
            auto_save_interval=100,
            png_compression_level=9,
            png_strip_alpha=True,
        )


def test_capture_export_manifest_has_role_contract_and_assets(tmp_path: Path):
    controller = ExportController(_FakeFrameManager(), _FakeCaptureSettings())
    image = QImage(5, 7, QImage.Format.Format_RGB32)
    selection = FrameExportSelection(
        start_frame=3,
        end_frame=4,
        selection_id="sel_a",
        source="timeline",
        label="Interesting frames",
        tags=("ui",),
        note="two frames",
    )
    job = ExportJob(
        export_path=str(tmp_path / "selection_001_000004_000005"),
        frames=[image, image],
        selection=selection,
    )

    controller._write_export_manifest(
        str(tmp_path),
        [job],
        ExportFramesRequest(format="png", selection=selection),
    )

    manifest = json.loads((tmp_path / "export_manifest.json").read_text(encoding="utf-8"))
    sidecar = json.loads(
        (tmp_path / "selection_001_000004_000005" / "selection_export.json").read_text(
            encoding="utf-8"
        )
    )

    assert manifest["json_role"] == "capture_export_manifest"
    assert manifest["schema_version_semver"] == "0.2.0"
    assert manifest["producer"] == "Screph"
    assert manifest["coordinate_contract"] == {
        "space": "capture_timeline_frame_index",
        "units": "frame",
        "origin": "zero_based",
        "fps": 12,
    }
    assert manifest["assets"][0]["ref"].endswith("frame_000001.png")
    assert manifest["assets"][0]["frame_index"] == 3
    assert manifest["assets"][0]["size_px"] == {"w": 5, "h": 7}
    assert manifest["jobs"][0]["selection"]["selection_id"] == "sel_a"

    assert sidecar["json_role"] == "capture_selection_export"
    assert sidecar["schema_version_semver"] == "0.2.0"
    assert sidecar["assets"][1]["ref"] == "frame_000002.png"
    assert sidecar["assets"][1]["frame_index"] == 4

    controller.cleanup()


def test_capture_export_sync_writes_frames_and_manifest(tmp_path: Path):
    image = QImage(4, 3, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    controller = ExportController(
        _FakeFrameManager([image]),
        _FakeCaptureSettings(),
    )

    assert controller.export_png_sync(str(tmp_path)) is True

    assert (tmp_path / "frame_000001.png").exists()
    manifest = json.loads((tmp_path / "export_manifest.json").read_text(encoding="utf-8"))
    assert manifest["metadata"]["frame_count"] == 1
    assert manifest["metadata"]["current_frame"] == 0
    assert manifest["assets"][0]["ref"] == "frame_000001.png"

    controller.cleanup()


@pytest.mark.parametrize("valid_image", [False, True])
def test_async_png_export_publishes_manifest_only_after_success(qtbot, tmp_path, valid_image):
    image = QImage(4, 3, QImage.Format.Format_RGB32) if valid_image else QImage()
    if valid_image:
        image.fill(0xFF336699)
    controller = ExportController(_FakeFrameManager([image]), _FakeCaptureSettings())
    try:
        with qtbot.waitSignal(controller.export_finished, timeout=5000) as result:
            assert controller._export_png_internal(str(tmp_path)) is True
            assert not (tmp_path / "export_manifest.json").exists()
            controller.capture_settings.fps = 99
        assert result.args[0] is valid_image
        assert (tmp_path / "export_manifest.json").exists() is valid_image
        assert (tmp_path / "frame_000001.png").exists() is valid_image
        assert not controller.is_exporting
        if valid_image:
            assert not QImage(str(tmp_path / "frame_000001.png")).isNull()
            manifest = json.loads((tmp_path / "export_manifest.json").read_text(encoding="utf-8"))
            assert manifest["coordinate_contract"]["fps"] == 12
    finally:
        controller.cleanup()


def test_sync_png_failure_does_not_publish_success_manifest(tmp_path):
    controller = ExportController(_FakeFrameManager([QImage()]), _FakeCaptureSettings())
    try:
        assert controller.export_png_sync(str(tmp_path)) is False
        assert not (tmp_path / "export_manifest.json").exists()
    finally:
        controller.cleanup()


def test_selection_clipping_keeps_asset_indices_and_rejects_missing_frames(tmp_path):
    image = QImage(4, 3, QImage.Format_RGB32)
    image.fill(0xFF336699)
    manager = _FakeFrameManager([image, image, image])
    controller = ExportController(manager, _FakeCaptureSettings())
    try:
        request = ExportFramesRequest(selection=FrameExportSelection(-5, 1))
        assert controller.export_png_sync(str(tmp_path / "clipped"), request)
        manifest = json.loads((tmp_path / "clipped/export_manifest.json").read_text("utf-8"))
        assert [asset["frame_index"] for asset in manifest["assets"]] == [0, 1]
        assert manifest["jobs"][0]["selection"]["start_frame"] == 0
        assert not controller.export_png_sync(
            str(tmp_path / "outside"),
            ExportFramesRequest(selection=FrameExportSelection(8, 9)),
        )
        assert not (tmp_path / "outside").exists()
        manager._frames[1] = None
        assert not controller.export_png_sync(str(tmp_path / "missing"))
        assert not (tmp_path / "missing").exists()
    finally:
        controller.cleanup()


@pytest.mark.parametrize("existing_name", ["frame_000001.png", "frame_000002.png", "export_manifest.json"])
def test_export_preflight_preserves_an_existing_bundle(tmp_path, existing_name):
    image = QImage(4, 3, QImage.Format_RGB32)
    image.fill(0xFF336699)
    existing = tmp_path / existing_name
    existing.write_bytes(b"previous export")
    controller = ExportController(_FakeFrameManager([image, image]), _FakeCaptureSettings())
    try:
        assert not controller.export_png_sync(str(tmp_path))
        assert {path.name for path in tmp_path.iterdir()} == {existing_name}
        assert existing.read_bytes() == b"previous export"
    finally:
        controller.cleanup()


@pytest.mark.parametrize("action", ["cancel", "cleanup", "destroy"])
def test_png_export_keeps_worker_alive_until_cooperative_exit(qtbot, tmp_path, monkeypatch, action):
    import shiboken6
    from runtime.qt_jobs import _ACTIVE_JOBS
    from screen_selector.capture.application import export_controller as module

    entered, release = threading.Event(), threading.Event()
    original = module._save_png_frame
    images_seen = []

    def blocked_save(image, *args, **kwargs):
        images_seen.append((image.pixel(0, 0), kwargs["strip_alpha"]))
        entered.set()
        assert release.wait(5)
        return original(image, *args, **kwargs)

    monkeypatch.setattr(module, "_save_png_frame", blocked_save)
    image = QImage(4, 3, QImage.Format_RGB32)
    image.fill(0xFF336699)
    controller = ExportController(_FakeFrameManager([image, image]), _FakeCaptureSettings())
    result_events = []
    controller.export_finished.connect(lambda *args: result_events.append(args))
    try:
        assert controller._export_png_internal(str(tmp_path))
        qtbot.waitUntil(entered.is_set)
        image.fill(0xFF000000)
        controller.capture_settings.export_settings.png_strip_alpha = False
        thread = controller._jobs._thread
        operation_id = controller._jobs.active_request.job_id
        started = time.monotonic()
        if action == "cancel":
            controller.cancel_export()
            assert controller.is_exporting
            assert not controller._export_png_internal(str(tmp_path / "second"))
        elif action == "cleanup":
            controller.cleanup()
            controller.capture_settings.auto_save_changed.emit(True)
            assert not controller._auto_save_timer.isActive()
        else:
            shiboken6.delete(controller)
            with pytest.raises(RuntimeError, match="capture.export_owner_unavailable"):
                controller.export_operation_status(operation_id)
            with pytest.raises(RuntimeError, match="capture.export_owner_unavailable"):
                controller.cancel_export_operation(operation_id)
        assert time.monotonic() - started < 0.5
        assert thread in _ACTIVE_JOBS
    finally:
        release.set()
        qtbot.waitUntil(lambda: thread not in _ACTIVE_JOBS, timeout=5000)
        if shiboken6.isValid(controller):
            controller.cleanup()
    assert images_seen == [(0xFF336699, True)]
    assert not (tmp_path / "export_manifest.json").exists()
    assert len(result_events) == (1 if action == "cancel" else 0)
    if result_events:
        assert result_events[0][0] is False
    if shiboken6.isValid(controller):
        assert controller.export_operation_status(operation_id)["state"] == "cancelled"


def test_autosave_retries_failures_and_tracks_new_frames_in_a_full_buffer(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.application import export_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *_: tmp_path)
    image = QImage(4, 3, QImage.Format_RGB32)
    image.fill(0xFF336699)
    settings = _FakeCaptureSettings()
    settings.export_settings.auto_save_interval = 1
    manager = _FakeFrameManager([image])
    controller = ExportController(manager, settings)
    triggered = []
    controller.auto_save_triggered.connect(lambda: triggered.append(True))
    original = module._save_png_frame
    try:
        settings.auto_save = True
        monkeypatch.setattr(module, "_save_png_frame", lambda *_args, **_kwargs: False)
        with qtbot.waitSignal(controller.export_finished, timeout=5000) as failure:
            controller._check_auto_save()
        assert failure.args[0] is False
        assert controller._last_auto_save_count == 0
        assert not triggered
        monkeypatch.setattr(module, "_save_png_frame", original)
        with qtbot.waitSignal(controller.export_finished, timeout=5000):
            controller._check_auto_save()
        assert controller._last_auto_save_count == 1
        with qtbot.waitSignal(controller.export_finished, timeout=5000):
            manager.frame_added.emit(0)  # The ring buffer still contains one frame.
        assert controller._last_auto_save_count == 2
        assert len(triggered) == 2
        assert len(list(tmp_path.glob("*/export_manifest.json"))) == 2
    finally:
        controller.cleanup()


def test_video_export_is_reserved_until_worker_exits(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.application import export_controller as module

    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    image = QImage(4, 3, QImage.Format_RGB32)
    manager = _FakeFrameManager([image])
    manager.get_timeline_media_clips = lambda: [{
        "source_kind": "video_file", "source_path": "fixture.mp4",
        "fps": 12, "width": 4, "height": 3, "frame_count": 1,
    }]
    controller = ExportController(manager, _FakeCaptureSettings())

    def export(_editor, request, *, progress_callback, cancel_check):
        progress_callback(0, 1)
        entered.set()
        assert release.wait(5)
        assert cancel_check()
        returned.set()
        return request.output_path

    monkeypatch.setattr(module.VideoCutEditor, "export_timeline_video", export)
    try:
        with qtbot.waitSignal(controller.export_finished, timeout=5000) as result:
            assert controller.export_timeline_video(str(tmp_path / "result.mp4"))
            qtbot.waitUntil(entered.is_set)
            controller.cancel_export()
            assert controller.is_exporting
            assert not controller.export_timeline_video(str(tmp_path / "other.mp4"))
            assert not controller.export_png_sync(str(tmp_path / "png"))
            release.set()
        assert returned.is_set()
        assert result.args[0] is False
        assert not controller.is_exporting
    finally:
        release.set()
        controller.cleanup()
        qtbot.waitUntil(lambda: not controller.is_exporting, timeout=5000)
