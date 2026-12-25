from types import SimpleNamespace
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QObject, QRect, QTimer, Signal

from screen_selector.capture.application.recording_controller import RecordingController
from screen_selector.capture.domain.statistics_manager import StatisticsManager
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.capture.modes.simple.simple_capture_processor import SimpleCaptureProcessor


class _FakeCaptureSettings(QObject):
    mode_changed = Signal(str)
    image_series_settings_changed = Signal(object)
    fps_changed = Signal(int)

    def __init__(self, fps: int = 2):
        super().__init__()
        self.fps = fps
        self.current_mode = "automatic"
        self.buffer_settings = SimpleNamespace(
            size_mb=50,
            auto_flush=True,
            flush_threshold=0.8,
        )
        self.image_series_settings = SimpleNamespace(
            jpg_quality=90,
            format="png",
            max_frames=1000,
            auto_cleanup=True,
            png_compression_level=0,
            grayscale=False,
            channel="none",
            strip_alpha=True,
            filename_template="capture_{timestamp}_{index:06d}",
        )


class _FakeSettingsManager:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _FakeFrameManager(QObject):
    storage_failed = Signal(str)
    storage_settled = Signal()

    def __init__(self):
        super().__init__()
        self.storage_options = {}
        self.timeline_id = "test_timeline"
        self.timeline_revision = 0

    def has_external_source(self):
        return False

    def configure_storage(self, **kwargs):
        self.storage_options = kwargs

    def begin_storage_series(self, output_dir=None, *, replace_frames=False):
        if replace_frames:
            self.clear_frames()
        return Path(output_dir or "test-series")

    def finish_storage(self):
        QTimer.singleShot(0, lambda manager=self: manager.storage_settled.emit())

    def clear_external_source(self):
        return None

    def clear_frames(self):
        return None


class _StatisticsSpy:
    def __init__(self):
        self.started_with = []
        self.target_fps = None

    def start_recording_session(self, fps=None):
        self.started_with.append(fps)

    def set_target_fps(self, fps: int):
        self.target_fps = fps

    def pause_recording(self):
        return None

    def resume_recording(self):
        return None

    def stop_recording(self):
        return None

    def add_frame(self, frame):
        del frame


class _FakeCaptureProcessor(SimpleCaptureProcessor):
    """Exercise the real image writer without starting a screen backend."""

    def prepare_capture(self, region):
        self.set_capture_region(region)
        return True

    def capture_frame(self, region):
        del region
        return None

    def get_last_frame_context(self):
        return {}

    def stop_capture(self):
        self.capture_timer.stop()

    def cleanup(self):
        self.stop_capture()


def test_screen_capture_model_keeps_statistics_target_fps_in_sync():
    model = ScreenCaptureModel(settings_manager=_FakeSettingsManager())
    try:
        model.set_fps(2)
        assert model.statistics_manager.get_current_stats()["target_fps"] == 2
    finally:
        model.cleanup()


def test_recording_controller_starts_statistics_session_with_current_fps(monkeypatch, qapp):
    frame_manager = _FakeFrameManager()
    statistics_manager = _StatisticsSpy()
    capture_settings = _FakeCaptureSettings(fps=2)
    controller = RecordingController(frame_manager, statistics_manager, capture_settings)

    processor = _FakeCaptureProcessor()

    monkeypatch.setattr(
        controller,
        "_setup_processor",
        lambda: setattr(controller, "_current_processor", processor),
    )

    controller.set_capture_region(QRect(0, 0, 100, 100))
    controller.start_recording()

    assert statistics_manager.started_with == [2]

    controller.cleanup()


def test_recording_region_failure_preserves_previous_region(monkeypatch, qapp):
    frame_manager = _FakeFrameManager()
    statistics_manager = _StatisticsSpy()
    capture_settings = _FakeCaptureSettings(fps=2)
    controller = RecordingController(frame_manager, statistics_manager, capture_settings)
    processor = _FakeCaptureProcessor()

    controller._current_processor = processor
    original = QRect(10, 20, 300, 200)
    controller.set_capture_region(original)
    original.translate(100, 100)
    calls = []

    def reject_region(region):
        calls.append(region)
        raise ValueError("region rejected")

    monkeypatch.setattr(processor, "set_capture_region", reject_region)
    with pytest.raises(ValueError, match="region rejected"):
        controller.set_capture_region(QRect(0, 0, 50, 50))
    assert len(calls) == 1 and isinstance(calls[0], QRect)
    snapshot = controller.capture_region_snapshot()
    assert snapshot == QRect(10, 20, 300, 200)
    snapshot.translate(1, 1)
    assert controller.capture_region_snapshot() == QRect(10, 20, 300, 200)

    controller.cleanup()


