"""Real isolated child/Qt event-loop regressions; no camera, URL or model calls."""
from __future__ import annotations

from dataclasses import replace
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.application.live_process import LiveDeadlines
from screph_capture.live_protocol import LiveFrame, LiveSourceRequest, encode_message, decode_message
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain import frame_manager as frame_manager_module


def synthetic_command():
    return [sys.executable, "-u", "-m", "application_test_lab.fixtures.live_capture_worker"]


class Settings(QObject):
    fps_changed = Signal(int)
    source_settings_changed = Signal(object)
    fps = 30

    def __init__(self):
        super().__init__()
        self.buffer_settings = SimpleNamespace(size_mb=1024)
        self.image_series_settings = SimpleNamespace(
            format="png", jpg_quality=90, png_compression_level=1,
            strip_alpha=True, grayscale=False, channel="none",
            filename_template="live_{index:04d}",
        )
        self.source_settings = SimpleNamespace(
            source_type="camera", camera_index=0, backend="auto", stream_url="",
            source_last_directory="", source_path="", source_paths=[])

    def source(self, mode):
        self.source_settings.camera_index = mode
        self.source_settings_changed.emit(self.source_settings)


@pytest.fixture
def live(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(frame_manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    owner = QWidget()
    settings = Settings()
    manager = FrameManager()
    old = QPixmap(8, 8)
    old.fill(QColor(80, 90, 100))
    manager.add_frame(old)
    controller = SourceController(manager, settings, owner)
    host = controller._live
    host._command_factory = synthetic_command
    host.deadlines = LiveDeadlines(stop_ms=450, reap_ms=2000)
    errors, previews = [], []
    controller.error_occurred.connect(errors.append)
    controller.preview_updated.connect(lambda p: previews.append(p.toImage().pixelColor(0, 0)))
    result = SimpleNamespace(owner=owner, settings=settings, manager=manager,
                             controller=controller, host=host, errors=errors, previews=previews)
    yield result
    if isValid(controller):
        controller.cleanup()
    qtbot.waitUntil(lambda: host.snapshot()["process_count"] == 0, timeout=6000)
    if isValid(owner):
        owner.deleteLater()
    manager.deleteLater()
    settings.deleteLater()


def ready(qtbot, live):
    qtbot.waitUntil(lambda: live.controller.stream_state == "playing", timeout=15000)


def test_calibration_uses_actual_owned_preview_provenance(live, qtbot):
    assert live.controller.start_live_source()
    ready(qtbot, live)
    qtbot.waitUntil(lambda: bool(live.controller.last_live_frame_metadata.get("calibration_source")), timeout=4000)
    controller = live.controller
    source = controller.calibration_source_context()
    snapshot = controller.calibration_frame_snapshot()
    assert snapshot["source_key"] == source["source_revision"]
    assert snapshot["image"].shape[:2] == tuple(reversed(source["geometry"]["image_size"]))
    assert snapshot["provenance"]["calibration_source"] == source
    assert controller.calibration_provenance_for_preview(controller._last_preview)["live_source"]["calibration_source"] == source
    wrong = QPixmap(controller._last_preview.size())
    wrong.fill(QColor(255, 0, 0))
    assert controller.calibration_provenance_for_preview(wrong) == {}
    metadata = controller.last_live_frame_metadata
    controller.last_live_frame_metadata = {key: value for key, value in metadata.items() if key != "calibration_source"}
    with pytest.raises(ValueError, match="происхождение"):
        controller.calibration_source_context()
    controller.last_live_frame_metadata = metadata


@pytest.mark.parametrize("mode,phase", [(1, "open"), (2, "read"), (3, "release")])
def test_delayed_native_operations_do_not_block_gui(live, qtbot, mode, phase):
    live.settings.source(mode)
    heartbeats = []
    timer = QTimer(live.owner)
    timer.setInterval(10)
    timer.timeout.connect(lambda: heartbeats.append(time.monotonic()))
    timer.start()
    assert live.controller.start_live_source()
    if phase == "release":
        ready(qtbot, live)
        live.controller.stop_live_source()
    qtbot.waitUntil(lambda: live.host.snapshot()["native_phase"] == phase, timeout=15000)
    before = len(heartbeats)
    qtbot.waitUntil(lambda: len(heartbeats) >= before + 10, timeout=500)
    if phase != "release":
        ready(qtbot, live)
        assert live.host.snapshot()["contained"]
    else:
        qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=4000)
        assert not live.host.snapshot()["forced_stop"]
    assert not live.errors


@pytest.mark.parametrize("mode,phase", [(4, "open"), (5, "read"), (6, "release")])
def test_hung_native_is_killed_and_reaped_without_gui_wait(live, qtbot, mode, phase):
    live.settings.source(mode)
    assert live.controller.start_live_source()
    if phase == "release":
        ready(qtbot, live)
        live.controller.stop_live_source()
    qtbot.waitUntil(lambda: live.host.snapshot()["native_phase"] == phase, timeout=15000)
    started = time.monotonic()
    live.controller.stop_live_source()
    assert time.monotonic() - started < 0.2
    assert live.host.snapshot()["process_count"] == 1
    qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=5000)
    assert live.host.snapshot()["forced_stop"]
    assert live.controller.stream_state == "stopped"


