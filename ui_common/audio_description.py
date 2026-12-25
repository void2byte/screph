"""Signal-driven playback of a local narration file, owned by its GUI window."""
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer


class AudioDescription(QObject):
    started = Signal()
    finished = Signal()
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        if not self.player.isAvailable():
            raise RuntimeError(self.tr("Qt Multimedia playback backend is unavailable"))
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(self._error)
        self.busy = False
        self.error = ""
        self._started = False

    def play(self, path, *, trace=None):
        if self.busy:
            raise RuntimeError("The preceding description has not finished")
        path = Path(path).resolve(strict=True)
        self.error = ""
        self._started = False
        self.busy = True
        if trace:
            trace("set_source_enter")
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        if trace:
            trace("set_source_exit")
            trace("player_play_enter")
        self.player.play()
        if trace:
            trace("player_play_exit")

    def _state(self, state):
        if self.busy and not self._started and state == QMediaPlayer.PlaybackState.PlayingState:
            self._started = True
            self.started.emit()

    def _status(self, status):
        if self.busy and status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.busy = False
            self.finished.emit()

    def _error(self, _code, message):
        if self.busy:
            self.error = message or "Audio playback failed"
            self.busy = False
            self.failed.emit(self.error)
            self.finished.emit()

    def pause(self):
        if self.busy:
            self.player.pause()

    def resume(self):
        if self.busy:
            self.player.play()

    def stop(self):
        # Cancellation is deliberately not a successful completion signal.
        self.busy = False
        self.player.stop()