def test_timed_recording_owns_a_disk_series_and_reports_write_failure(monkeypatch, qtbot, tmp_path):
    from PySide6.QtGui import QPixmap
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.capture.domain import frame_manager as frame_manager_module
    from screen_selector.capture.domain import frame_store as frame_store_module

    capture_settings = _FakeCaptureSettings()
    capture_settings.image_series_settings.filename_template = "frame_{index:02d}"
    monkeypatch.setattr(frame_manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    manager = FrameManager()
    processor = _FakeCaptureProcessor()
    controller = RecordingController(manager, _StatisticsSpy(), capture_settings)
    monkeypatch.setattr(
        controller, "_setup_processor",
        lambda: setattr(controller, "_current_processor", processor),
    )
    errors = []
    controller.error_occurred.connect(errors.append)
    controller.set_capture_region(QRect(0, 0, 4, 4))
    frame = QPixmap(4, 4)
    frame.fill()
    try:
        controller.start_recording()
        first_dir = Path(controller.get_recording_output_dir())
        controller._process_captured_frame(frame)
        controller.pause_recording()
        controller.start_recording()
        controller._process_captured_frame(frame)
        assert Path(controller.get_recording_output_dir()) == first_dir
        controller.stop_recording()
        manager.flush_storage()
        qtbot.waitUntil(lambda: not controller._storage_finalizing, timeout=5000)
        assert sorted(path.name for path in first_dir.glob("*.png")) == ["frame_00.png", "frame_01.png"]
        controller.start_recording()
        assert Path(controller.get_recording_output_dir()) != first_dir
        monkeypatch.setattr(
            frame_store_module,
            "save_new_capture_image",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
        )
        controller._process_captured_frame(frame)
        qtbot.waitUntil(lambda: controller.recording_state == "stopped", timeout=5000)
        assert controller.recording_state == "stopped"
        assert len(errors) == 1 and "disk full" in errors[0]
        assert len(list(first_dir.glob("*.png"))) == 2
    finally:
        controller.cleanup()


def test_running_recording_keeps_series_encoding_until_next_start(monkeypatch, qtbot, tmp_path):
    from PySide6.QtGui import QPixmap
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.capture.domain import frame_manager as frame_manager_module

    capture_settings = _FakeCaptureSettings()
    capture_settings.image_series_settings.filename_template = "before_{index:02d}"
    monkeypatch.setattr(frame_manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    manager = FrameManager()
    processor = _FakeCaptureProcessor()
    controller = RecordingController(manager, _StatisticsSpy(), capture_settings)
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 4, 4))
    frame = QPixmap(4, 4)
    frame.fill()
    try:
        controller.start_recording()
        controller._process_captured_frame(frame)
        capture_settings.image_series_settings.filename_template = "after_{index:02d}"
        controller.update_image_sequence_processor_settings()
        controller._process_captured_frame(frame)
        assert controller.is_recording
        first_dir = Path(controller.get_recording_output_dir())
        controller.stop_recording()
        manager.flush_storage()
        qtbot.waitUntil(lambda: not controller._storage_finalizing, timeout=5000)
        assert sorted(p.name for p in first_dir.glob("*.png")) == ["before_00.png", "before_01.png"]
        controller.start_recording()
        second_dir = Path(controller.get_recording_output_dir())
        assert second_dir != first_dir
        controller._process_captured_frame(frame)
        controller.stop_recording()
        manager.flush_storage()
        assert sorted(p.name for p in second_dir.glob("*.png")) == ["after_00.png"]
    finally:
        controller.cleanup()
        manager.flush_storage()


