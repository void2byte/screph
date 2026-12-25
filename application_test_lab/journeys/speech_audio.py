"""PCM capture port for real speech qualification; no supplied transcript."""

import threading
import time
import wave

import numpy as np

PHRASE = "Синий круг находится над красным квадратом."
SAPI_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voiceProbe = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voiceProbe.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet, [System.Speech.Synthesis.VoiceAge]::NotSet, 0, [System.Globalization.CultureInfo]::GetCultureInfo('ru-RU'))
  if ($voiceProbe.Voice.Culture.Name -ne 'ru-RU') { throw 'Russian TTS voice is unavailable' }
  $voiceProbe.SetOutputToWaveFile($env:SCREPH_SYNTHETIC_VOICE_PATH)
  $voiceProbe.Speak($env:SCREPH_SYNTHETIC_VOICE_TEXT)
} finally { $voiceProbe.Dispose() }
"""


class PCMCaptureFactory:
    def __init__(self, path):
        self.path = path
        self.finished = threading.Event()
        self.capture = None

    def create(self, *, session_id, audio_format, device_id):
        with wave.open(str(self.path)) as source:
            if source.getnchannels() != 1 or source.getsampwidth() != 2:
                raise ValueError("Synthetic speech must be mono 16-bit PCM")
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
            rate = source.getframerate()
        if rate != audio_format.sample_rate_hz:
            positions = np.arange(round(len(samples)*audio_format.sample_rate_hz/rate))*rate/audio_format.sample_rate_hz
            samples = np.interp(positions, np.arange(len(samples)), samples).astype("<i2")
        size = audio_format.bytes_per_second
        self.capture = PCMCapture(b"\0"*(size//2)+samples.tobytes()+b"\0"*(size*2), size, self.finished)
        return self.capture

    def close(self):
        if self.capture is not None:
            self.capture.close()

    def get_waveform_buffer(self, session_id):
        return None


class PCMCapture:
    def __init__(self, data, rate, finished):
        self.data, self.rate, self.finished = data, rate, finished
        self.stop_event = threading.Event()
        self.worker = None

    def start(self, on_audio, on_error):
        def play():
            try:
                start = time.monotonic()
                for offset in range(0, len(self.data), self.rate//25):
                    if self.stop_event.wait(max(0, start+offset/self.rate-time.monotonic())):
                        return
                    on_audio(self.data[offset:offset+self.rate//25])
            except Exception as error:
                on_error(error)
            finally:
                self.finished.set()
        self.worker = threading.Thread(target=play, name="live-test-pcm", daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_event.set()
        if self.worker is not None and self.worker is not threading.current_thread():
            self.worker.join(timeout=2)
            if self.worker.is_alive():
                raise RuntimeError("PCM capture did not stop")

    close = cancel = stop


def word_error_rate(expected, actual):
    import re
    left = re.findall(r"\w+", expected.casefold().replace("ё", "е"))
    right = re.findall(r"\w+", actual.casefold().replace("ё", "е"))
    row = list(range(len(right)+1))
    for i, token in enumerate(left, 1):
        new = [i]
        for j, other in enumerate(right, 1):
            new.append(min(new[-1]+1, row[j]+1, row[j-1]+(token != other)))
        row = new
    return row[-1]/max(1, len(left))
