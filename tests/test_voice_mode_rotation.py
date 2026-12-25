from __future__ import annotations

from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from voice_control.session import (
    AudioFormat,
    AudioLevel,
    SessionReady,
    SessionStateChanged,
    SessionTerminal,
    VoiceEventMetadata,
    VoiceSessionMode,
    VoiceSessionState,
    VoiceTerminalStatus,
)
from voice_control.session.adapters.openai import OpenAIProviderFactory
from voice_control.voice_annotation_view import VoiceAnnotationView
from voice_control.voice_annotation_widget import VoiceAnnotationWidget


_APP = QApplication.instance() or QApplication([])


def _deep_merge(target: dict, source: dict) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


class _Settings:
    def __init__(self) -> None:
        self.values = {
            "voice_recognition": {
                "recognizer_type": "openai",
                "openai": {
                    "mode": "streaming",
                    "max_duration": 300,
                },
            },
            "voice_annotation": {},
            "ui_behavior": {},
        }

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        current = self.values
        for part in key.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    def set_setting(self, key, value) -> bool:
        current = self.values
        parts = key.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value
        return True

    def update_settings(self, payload) -> bool:
        _deep_merge(self.values, dict(payload))
        return True


class _Handle:
    def __init__(
        self,
        *,
        session_id: str,
        consumer_request_id: str,
        mode: VoiceSessionMode,
        final_text: str,
    ) -> None:
        self.session_id = session_id
        self.request = SimpleNamespace(
            consumer_request_id=consumer_request_id,
        )
        self.mode = mode
        self.final_text = final_text
        self.state = VoiceSessionState.LISTENING
        self.finish_calls = 0
        self.pause_calls = 0
        self.resume_calls = 0
        self.is_paused = False
        self._callback = None

    def subscribe(self, callback, *, replay=True):
        del replay
        self._callback = callback
        return SimpleNamespace(
            cancel=lambda: setattr(self, "_callback", None)
        )

    def finish_input(self):
        if self.state.is_terminal:
            return False
        self.finish_calls += 1
        self.state = VoiceSessionState.COMPLETED
        callback = self._callback
        if callback is not None:
            callback(
                SessionTerminal(
                    metadata=VoiceEventMetadata(
                        session_id=self.session_id,
                        consumer_request_id=(
                            self.request.consumer_request_id
                        ),
                        sequence=1,
                        occurred_at=1.0,
                        provider_id="openai",
                        mode=self.mode,
                    ),
                    status=VoiceTerminalStatus.COMPLETED,
                    final_text=self.final_text,
                )
            )
        return True

    def pause_input(self):
        if self.state.is_terminal:
            return False
        self.pause_calls += 1
        self.is_paused = True
        return True

    def resume_input(self):
        if self.state.is_terminal:
            return False
        self.resume_calls += 1
        self.is_paused = False
        return True

    def cancel(self):
        return self.finish_input()


class _Runtime:
    owns_terminal_result = True
    capability_descriptors = (
        OpenAIProviderFactory().capability_descriptors
    )

    def __init__(self, settings: _Settings) -> None:
        self.settings_adapter = settings
        self.settings = settings
        self.handles = []
        self.waveform_buffers = {}
        self.results = iter(
            ("первая часть", "вторая часть", "третья часть")
        )

    def get_quick_selection_availability(self):
        return {
            "batch": {"available": True},
            "streaming": {"available": True},
        }

    def get_waveform_buffer(self, session_id):
        return self.waveform_buffers.get(session_id)

    def start_session(self, *, consumer_request_id):
        mode_setting = self.settings.get_setting(
            "voice_recognition.openai.mode"
        )
        mode = (
            VoiceSessionMode.LIVE
            if mode_setting == "streaming"
            else VoiceSessionMode.BATCH
        )
        handle = _Handle(
            session_id=f"session-{len(self.handles) + 1}",
            consumer_request_id=consumer_request_id,
            mode=mode,
            final_text=next(self.results),
        )
        self.handles.append(handle)
        return handle


class _PcmTail:
    sample_width = 2
    channels = 1

    def __init__(self, samples) -> None:
        self.payload = b"".join(
            int(sample).to_bytes(2, byteorder="little", signed=True)
            for sample in samples
        )

    def get_tail_bytes(self, max_bytes):
        return self.payload[-int(max_bytes) :]


def test_active_quick_mode_switch_rotates_session_and_appends_text():
    settings = _Settings()
    runtime = _Runtime(settings)
    widget = VoiceAnnotationWidget(
        settings_manager=settings,
        session_runtime=runtime,
    )
    started = []
    terminals = []
    widget.voice_session_started.connect(started.append)
    widget.voice_session_terminal.connect(terminals.append)

    first = widget.start_voice_session(
        consumer_request_id="logical-dictation"
    )
    assert first.mode is VoiceSessionMode.LIVE

    widget._on_quick_mode_changed("batch")
    QTest.qWait(30)

    assert first.finish_calls == 1
    assert len(runtime.handles) == 2
    second = runtime.handles[1]
    assert second.mode is VoiceSessionMode.BATCH
    assert second.request.consumer_request_id == "logical-dictation"
    assert widget.get_annotation_text() == "первая часть"
    assert terminals == []
    assert started == runtime.handles

    widget._on_quick_mode_changed("streaming")
    QTest.qWait(30)

    assert second.finish_calls == 1
    assert len(runtime.handles) == 3
    third = runtime.handles[2]
    assert third.mode is VoiceSessionMode.LIVE
    assert third.request.consumer_request_id == "logical-dictation"
    assert widget.get_annotation_text() == (
        "первая часть вторая часть"
    )
    assert terminals == []
    assert started == runtime.handles

    third.finish_input()
    QTest.qWait(30)

    assert widget.get_annotation_text() == (
        "первая часть вторая часть третья часть"
    )
    assert len(terminals) == 1
    assert terminals[0].metadata.session_id == third.session_id
    assert terminals[0].final_text == (
        "первая часть вторая часть третья часть"
    )

    widget.deleteLater()
    _APP.processEvents()


