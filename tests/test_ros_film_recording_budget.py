"""ROS recording capacity stays explicit while the shared default remains bounded."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.ros_film.execution import ROS_FILM_RECORDING_MAX_BYTES
from experiments.ros_film import run_film


@pytest.mark.parametrize("remaining,passes", [(1000, True), (1, False)])
def test_ros_recording_budget_reaches_png_writer(qapp, tmp_path, remaining, passes):
    ex = QObject()
    ex.output = tmp_path
    recording = TourRecording(ex, video=True, max_bytes=ROS_FILM_RECORDING_MAX_BYTES)
    recording.timer.stop()
    assert recording.writer.max_bytes == 4_000_000_000
    recording.writer.bytes_written = ROS_FILM_RECORDING_MAX_BYTES - remaining
    recording.writer.submit("frames/000000.png", 1, 1, bytes((10, 20, 30, 255)))
    if passes:
        recording.writer.close()
        assert recording.writer.written == 1
    else:
        with pytest.raises(RuntimeError, match="Превышен лимит размера кадров фильма"):
            recording.writer.close()
    assert not recording.writer.thread.is_alive()
    assert (tmp_path / "frames/000000.png").exists() is passes


def test_shared_recording_keeps_two_gb_default(qapp, tmp_path):
    ex = QObject()
    ex.output = tmp_path
    recording = TourRecording(ex, video=True)
    recording.timer.stop()
    assert recording.writer.max_bytes == 2_000_000_000
    recording.writer.close()


@pytest.mark.parametrize("free,passes", [(4_999_999_999, False), (5_000_000_000, True)])
def test_ros_video_preflight_requires_five_gb(monkeypatch, tmp_path, free, passes):
    monkeypatch.setattr(run_film.shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    if passes:
        assert run_film.verify_free_space(tmp_path, record_video=True) == 5_000_000_000
    else:
        with pytest.raises(ValueError, match="5,000,000,000"):
            run_film.verify_free_space(tmp_path, record_video=True)
