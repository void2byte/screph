"""Opening film validation and terminal lifecycle without native codecs."""

import hashlib
import json

import pytest
from PySide6.QtCore import QObject, Signal, Qt, QSize
from PySide6.QtMultimedia import QMediaPlayer, QVideoFrame, QVideoFrameFormat

from application_test_lab.intro_film import opening


class Player(QObject):
    PlaybackState = QMediaPlayer.PlaybackState
    MediaStatus = QMediaPlayer.MediaStatus
    Error = QMediaPlayer.Error
    playbackStateChanged = Signal(object)
    positionChanged = Signal(int)
    mediaStatusChanged = Signal(object)
    errorOccurred = Signal(object, str)
    hasAudioChanged = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.stopped = False
        self.paused = False
        self.audio = False
        self.current_position = 0

    def setAudioOutput(self, output):
        self.audio_output = output

    def setVideoOutput(self, output):
        self.video_output = output

    def setSource(self, source):
        self.source = source

    def play(self):
        self.paused = False
        self.playbackStateChanged.emit(self.PlaybackState.PlayingState)

    def pause(self):
        self.paused = True

    def stop(self):
        self.stopped = True

    def position(self):
        return self.current_position

    def duration(self):
        return 1000

    def hasAudio(self):
        return self.audio


@pytest.fixture
def manifest(tmp_path):
    video = tmp_path / "opening.mp4"
    video.write_bytes(b"test asset bytes; media decoding is replaced by a bounded double")
    document = {"format": opening.MANIFEST_FORMAT,
                "video": {"file": video.name, "sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
                          "duration_seconds": 1},
                "narration": {"backend": "vosk-tts", "voice": 4}}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture
def playback(monkeypatch, manifest, qtbot, tmp_path):
    monkeypatch.setattr(opening, "QMediaPlayer", Player)
    execution = opening.OpeningExecution(media_manifest=manifest, output_directory=tmp_path / "evidence")
    completed, failed = [], []
    execution.completed.connect(completed.append)
    execution.failed.connect(lambda message, details: failed.append((message, json.loads(details))))
    execution.start()
    qtbot.addWidget(execution.dialog)
    yield execution, completed, failed
    execution.cancel()


def _decoded_frame(execution):
    frame = QVideoFrame(QVideoFrameFormat(QSize(32, 24), QVideoFrameFormat.PixelFormat.Format_BGRA8888))
    assert frame.map(QVideoFrame.MapMode.WriteOnly)
    frame.bits(0)[:] = bytes([255]) * frame.mappedBytes(0)
    frame.unmap()
    execution.dialog.video.videoSink().videoFrameChanged.emit(frame)


def test_manifest_rejects_altered_asset(manifest):
    (manifest.parent / "opening.mp4").write_bytes(b"altered")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        opening.validate_manifest(str(manifest))


def test_manifest_requires_expected_narration_and_bounded_json(manifest):
    document = json.loads(manifest.read_text())
    document["narration"]["voice"] = 3
    manifest.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="Vosk voice 4"):
        opening.validate_manifest(str(manifest))
    manifest.write_text(" " * 65537)
    with pytest.raises(ValueError, match="64 KiB"):
        opening.validate_manifest(str(manifest))


def test_manifest_accepts_google_knox_and_rejects_another_google_voice(manifest):
    document = json.loads(manifest.read_text())
    document["narration"] = {"backend": "google-vids", "voice": "Knox"}
    manifest.write_text(json.dumps(document))
    assert opening.validate_manifest(str(manifest))["narration"]["voice"] == "Knox"
    document["narration"]["voice"] = "Nyla"
    manifest.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="Google Vids Knox"):
        opening.validate_manifest(str(manifest))


def test_end_requires_decoded_frame_and_audio(playback):
    execution, completed, failed = playback
    execution.player.mediaStatusChanged.emit(Player.MediaStatus.EndOfMedia)
    assert not completed
    assert len(failed) == 1
    assert failed[0][1]["nonempty_frames"] == 0
    assert execution.player.stopped
    assert execution.player.source.isEmpty()
    assert not execution.dialog.isVisible()


def test_end_after_playback_emits_observed_evidence_once(playback):
    execution, completed, failed = playback
    execution.player.current_position = 900
    execution.player.positionChanged.emit(900)
    execution.player.audio = True
    execution.player.hasAudioChanged.emit(True)
    _decoded_frame(execution)
    execution.player.mediaStatusChanged.emit(Player.MediaStatus.EndOfMedia)
    execution.player.mediaStatusChanged.emit(Player.MediaStatus.EndOfMedia)
    execution.cancel()
    assert not failed
    assert len(completed) == 1
    evidence = completed[0]
    assert evidence["played"] and evidence["audio_stream_observed"]
    assert evidence["nonempty_frames"] == 1
    assert evidence["first_frame_size"] == [32, 24]
    assert evidence["maximum_position_ms"] == 900
    assert evidence["end_of_media"]
    assert execution.player.video_output is None
    assert execution.player.audio_output is None


@pytest.mark.parametrize("action", ["escape", "close", "stop"])
def test_user_cancel_releases_source_and_ignores_late_signals(playback, qtbot, action):
    execution, completed, failed = playback
    if action == "escape":
        qtbot.keyClick(execution.dialog, Qt.Key.Key_Escape)
    elif action == "close":
        execution.dialog.close()
    else:
        qtbot.mouseClick(execution.dialog.stop_button, Qt.MouseButton.LeftButton)
    execution.player.mediaStatusChanged.emit(Player.MediaStatus.EndOfMedia)
    execution.player.errorOccurred.emit(Player.Error.ResourceError, "late error")
    execution.cancel()
    assert not completed
    assert len(failed) == 1 and failed[0][1]["cancelled"] is True
    assert execution.player.stopped and execution.player.source.isEmpty()
    assert not execution.dialog.isVisible()


def test_media_error_is_terminal(playback):
    execution, completed, failed = playback
    execution.player.errorOccurred.emit(Player.Error.FormatError, "codec failure")
    execution.player.mediaStatusChanged.emit(Player.MediaStatus.EndOfMedia)
    assert not completed
    assert len(failed) == 1 and failed[0][0] == "codec failure"
    assert failed[0][1]["cancelled"] is False


def test_review_resume_preserves_user_pause(playback):
    execution, _, _ = playback
    execution.pause()
    execution.suspend_for_model_review()
    execution.resume_from_model_review()
    assert execution.player.paused
    assert not execution._timeout.isActive()
    execution.resume()
    assert not execution.player.paused
    assert execution._timeout.isActive()