def test_cancel_start_preserves_old_frames_and_aborts_once(live, qtbot):
    live.settings.source(4)
    events = []
    live.controller.recording_started.connect(lambda: events.append("started"))
    live.controller.recording_start_aborted.connect(lambda: events.append("aborted"))
    assert live.controller.start_recording()
    assert live.controller.recording_state == "starting"
    qtbot.waitUntil(lambda: live.host.snapshot()["native_phase"] == "open", timeout=15000)
    assert live.manager.get_frame_count() == 1
    assert live.manager.get_frame(0).toImage().pixelColor(0, 0) == QColor(80, 90, 100)
    assert live.controller.stop_recording()
    qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=5000)
    assert events == ["aborted"]
    assert live.manager.get_frame_count() == 1


def test_record_pause_resume_and_exact_owned_frame_provenance(live, qtbot):
    startup_events = []
    live.controller.output_path_ready.connect(
        lambda path: startup_events.append(("path", path))
    )
    live.controller.recording_started.connect(
        lambda: startup_events.append(("started", ""))
    )
    assert live.controller.start_recording()
    assert live.manager.get_frame_count() == 1  # request acceptance is not a commit
    qtbot.waitUntil(lambda: live.controller.is_recording, timeout=15000)
    assert [event[0] for event in startup_events] == ["path", "started"]
    output_dir = Path(startup_events[0][1])
    assert output_dir.is_dir()
    qtbot.waitUntil(lambda: live.manager.get_frame_count() >= 2, timeout=4000)
    assert Path(live.manager.get_frame_path(0)).parent == output_dir
    first = live.manager.get_frame(0).toImage().copy()
    metadata = live.manager.get_frame_metadata(0)["live_source"]
    assert metadata["sequence"] > 0 and metadata["acquired_unix_ns"] > 0
    assert metadata["source_identity"] == live.controller._live_request.identity
    assert metadata["timestamp_quality"] == "host_read_completion_not_device_pts"
    assert live.controller.pause_recording()
    count = live.manager.get_frame_count()
    preview_count = len(live.previews)
    qtbot.waitUntil(lambda: len(live.previews) >= preview_count + 2, timeout=4000)
    assert live.manager.get_frame_count() == count
    assert live.controller.resume_recording()
    qtbot.waitUntil(lambda: live.manager.get_frame_count() > count, timeout=4000)
    assert live.manager.get_frame(0).toImage() == first
    assert live.controller.stop_recording()
    live.manager.flush_storage()
    assert all(Path(live.manager.get_frame_path(index)).is_file()
               for index in range(live.manager.get_frame_count()))
    assert live.controller.stream_state == "playing"


@pytest.mark.parametrize("mode,started", [(7, False), (8, True)])
def test_error_retains_frames_and_records_terminal_state_once(live, qtbot, mode, started):
    live.settings.source(mode)
    starts, stops, aborts = [], [], []
    live.controller.recording_started.connect(lambda: starts.append(True))
    live.controller.recording_stopped.connect(lambda: stops.append(True))
    live.controller.recording_start_aborted.connect(lambda: aborts.append(True))
    assert live.controller.start_recording()
    qtbot.waitUntil(lambda: bool(live.errors), timeout=15000)
    qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=5000)
    if started:
        qtbot.waitUntil(lambda: len(stops) == 1, timeout=5000)
    assert len(live.errors) == 1
    assert starts == ([True] if started else [])
    assert stops == ([True] if started else [])
    assert aborts == ([] if started else [True])
    assert live.manager.get_frame_count() >= 1
    if not started:
        assert live.manager.get_frame(0).toImage().pixelColor(0, 0) == QColor(80, 90, 100)