def test_pause_button_pauses_and_resumes_the_active_session():
    settings = _Settings()
    runtime = _Runtime(settings)
    widget = VoiceAnnotationWidget(
        settings_manager=settings,
        session_runtime=runtime,
    )
    handle = widget.start_voice_session(consumer_request_id="pause-test")
    assert handle._callback is not None
    handle._callback(
        SessionStateChanged(
            metadata=VoiceEventMetadata(
                session_id=handle.session_id,
                consumer_request_id="pause-test",
                sequence=0,
                occurred_at=1.0,
                provider_id="openai",
                mode=VoiceSessionMode.LIVE,
            ),
            state=VoiceSessionState.LISTENING,
        )
    )
    QTest.qWait(20)

    pause_button = widget.view.pause_button
    assert pause_button.size().width() == widget.view.record_button.size().width()
    assert pause_button.size().height() == widget.view.record_button.size().height()
    assert pause_button.isEnabled() is True
    assert widget.recording_timer.isActive() is True

    QTest.mouseClick(pause_button, Qt.MouseButton.LeftButton)
    assert handle.pause_calls == 1
    assert handle.is_paused is True
    assert pause_button.isChecked() is True
    assert widget.recording_timer.isActive() is False

    QTest.mouseClick(pause_button, Qt.MouseButton.LeftButton)
    assert handle.resume_calls == 1
    assert handle.is_paused is False
    assert pause_button.isChecked() is False
    assert widget.recording_timer.isActive() is True

    handle.finish_input()
    widget.deleteLater()
    _APP.processEvents()


def test_actual_microphone_samples_drive_restored_waveform():
    view = VoiceAnnotationView()

    view.set_audio_waveform((-0.125, 0.0, 0.125))
    view.audio_vis._update()
    _x, samples = view.audio_vis.wave_curve.getData()

    assert samples is not None
    assert tuple(float(value) for value in samples) == pytest.approx(
        (-0.5, 0.0, 0.5)
    )

    view.deleteLater()
    _APP.processEvents()


def test_portable_audio_level_reaches_annotation_waveform():
    settings = _Settings()
    runtime = _Runtime(settings)
    widget = VoiceAnnotationWidget(
        settings_manager=settings,
        session_runtime=runtime,
    )
    handle = widget.start_voice_session(
        consumer_request_id="waveform-test"
    )

    handle._callback(
        AudioLevel(
            metadata=VoiceEventMetadata(
                session_id=handle.session_id,
                consumer_request_id="waveform-test",
                sequence=0,
                occurred_at=1.0,
                provider_id="openai",
                mode=VoiceSessionMode.LIVE,
            ),
            rms=0.08,
            peak=0.125,
            waveform=(-0.125, 0.0, 0.125),
        )
    )
    QTest.qWait(30)
    widget.view.audio_vis._update()
    _x, samples = widget.view.audio_vis.wave_curve.getData()

    assert tuple(float(value) for value in samples) == pytest.approx(
        (-0.5, 0.0, 0.5)
    )

    handle.finish_input()
    widget.deleteLater()
    _APP.processEvents()


def test_session_ready_restores_historical_pcm_tail_waveform():
    settings = _Settings()
    runtime = _Runtime(settings)
    widget = VoiceAnnotationWidget(
        settings_manager=settings,
        session_runtime=runtime,
    )
    handle = widget.start_voice_session(
        consumer_request_id="pcm-waveform-test"
    )
    pcm_tail = _PcmTail((-4096, 0, 4096))
    runtime.waveform_buffers[handle.session_id] = pcm_tail

    handle._callback(
        SessionReady(
            metadata=VoiceEventMetadata(
                session_id=handle.session_id,
                consumer_request_id="pcm-waveform-test",
                sequence=0,
                occurred_at=1.0,
                provider_id="openai",
                mode=VoiceSessionMode.LIVE,
            ),
            audio_format=AudioFormat(),
        )
    )
    handle._callback(
        AudioLevel(
            metadata=VoiceEventMetadata(
                session_id=handle.session_id,
                consumer_request_id="pcm-waveform-test",
                sequence=1,
                occurred_at=1.1,
                provider_id="openai",
                mode=VoiceSessionMode.LIVE,
            ),
            rms=0.1,
            peak=0.2,
            waveform=(0.1, 0.1, 0.1),
        )
    )
    QTest.qWait(30)
    widget.view.audio_vis._update()
    _x, samples = widget.view.audio_vis.wave_curve.getData()

    assert widget.view.audio_vis._ring_buffer is pcm_tail
    assert tuple(float(value) for value in samples) == pytest.approx(
        (-0.5, 0.0, 0.5)
    )

    handle.finish_input()
    QTest.qWait(30)
    assert widget.view.audio_vis._ring_buffer is None
    widget.deleteLater()
    _APP.processEvents()
