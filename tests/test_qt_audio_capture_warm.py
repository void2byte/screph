from types import SimpleNamespace
from pathlib import Path

import pyaudio
from PySide6.QtWidgets import QApplication

from voice_control.microphone.qt_audio_capture import QtAudioCapture
from voice_control.microphone.qt_audio_runnable import AudioCaptureRunnable


_APP = QApplication.instance() or QApplication([])


def test_warm_runnable_discards_audio_while_paused():
    runnable = AudioCaptureRunnable(start_active=False)
    runnable._is_running = True

    result = runnable._on_audio_data(b"\x01\x00" * 8, 8, {}, 0)

    assert result == (None, pyaudio.paContinue)
    assert runnable.frames == []
    assert runnable.audio_buffer.get_all_bytes() == b""


def test_warm_runnable_restarts_capture_without_reopening_stream():
    runnable = AudioCaptureRunnable(start_active=False)
    starts = []
    runnable.signals.started.connect(lambda: starts.append("started"))
    runnable.frames = [b"old"]
    runnable.audio_buffer.add_bytes(b"old")
    runnable._stream_ready = True

    assert runnable.begin_capture() is True

    assert runnable._capture_enabled is True
    assert runnable.frames == []
    assert runnable.audio_buffer.get_all_bytes() == b""
    assert starts == ["started"]
    assert runnable.pause_capture() is True
    assert runnable._capture_enabled is False


def test_capture_stop_closes_runnable_and_releases_session_stream():
    class _Runnable:
        frames = [b"audio"]
        audio_buffer = object()
        _is_running = True

        def __init__(self):
            self.stop_calls = 0

        def stop(self):
            self.stop_calls += 1

    runnable = _Runnable()
    cached = []
    stopped = []
    capture = SimpleNamespace(
        is_recording=True,
        audio_capture_runnable=runnable,
        start_time=0.0,
        last_recording_duration=0.0,
        _cache_audio_data=lambda: cached.append(True),
        recording_stopped=SimpleNamespace(emit=lambda: stopped.append(True)),
    )

    assert QtAudioCapture.stop_recording(capture) is True

    assert runnable.stop_calls == 1
    assert capture.audio_capture_runnable is None
    assert cached == [True]
    assert stopped == []


def test_warm_worker_shutdown_does_not_emit_another_session_stop():
    stopped = []
    capture = SimpleNamespace(
        is_recording=False,
        recording_stopped=SimpleNamespace(emit=lambda: stopped.append(True)),
    )

    QtAudioCapture._on_recording_stopped(capture)

    assert capture.is_recording is False
    assert stopped == []


def test_one_shot_prewarm_is_reused_without_enabling_keep_warm():
    class _Runnable:
        def __init__(self):
            self.begin_calls = 0

        def can_reuse(self):
            return True

        def begin_capture(self):
            self.begin_calls += 1
            return True

    runnable = _Runnable()
    capture = SimpleNamespace(
        is_recording=False,
        audio_capture_runnable=runnable,
        _cached_audio_data=b"old",
        start_time=0.0,
    )

    assert QtAudioCapture.start_recording(capture) is True

    assert runnable.begin_calls == 1
    assert capture.is_recording is True
    assert capture._cached_audio_data == b""


def test_release_one_shot_prewarm_closes_idle_stream():
    released = []
    capture = SimpleNamespace(
        is_recording=False,
        shutdown_warm_microphone=lambda: released.append(True),
    )

    QtAudioCapture.release_prewarmed_microphone(capture)

    assert released == [True]


def test_persistent_microphone_surface_is_absent():
    assert not hasattr(QtAudioCapture, "set_keep_microphone_warm")
    source = Path("voice_control/microphone/qt_audio_capture.py").read_text(
        encoding="utf-8"
    )
    assert "keep_microphone_warm" not in source