def test_rapid_source_replacement_coalesces_and_rejects_old_packet(live, qtbot):
    live.settings.source(2)
    assert live.controller.start_live_source()
    qtbot.waitUntil(lambda: live.host.snapshot()["native_phase"] == "read", timeout=15000)
    old = live.controller._live_request
    for i in range(20):
        live.settings.source(1 if i % 2 else 0)
    live.settings.source(0)
    assert live.host.snapshot()["process_count"] == 1 and live.host.snapshot()["pending"] == 1
    ready(qtbot, live)
    assert live.host.snapshot()["processes_started"] == 2
    assert all(color.blue() == 0 for color in live.previews)
    assert live.host.snapshot()["discarded"] >= 1
    count = len(live.previews)
    frame = LiveFrame(old.generation, old.identity, 99, 1, 1, 3, 1, 1, b"\x02\x02\x02")
    assert live.controller._emit_preview_from_frame(frame) is None
    assert len(live.previews) == count


def test_backpressure_has_one_reply_and_no_per_frame_event_queue(live, qtbot):
    assert live.controller.start_live_source()
    ready(qtbot, live)
    live.controller._capture_timer.stop()
    live.host.request_frame()
    qtbot.waitUntil(lambda: live.host.snapshot()["latest_count"] == 1, timeout=5000)
    before = live.host.snapshot()["frames_received"]
    for _ in range(100):
        live.host.request_frame()
    qtbot.wait(150)
    state = live.host.snapshot()
    assert state["frames_received"] == before and state["latest_count"] == 1
    assert state["awaiting"] == ""
    assert state["max_buffer_bytes"] < 10000


def test_owner_destruction_retains_process_until_reaped(live, qtbot):
    live.settings.source(5)
    assert live.controller.start_live_source()
    qtbot.waitUntil(lambda: live.host.snapshot()["native_phase"] == "read", timeout=15000)
    pid = live.host.snapshot()["pid"]
    assert pid and pid != os.getpid()
    import psutil
    owned_pids = [pid, *(child.pid for child in psutil.Process(pid).children(recursive=True))]
    live.owner.deleteLater()
    qtbot.waitUntil(lambda: not isValid(live.owner), timeout=2000)
    qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=5000)
    assert live.host.snapshot()["forced_stop"]
    qtbot.waitUntil(lambda: not any(psutil.pid_exists(item) for item in owned_pids), timeout=3000)


def test_cleanup_blocks_restart_and_gui_callback_cannot_record_stale_frame(live, qtbot):
    live.controller.preview_updated.connect(lambda _p: live.controller.stop_live_source())
    assert live.controller.start_recording()
    qtbot.waitUntil(lambda: live.host.snapshot()["processes_started"] > 0 and live.controller.stream_state == "stopped", timeout=15000)
    assert live.manager.get_frame_count() == 0
    live.controller.cleanup()
    assert not live.controller.start_live_source()
    assert not live.controller.start_recording()


def test_frame_protocol_copies_and_rejects_oversize_header():
    pixels = bytearray([1, 2, 3])
    header = {"generation": 1, "source_identity": "live:x", "sequence": 1,
              "width": 1, "height": 1, "channels": 3,
              "acquired_unix_ns": 1, "acquired_monotonic_ns": 1}
    packet = LiveFrame.from_message(header, pixels)
    pixels[:] = b"\x00\x00\x00"
    assert packet.pixels == b"\x01\x02\x03"
    buffer = bytearray(encode_message(header, packet.pixels))
    h, raw = decode_message(buffer)
    assert not buffer and raw == packet.pixels
    with pytest.raises(ValueError):
        decode_message(bytearray(b"\xff\xff\xff\xff"))


