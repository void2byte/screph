"""Asynchronous local Qt decoding; never opens an audio output or a network URL."""
import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal, Slot
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat

from .analysis import SpeechTrack


class SpeechDecoder(QObject):
    ready = Signal(object)
    failed = Signal(str)
    MAX_PCM_BYTES = 24 * 1024 * 1024

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self._closed = False
        self._finished = False
        self._chunks = []
        self._size = 0
        self._format = None
        self.decoder = QAudioDecoder(self)
        format = QAudioFormat()
        format.setSampleRate(24000)
        format.setChannelCount(1)
        format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.decoder.setAudioFormat(format)
        self.decoder.setSource(QUrl.fromLocalFile(str(path)))
        self.decoder.bufferReady.connect(self._read)
        self.decoder.finished.connect(self._finish)
        self.decoder.error.connect(self._error)

    def start(self):
        self.decoder.start()

    @Slot()
    def _read(self):
        try:
            buffer = self.decoder.read()
            if self._closed or not buffer.isValid():
                return
            format = buffer.format()
            if self._format is not None and format != self._format:
                raise ValueError("Narration changed PCM format while decoding")
            self._format = format
            chunk = bytes(buffer.data())
            self._size += len(chunk)
            if self._size > self.MAX_PCM_BYTES:
                raise ValueError("Narration exceeds the character's PCM memory limit")
            self._chunks.append(chunk)
        except Exception as error:
            self._fail(str(error))

    @Slot()
    def _finish(self):
        self._finished = True
        if self._closed:
            self.deleteLater()
            return
        try:
            format = self._format
            if format is None:
                raise ValueError("Narration decoder produced no PCM audio")
            kinds = QAudioFormat.SampleFormat
            dtype, offset, scale = {
                kinds.UInt8: (np.uint8, 128, 128),
                kinds.Int16: (np.int16, 0, 32768),
                kinds.Int32: (np.int32, 0, 2147483648),
                kinds.Float: (np.float32, 0, 1),
            }[format.sampleFormat()]
            samples = np.frombuffer(b"".join(self._chunks), dtype=dtype).astype(np.float64)
            samples = ((samples - offset) / scale).reshape(-1, format.channelCount())
            track = SpeechTrack.from_samples(samples, format.sampleRate())
        except Exception as error:
            self._fail(str(error))
            return
        self.close()
        self.ready.emit(track)

    @Slot(QAudioDecoder.Error)
    def _error(self, _code):
        self._finished = True
        if self._closed:
            self.deleteLater()
            return
        self._fail(self.decoder.errorString())

    def _fail(self, message):
        if not self._closed:
            self.close()
            self.failed.emit(message)

    def close(self):
        if not self._closed:
            self._closed = True
            self._chunks.clear()
            self._format = None
            if not self._finished:
                # Qt 6.6 can block stop() while its native source is opening.
                # Drain the finite local file asynchronously, with no output
                # or analysis, then release it from the finished/error slot.
                self.setParent(QCoreApplication.instance())