def test_timed_recording_reports_write_failure_after_stop(monkeypatch, qtbot, tmp_path):
    from PySide6.QtGui import QPixmap
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.capture.domain import frame_manager as frame_manager_module
    from screen_selector.capture.domain import frame_store as frame_store_module

    monkeypatch.setattr(frame_manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    writer_started, release_writer = Event(), Event()

    def delayed_failure(*_args, **_kwargs):
        writer_started.set()
        if not release_writer.wait(5):
            raise TimeoutError("writer test gate timed out")
        raise OSError("late disk failure")

    monkeypatch.setattr(frame_store_module, "save_new_capture_image", delayed_failure)
    manager = FrameManager()
    controller = RecordingController(manager, _StatisticsSpy(), _FakeCaptureSettings())
    processor = _FakeCaptureProcessor()
    monkeypatch.setattr(controller, "_setup_processor", lambda: setattr(controller, "_current_processor", processor))
    controller.set_capture_region(QRect(0, 0, 4, 4))
    errors = []
    controller.error_occurred.connect(errors.append)
    frame = QPixmap(4, 4)
    frame.fill()
    try:
        controller.start_recording()
        controller._process_captured_frame(frame)
        assert writer_started.wait(2)
        controller.stop_recording()
        assert controller._storage_finalizing
        release_writer.set()
        qtbot.waitUntil(lambda: not controller._storage_finalizing, timeout=5000)
        assert controller.recording_state == "stopped"
        assert len(errors) == 1 and "late disk failure" in errors[0]
    finally:
        release_writer.set()
        controller.cleanup()


def test_recording_setup_failure_does_not_clear_frames_or_start_timer(monkeypatch, qapp):
    settings = _FakeCaptureSettings()
    frame_manager = _FakeFrameManager()
    cleared, errors = [], []
    frame_manager.clear_frames = lambda: cleared.append(True)
    statistics = _StatisticsSpy()
    controller = RecordingController(frame_manager, statistics, settings)
    controller.set_capture_region(QRect(0, 0, 10, 10))
    processor = _FakeCaptureProcessor()
    controller._image_sequence_processor = processor
    controller.error_occurred.connect(errors.append)

    def fail(_region):
        raise ValueError("failed region setup")

    monkeypatch.setattr(processor, "set_capture_region", fail)
    try:
        controller.start_recording()
        assert controller.recording_state == "stopped"
        assert not controller._capture_timer.isActive()
        assert not cleared and not statistics.started_with
        assert len(errors) == 1 and "failed region setup" in errors[0]
    finally:
        controller.cleanup()


def test_recording_cleanup_keeps_failed_processor_for_retry(monkeypatch, qapp):
    settings = _FakeCaptureSettings()
    controller = RecordingController(_FakeFrameManager(), _StatisticsSpy(), settings)
    processor = _FakeCaptureProcessor()
    controller._image_sequence_processor = controller._current_processor = processor
    calls = []

    def cleanup():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("worker is still stopping")

    monkeypatch.setattr(processor, "cleanup", cleanup)
    controller.cleanup()
    assert controller.get_current_processor() is processor
    settings.mode_changed.emit("disk_images")
    assert controller.get_current_processor() is processor
    controller.cleanup()
    assert controller.get_current_processor() is None
    assert len(calls) == 2


@pytest.mark.parametrize("outcome", ["ready", "cancel", "failure"])
def test_recording_preparation_preserves_frames_until_ready(monkeypatch, qtbot, outcome):
    settings = _FakeCaptureSettings()
    frame_manager, statistics = _FakeFrameManager(), _StatisticsSpy()
    controller = RecordingController(frame_manager, statistics, settings)
    processor = _FakeCaptureProcessor()
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 10, 10))
    cleared, started, errors, stopped, aborted = [], [], [], [], []
    frame_manager.clear_frames = lambda: cleared.append(True)
    controller.recording_started.connect(lambda: started.append(True))
    controller.recording_stopped.connect(lambda: stopped.append(True))
    controller.recording_start_aborted.connect(lambda: aborted.append(True))
    controller.error_occurred.connect(errors.append)
    state = [False]
    def prepare(_region):
        if isinstance(state[0], Exception):
            raise state[0]
        return state[0]
    monkeypatch.setattr(processor, "prepare_capture", prepare)
    try:
        controller.start_recording()
        controller.start_recording()
        assert controller.recording_state == "starting"
        assert not cleared and not statistics.started_with
        assert not controller._capture_timer.isActive()
        if outcome == "cancel":
            controller.stop_recording()
            state[0] = True
            controller._start_gate._poll()
            assert controller.recording_state == "stopped"
            assert not cleared and not started
        else:
            state[0] = True if outcome == "ready" else RuntimeError("source lost")
            qtbot.waitUntil(lambda: controller.recording_state != "starting")
            assert bool(cleared) == (outcome == "ready")
            assert bool(started) == (outcome == "ready")
            assert bool(errors) == (outcome == "failure")
        assert not stopped
        assert bool(aborted) == (outcome != "ready")
    finally:
        controller.cleanup()