def test_child_device_open_read_release_have_single_owner_and_explicit_backend(monkeypatch):
    from screen_selector.capture.application.live_capture import OpenCVLiveDevice
    calls = []
    class Capture:
        def open(self, target, backend): calls.append(("open", target, backend)); return False
        def isOpened(self): return False
        def release(self): calls.append(("release",))
    monkeypatch.setitem(sys.modules, "cv2", SimpleNamespace(VideoCapture=Capture, CAP_FFMPEG=1900, CAP_ANY=0))
    device = OpenCVLiveDevice()
    with pytest.raises(RuntimeError):
        device.open(LiveSourceRequest(1, "camera", 8, "ffmpeg"))
    device.release()
    assert calls == [("open", 8, 1900), ("release",)]


def test_qt_application_quit_waits_asynchronously_for_owned_child(tmp_path):
    script = r"""
import json, sys
from PySide6.QtCore import QCoreApplication, QTimer
from screen_selector.capture.application.live_process import LiveCaptureProcess, LiveDeadlines
from screph_capture.live_protocol import LiveSourceRequest
app = QCoreApplication([])
host = LiveCaptureProcess(command_factory=lambda: [sys.executable, '-u', '-m', 'application_test_lab.fixtures.live_capture_worker'], deadlines=LiveDeadlines(stop_ms=100))
host.start(LiveSourceRequest(1, 'camera', 5, 'auto'))
pids = []
def tick():
    if host.snapshot()['native_phase'] == 'read' and not pids:
        pids.append(host.snapshot()['pid'])
        app.quit()
timer = QTimer(); timer.timeout.connect(tick); timer.start(20)
QTimer.singleShot(20000, app.exit)
app.exec()
print(json.dumps({'pid': pids, 'state': host.snapshot(), 'remaining': len(app._capture_live_registry.hosts)}))
"""
    result = subprocess.run([sys.executable, "-u", "-c", script], cwd=Path(__file__).parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["pid"] and data["remaining"] == 0 and data["state"]["process_count"] == 0
    assert "Destroyed while" not in result.stderr


def test_late_media_preview_cannot_replace_live_pixels(live, qtbot):
    assert live.controller.start_live_source()
    ready(qtbot, live)
    before = len(live.previews)
    frame = QPixmap(4, 4)
    frame.fill(QColor(255, 0, 0))
    live.controller._on_video_preview_updated(frame)
    assert len(live.previews) == before
    assert live.controller._last_preview.toImage().pixelColor(0, 0) != QColor(255, 0, 0)


def test_reentrant_new_start_survives_old_stop_and_error(live, qtbot):
    live.settings.source(7)
    starts = []
    def replace_on_stop(state):
        if state == "stopping" and not starts:
            starts.append(True)
            live.settings.source_settings.camera_index = 0
            assert live.controller.start_live_source()
    live.controller.stream_state_changed.connect(replace_on_stop)
    assert live.controller.start_live_source()
    ready(qtbot, live)
    assert starts == [True]
    assert not live.errors  # The old failure cannot overwrite the newer request's UI.
    assert live.controller._live_request.target == 0
    assert live.host.snapshot()["processes_started"] == 2


def test_native_read_deadline_stops_without_losing_previous_frames(live, qtbot):
    live.settings.source(5)
    live.host.deadlines = LiveDeadlines(read_ms=150, stop_ms=100)
    assert live.controller.start_recording()
    qtbot.waitUntil(lambda: bool(live.errors), timeout=15000)
    qtbot.waitUntil(lambda: live.host.snapshot()["process_count"] == 0, timeout=5000)
    assert "live_read_timeout" in live.errors[0]
    assert live.manager.get_frame(0).toImage().pixelColor(0, 0) == QColor(80, 90, 100)
    assert live.host.snapshot()["forced_stop"]


def test_conversion_failure_cannot_publish_error_over_reentrant_replacement(live, qtbot, monkeypatch):
    from screen_selector.capture.application import live_capture
    convert = live_capture.frame_to_pixmap
    failed = []
    def fail_once(frame):
        if not failed:
            failed.append(True)
            raise ValueError("injected conversion failure")
        return convert(frame)
    monkeypatch.setattr(live_capture, "frame_to_pixmap", fail_once)
    replacements = []
    def restart(state):
        if state == "stopping" and not replacements:
            replacements.append(True)
            assert live.controller.start_live_source()
    live.controller.stream_state_changed.connect(restart)
    assert live.controller.start_live_source()
    ready(qtbot, live)
    assert failed == [True] and replacements == [True]
    assert live.host.snapshot()["processes_started"] == 2
    assert not live.errors and live.previews
