"""Qt playback clock adapter. The animation never owns or advances the audio."""
from __future__ import annotations

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QObject, QUrl, Slot
from PySide6.QtMultimedia import QMediaPlayer

from .analysis import MouthPose, SpeechTrack
from .decode import SpeechDecoder


class LipSyncController(QObject):
    """Prepare local audio, then sample poses against an existing QMediaPlayer.

    Preparation may precede player.setSource()/play(). Pausing, seeking,
    playback speed, source changes, end-of-media and errors follow the player.
    offset_ms is optional output-device calibration; positive anticipates audio.
    Compressed audio is decoded asynchronously by Qt without delaying playback.
    No independent timer, audio output or synthetic fallback is created.
    """

    def __init__(self, player: QMediaPlayer, parent=None, *, offset_ms: float = 0):
        super().__init__(parent)
        self.player = player
        self.offset_ms = float(offset_ms)
        self.error = ""
        self._tracks: dict[Path, SpeechTrack] = {}
        self._pending = {}
        self._closed = False
        self._track = None
        self._position_ms = 0
        self._anchored_at = monotonic()
        self._rate = player.playbackRate()
        self._connections = [
            (player.sourceChanged, self._source_changed),
            (player.positionChanged, self._position_changed),
            (player.playbackStateChanged, self._anchor),
            (player.playbackRateChanged, self._rate_changed),
            (player.mediaStatusChanged, self._anchor),
            (player.errorOccurred, self._failed),
            (player.destroyed, self._destroyed),
        ]
        for signal, slot in self._connections:
            signal.connect(slot)
        self._source_changed()

    def prepare(self, path: str | Path) -> SpeechTrack | None:
        resolved = Path(path).resolve(strict=True)
        if self._closed:
            return None
        if resolved in self._tracks:
            return self._tracks[resolved]
        if resolved in self._pending:
            return None
        with resolved.open("rb") as source:
            pcm = source.read(4) == b"RIFF"
        if pcm:
            track = SpeechTrack.from_wav(resolved)
            self._prepared(resolved, track)
            return track
        decoder = SpeechDecoder(resolved, self)
        self._pending[resolved] = decoder
        decoder.ready.connect(lambda track: self._prepared(resolved, track))
        decoder.failed.connect(lambda message: self._decode_failed(resolved, message))
        self._source_changed()
        decoder.start()
        return None

    def _prepared(self, path, track):
        decoder = self._pending.pop(path, None)
        if decoder is not None:
            decoder.deleteLater()
        if self._closed:
            return
        self._tracks[path] = track
        self._source_changed()

    def _decode_failed(self, path, message):
        decoder = self._pending.pop(path, None)
        if decoder is not None and decoder._finished:
            decoder.deleteLater()
        if (not self._closed and self.player is not None
                and Path(self.player.source().toLocalFile()).resolve() == path):
            self.error = message
            self._track = None

    @Slot(QUrl)
    def _source_changed(self, url=None):
        self.error = ""
        self._track = None
        if self.player is None:
            return
        # Source/position signals may run inside a native transport change.
        # Consume their values instead of re-entering the backend clock getter.
        direct_refresh = url is None
        url = self.player.source() if direct_refresh else url
        if not url.isEmpty():
            path = Path(url.toLocalFile()).resolve() if url.isLocalFile() else None
            self._track = self._tracks.get(path)
            if self._track is None and path not in self._pending:
                self.error = "Prepare a local audio file before starting lip sync"
        self._position_ms = self.player.position() if direct_refresh else 0
        self._anchored_at = monotonic()

    @Slot(int)
    def _position_changed(self, position):
        self._position_ms = position
        self._anchored_at = monotonic()

    @Slot(float)
    def _rate_changed(self, rate):
        self._rate = rate
        self._anchor()

    @Slot()
    def _anchor(self, *_):
        if self.player is not None:
            self._anchored_at = monotonic()

    @Slot(QMediaPlayer.Error, str)
    def _failed(self, _code, message):
        self.error = message or "Audio playback failed"
        self._track = None

    @Slot()
    def _destroyed(self, *_):
        self.player = None
        self._track = None
        self._connections.clear()
        self.close()

    def sample(self) -> MouthPose:
        player = self.player
        if (player is None or self._track is None or self.error
                or player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
                or player.mediaStatus() in {
                    QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia,
                    QMediaPlayer.MediaStatus.StalledMedia, QMediaPlayer.MediaStatus.InvalidMedia,
                    QMediaPlayer.MediaStatus.EndOfMedia,
                }):
            return MouthPose()
        # Qt's position signals are coarser than animation frames. Interpolate
        # briefly, then stop extrapolating if the backend stops reporting progress.
        advance_ms = min(120, max(0, (monotonic() - self._anchored_at) * 1000))
        position_ms = self._position_ms + advance_ms * self._rate
        return self._track.at((position_ms + self.offset_ms) / 1000)

    def close(self):
        self._closed = True
        for decoder in self._pending.values():
            decoder.close()
        self._pending.clear()
        self._tracks.clear()
        if self.player is not None:
            for signal, slot in self._connections:
                signal.disconnect(slot)
        self._connections.clear()
        self.player = None
        self._track = None
