"""Opt-in real provider qualification using local synthetic speech, never a mic.

SCREPH_VOICE_LIVE_TESTS=chatgpt,openai,vosk,yandex,google enables named providers.
Missing dependencies/credentials/assets are skips; recognition errors are failures.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import wave

import pytest

# Match Screph's pre-QApplication WebEngine bootstrap. Importing the native
# module after QApplication creation can deadlock on Windows.
if 'chatgpt' in os.environ.get('SCREPH_VOICE_LIVE_TESTS', '').split(','):
    from voice_control.screph_integration.chatgpt_voice import preload_chatgpt_voice_transport
    preload_chatgpt_voice_transport()


PHRASE = 'Синий круг находится над красным квадратом.'
CASES = [('chatgpt', 'streaming'), *[(provider, mode) for provider in ('vosk', 'openai', 'yandex', 'google') for mode in ('batch', 'streaming')]]


class MemoryVoiceSettings:
    def __init__(self, data):
        self.data = copy.deepcopy(data)

    def get_setting(self, key, default=None, expected_type=None):
        from settings_core.stores import get_nested
        return copy.deepcopy(get_nested(self.data, key, default))

    def get_all_settings(self):
        return copy.deepcopy(self.data)

    def set_setting(self, key, value):
        from settings_core.stores import set_nested
        set_nested(self.data, key, copy.deepcopy(value))
        return True

    def update_settings(self, values):
        def merge(target, source):
            for key, value in source.items():
                if isinstance(value, dict):
                    merge(target.setdefault(key, {}), value)
                else:
                    target[key] = copy.deepcopy(value)
        merge(self.data, values)
        return True

    def save_settings(self, data=None, **kwargs):
        if data is not None:
            self.data = copy.deepcopy(data)
        return True


def synthesize_phrase(path: Path):
    """Use a Windows-installed Russian TTS voice; no cloud or downloaded audio."""
    if sys.platform != 'win32':
        pytest.skip('Synthetic qualification fixture requires Windows SAPI Russian TTS')
    script = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voiceProbe = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voiceProbe.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet, [System.Speech.Synthesis.VoiceAge]::NotSet, 0, [System.Globalization.CultureInfo]::GetCultureInfo('ru-RU'))
  if ($voiceProbe.Voice.Culture.Name -ne 'ru-RU') { throw 'Russian TTS voice is unavailable' }
  $voiceProbe.SetOutputToWaveFile($env:SCREPH_SYNTHETIC_VOICE_PATH)
  $voiceProbe.Speak($env:SCREPH_SYNTHETIC_VOICE_TEXT)
} finally { $voiceProbe.Dispose() }
'''
    env = dict(os.environ, SCREPH_SYNTHETIC_VOICE_PATH=str(path), SCREPH_SYNTHETIC_VOICE_TEXT=PHRASE)
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], env=env,
                            capture_output=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        pytest.skip('Windows Russian SAPI synthesis is unavailable')
    with wave.open(str(path)) as audio:
        assert audio.getnchannels() == 1 and audio.getsampwidth() == 2
        assert audio.getnframes() / audio.getframerate() > 1


class SyntheticCaptureFactory:
    def __init__(self, wav_path):
        self.wav_path = wav_path
        self.finished = threading.Event()
        self.capture = None

    def create(self, *, session_id, audio_format, device_id):
        import numpy as np
        with wave.open(str(self.wav_path)) as source:
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype='<i2')
            rate = source.getframerate()
        if rate != audio_format.sample_rate_hz:
            positions = np.arange(round(len(samples) * audio_format.sample_rate_hz / rate)) * rate / audio_format.sample_rate_hz
            samples = np.interp(positions, np.arange(len(samples)), samples).astype('<i2')
        # Real-time pacing plus silence preserves provider endpointing/VAD.
        payload = b'\x00' * (audio_format.bytes_per_second // 2) + samples.tobytes() + b'\x00' * (audio_format.bytes_per_second * 2)
        self.capture = SyntheticCapture(payload, audio_format.bytes_per_second, self.finished)
        return self.capture

    def close(self):
        if self.capture:
            self.capture.close()


class SyntheticCapture:
    def __init__(self, payload, bytes_per_second, finished):
        self.payload, self.rate, self.finished = payload, bytes_per_second, finished
        self.stop_event = threading.Event()
        self.worker = None

    def start(self, on_audio, on_error):
        def play():
            try:
                size = self.rate // 25
                start = time.monotonic()
                for offset in range(0, len(self.payload), size):
                    if self.stop_event.wait(max(0, start + offset / self.rate - time.monotonic())):
                        return
                    on_audio(self.payload[offset:offset + size])
            except Exception as error:
                on_error(error)
            finally:
                self.finished.set()
        self.worker = threading.Thread(target=play, name='synthetic-voice', daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_event.set()
        if self.worker and self.worker is not threading.current_thread():
            self.worker.join(timeout=2)

    cancel = stop
    close = stop

    def pause(self):
        return False

    def resume(self):
        return False


def word_error_rate(expected, actual):
    left = re.findall(r'\w+', expected.casefold().replace('ё', 'е'))
    right = re.findall(r'\w+', actual.casefold().replace('ё', 'е'))
    row = list(range(len(right) + 1))
    for index, token in enumerate(left, 1):
        new = [index]
        for column, other in enumerate(right, 1):
            new.append(min(new[-1] + 1, row[column] + 1, row[column - 1] + (token != other)))
        row = new
    return row[-1] / max(1, len(left))


@pytest.mark.parametrize('provider,mode', CASES)
def test_real_provider_recognizes_synthetic_phrase(provider, mode, qtbot, tmp_path):
    enabled = set(os.environ.get('SCREPH_VOICE_LIVE_TESTS', '').split(','))
    if provider not in enabled:
        pytest.skip('Real voice provider test is opt-in: SCREPH_VOICE_LIVE_TESTS')
    from settings_modules.settings_manager import SettingsManager
    from voice_control.screph_integration.session_runtime import ScrephVoiceSessionRuntime
    from voice_control.session import SessionTerminal, VoiceTerminalStatus

    data = SettingsManager().get_all_settings()
    backend = MemoryVoiceSettings(data)
    backend.set_setting('voice_recognition.recognizer_type', provider)
    backend.set_setting(f'voice_recognition.{provider}.mode', 'sdk' if mode == 'batch' and provider in {'google', 'yandex'} else mode)
    if provider in {'google', 'openai'}:
        backend.set_setting(f'voice_recognition.{provider}.language', 'ru-RU' if provider == 'google' else 'ru')
    elif provider == 'yandex':
        backend.set_setting('voice_recognition.yandex.language_code', 'ru-RU')
    capture = SyntheticCaptureFactory(tmp_path / 'synthetic.wav')
    runtime = ScrephVoiceSessionRuntime(backend, capture_factory=capture)
    handle = None
    subscription = None
    try:
        available = runtime.get_quick_selection_availability()
        key = 'sdk' if mode == 'batch' and provider in {'google', 'yandex'} else mode
        if not available[key]['available']:
            pytest.skip(str(available[key].get('reason') or 'Provider prerequisites are missing'))
        synthesize_phrase(capture.wav_path)
        handle = runtime.start_session(consumer_request_id=f'synthetic:{provider}:{mode}')
        terminals = []
        subscription = handle.subscribe(lambda event: terminals.append(event) if isinstance(event, SessionTerminal) else None)
        qtbot.waitUntil(lambda: capture.finished.is_set() or handle.terminal is not None, timeout=60000)
        if handle.terminal is None:
            handle.finish_input()
        qtbot.waitUntil(lambda: handle.terminal is not None, timeout=60000)
        terminal = handle.terminal
        assert terminal.status is VoiceTerminalStatus.COMPLETED, str(terminal.failure)
        error = word_error_rate(PHRASE, terminal.final_text)
        evidence = {'provider': provider, 'mode': mode, 'source': 'Windows SAPI ru-RU',
                    'expected': PHRASE, 'actual': terminal.final_text, 'word_error_rate': error,
                    'microphone': False, 'status': terminal.status.value}
        (tmp_path / 'recognition.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        assert error <= .34, evidence
        assert len(terminals) == 1
    finally:
        if handle is not None and handle.terminal is None:
            handle.cancel()
            qtbot.waitUntil(lambda: handle.terminal is not None, timeout=12000)
        if subscription is not None:
            subscription.cancel()
        runtime.close()