def test_capture_read_failure_stops_timer_and_reports_once(monkeypatch, qtbot):
    controller = RecordingController(_FakeFrameManager(), _StatisticsSpy(), _FakeCaptureSettings())
    processor = _FakeCaptureProcessor()
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 10, 10))
    errors = []
    controller.error_occurred.connect(errors.append)
    def fail(_region):
        raise RuntimeError("device removed")
    monkeypatch.setattr(processor, "capture_frame", fail)
    try:
        controller.start_recording()
        controller._capture_frame()
        controller._capture_frame()
        qtbot.waitUntil(lambda: controller.recording_state == "stopped")
        assert controller.recording_state == "stopped"
        assert not controller._capture_timer.isActive()
        assert len(errors) == 1 and "device removed" in errors[0]
    finally:
        controller.cleanup()


def test_readiness_callback_cannot_revive_a_cancelled_recording(monkeypatch, qtbot):
    controller = RecordingController(_FakeFrameManager(), _StatisticsSpy(), _FakeCaptureSettings())
    processor = _FakeCaptureProcessor()
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 10, 10))
    def prepare(_region):
        controller.stop_recording()
        return True
    monkeypatch.setattr(processor, "prepare_capture", prepare)
    try:
        controller.start_recording()
        assert controller.recording_state == "stopped"
        assert not controller._capture_timer.isActive()
        assert not controller.statistics_manager.started_with
    finally:
        controller.cleanup()


def test_statistics_new_session_resets_pause_and_uses_elapsed_clock(monkeypatch, qapp):
    import screen_selector.capture.domain.statistics_manager as module

    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    manager = StatisticsManager()
    manager.start_recording_session(4)
    now[0] = 2.0
    manager.set_total_frames(8)
    manager.pause_recording()
    now[0] = 12.0
    assert manager.get_recording_duration() == 12.0
    assert manager.get_active_recording_duration() == 2.0
    assert manager.get_total_pause_duration() == 10.0
    manager.resume_recording()
    now[0] = 14.0
    manager.set_total_frames(12)
    assert manager.get_stats_dict()["actual_fps"] == 3.0
    manager.pause_recording()
    manager.end_recording_session()
    now[0] = 20.0
    manager.start_recording_session()
    now[0] = 22.0
    manager.set_total_frames(4)
    assert not manager.is_paused()
    assert manager.get_total_pause_duration() == 0
    assert manager.get_active_recording_duration() == 2.0
    assert manager.get_stats_dict()["actual_fps"] == 2.0


def test_statistics_resumes_selected_intervals_without_enabling_stopped_monitoring(qapp):
    manager = StatisticsManager()
    try:
        manager.start_monitoring(stats_interval=1234, memory_interval=2345)
        manager.start_recording_session()
        manager.pause_recording()
        assert not manager._stats_timer.isActive()
        manager.resume_recording()
        assert manager._stats_timer.isActive()
        assert manager._stats_timer.interval() == 1234
        assert manager._memory_timer.interval() == 2345
        manager.stop_recording()
        manager.start_recording_session()
        assert manager._stats_timer.isActive()
        manager.pause_recording()
        manager.stop_monitoring()
        manager.resume_recording()
        assert not manager._stats_timer.isActive()
        assert not manager._memory_timer.isActive()
    finally:
        manager.stop_monitoring()
