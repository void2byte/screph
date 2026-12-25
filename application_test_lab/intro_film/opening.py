"""Validated local opening film in an owned native Qt playback window."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QUrl, Signal, Qt
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QVBoxLayout

from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter
from application_test_lab.execution import ScenarioExecution

SCENARIO_ID = "experimental.intro-film-opening"
MANIFEST_FORMAT = "screph.intro-film.opening.v1"


def definition():
    return ScenarioDefinition(
        SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: история проекта"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "История разработки проекта с голосовым сопровождением."),
        90, default_selected=False,
        parameters=(ScenarioParameter("media_manifest", QCoreApplication.translate("ApplicationTestLabCatalog", "Manifest вступительного видео"),
                                      "text", "", maximum=4096),),
    )


def create(context, parameters, parent=None):
    return OpeningExecution(context, parameters=parameters, parent=parent)


def _unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate manifest field")
        result[key] = value
    return result


def validate_manifest(filename):
    """Resolve and hash a bounded local asset before handing it to Qt."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Opening film media_manifest is required")
    manifest = Path(filename).expanduser().resolve(strict=True)
    if not manifest.is_file() or manifest.stat().st_size > 65536:
        raise ValueError("Opening manifest must be a local file of at most 64 KiB")
    with manifest.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Opening manifest exceeds 64 KiB")
    document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(document, dict) or document.get("format") != MANIFEST_FORMAT:
        raise ValueError("Unsupported opening film manifest")
    video, narration = document.get("video"), document.get("narration")
    if not isinstance(video, dict) or not isinstance(narration, dict):
        raise ValueError("Opening manifest requires video and narration")
    is_draft = (narration.get("backend") == "vosk-tts"
                and type(narration.get("voice")) is int and narration["voice"] == 4)
    is_final = narration.get("backend") == "google-vids" and narration.get("voice") == "Knox"
    is_chinese = (document.get("locale") == "zh-CN" and narration.get("backend") == "chatgpt-read-aloud"
                  and narration.get("voice") == "vale")
    if not (is_draft or is_final or is_chinese):
        raise ValueError("Opening narration must use Google Vids Knox or draft Vosk voice 4")
    duration = video.get("duration_seconds")
    if type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= 600:
        raise ValueError("Opening duration must be between 0 and 600 seconds")
    digest = video.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Opening video requires a lowercase SHA-256")
    file = video.get("file")
    if not isinstance(file, str) or not file or len(file) > 4096 or "://" in file:
        raise ValueError("Opening video must be a local path")
    path = Path(file)
    path = (path if path.is_absolute() else manifest.parent / path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != ".mp4" or not 0 < path.stat().st_size <= 1024 ** 3:
        raise ValueError("Opening video must be a nonempty local MP4 of at most 1 GiB")
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    if hasher.hexdigest() != digest:
        raise ValueError("Opening video SHA-256 mismatch")
    return {"manifest": str(manifest), "path": str(path), "sha256": digest,
            "duration_seconds": float(duration), "narration": dict(narration)}


class OpeningDialog(QDialog):
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("introFilmOpeningWindow")
        self._finishing = False
        layout = QVBoxLayout(self)
        self.video = QVideoWidget(self)
        self.video.setObjectName("introFilmOpeningVideo")
        layout.addWidget(self.video, 1)
        controls = QHBoxLayout()
        controls.addStretch()
        self.pause_button = QPushButton(self)
        self.pause_button.setObjectName("introFilmOpeningPause")
        self.stop_button = QPushButton(self)
        self.stop_button.setObjectName("introFilmOpeningStop")
        controls.addWidget(self.pause_button)
        controls.addWidget(self.stop_button)
        layout.addLayout(controls)
        self.paused = False
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Screph — история проекта"))
        self.pause_button.setText(self.tr("Продолжить") if self.paused else self.tr("Пауза"))
        self.stop_button.setText(self.tr("Остановить"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def reject(self):
        if not self._finishing:
            self.cancelled.emit()
        else:
            super().reject()

    def closeEvent(self, event):
        if not self._finishing:
            event.ignore()
            self.cancelled.emit()
            if self._finishing:
                event.accept()
        else:
            super().closeEvent(event)


class OpeningExecution(ScenarioExecution):
    def __init__(self, context=None, *, parameters=None, media_manifest=None,
                 output_directory=None, hold_last_frame=False, parent=None):
        super().__init__(parent)
        self.context = context
        self.parameters = dict(parameters or {})
        if media_manifest is not None:
            self.parameters["media_manifest"] = str(media_manifest)
        self.output_directory = (Path(output_directory) if output_directory is not None else
                                 Path(context.workspace_root) / "intro-film-opening" if context is not None else None)
        self._window_parent = parent
        self.hold_last_frame = hold_last_frame
        self.dialog = None
        self.player = None
        self.audio = None
        self._terminal = False
        self._started = False
        self._review_paused = False
        self._user_paused = False
        self._evidence = {"played": False, "nonempty_frames": 0,
                          "first_frame_position_ms": None, "maximum_position_ms": 0,
                          "audio_stream_observed": False}
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(lambda: self._fail(self.tr("Время воспроизведения истекло")))

    def start(self):
        if self._started or self._terminal:
            return
        self._started = True
        try:
            self._evidence.update(validate_manifest(self.parameters.get("media_manifest", "")))
            owner = (getattr(self.context.application, "main_window", None)
                     if self.context is not None else self._window_parent)
            self.dialog = OpeningDialog(owner)
            self.dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self.dialog.cancelled.connect(self.cancel)
            self.dialog.stop_button.clicked.connect(self.cancel)
            self.dialog.pause_button.clicked.connect(self._toggle_pause)
            self.audio = QAudioOutput(self)
            self.player = QMediaPlayer(self)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.dialog.video)
            self.player.playbackStateChanged.connect(self._playback_state)
            self.player.positionChanged.connect(self._position)
            self.player.mediaStatusChanged.connect(self._media_status)
            self.player.errorOccurred.connect(self._media_error)
            self.player.hasAudioChanged.connect(self._audio_changed)
            self.dialog.video.videoSink().videoFrameChanged.connect(self._frame)
            self.dialog.showMaximized()
            self.player.setSource(QUrl.fromLocalFile(self._evidence["path"]))
            if self._terminal:
                return
            self._timeout.start(round((self._evidence["duration_seconds"] + 30) * 1000))
            self.player.play()
            if self._user_paused or self._review_paused:
                self._apply_pause()
        except Exception as error:
            self._fail(str(error))

    def _playback_state(self, state):
        if not self._terminal and state == QMediaPlayer.PlaybackState.PlayingState:
            self._evidence["played"] = True

    def _position(self, position):
        if not self._terminal:
            self._evidence["maximum_position_ms"] = max(position, self._evidence["maximum_position_ms"])

    def _audio_changed(self, available):
        if not self._terminal and available:
            self._evidence["audio_stream_observed"] = True

    def _frame(self, frame):
        if self._terminal or not frame.isValid():
            return
        image = frame.toImage()
        if image.isNull() or image.width() <= 0 or image.height() <= 0:
            return
        self._evidence["nonempty_frames"] += 1
        if self._evidence["first_frame_position_ms"] is None:
            self._evidence["first_frame_position_ms"] = self.player.position()
            self._evidence["first_frame_size"] = [image.width(), image.height()]
            if self.output_directory is not None:
                try:
                    self.output_directory.mkdir(parents=True, exist_ok=True)
                    path = self.output_directory / "first-frame.png"
                    if not image.save(str(path)):
                        raise OSError("Opening frame evidence could not be saved")
                    self._evidence["first_frame_file"] = str(path)
                except OSError as error:
                    self._fail(str(error))
                    return
            self.progress.emit(5, self.tr("История проекта"))

    def _media_error(self, error, message):
        if error != QMediaPlayer.Error.NoError:
            self._fail(message or self.tr("Ошибка воспроизведения видео"))

    def _media_status(self, status):
        if self._terminal:
            return
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fail(self.tr("Видеофайл не удалось открыть"))
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._audio_changed(self.player.hasAudio())
            self._position(self.player.position())
            self._evidence["end_of_media"] = True
            self._evidence["duration_ms"] = self.player.duration()
            if not (self._evidence["played"] and self._evidence["nonempty_frames"]
                    and self._evidence["maximum_position_ms"] > 0
                    and self._evidence["audio_stream_observed"]):
                self._fail(self.tr("Видео завершилось без подтверждённого изображения и звуковой дорожки"))
                return
            self._terminal = True
            evidence = dict(self._evidence)
            self._timeout.stop()
            if self.hold_last_frame:
                self.dialog.pause_button.setEnabled(False)
                self.dialog.setWindowTitle(self.tr("Screph — ждём готовности программы"))
            else:
                self._cleanup()
            self.completed.emit(evidence)

    def dismiss(self):
        """Release a held last frame after the managed application is ready."""
        self._cleanup()

    def _toggle_pause(self):
        if self._terminal:
            return
        self._user_paused = not self._user_paused
        self._apply_pause()

    def pause(self):
        self._user_paused = True
        self._apply_pause()

    def resume(self):
        self._user_paused = False
        self._apply_pause()

    def _apply_pause(self):
        if self.player is None or self._terminal:
            return
        paused = self._user_paused or self._review_paused
        if paused:
            self.player.pause()
        else:
            self.player.play()
        self.dialog.paused = paused
        self.dialog.pause_button.setEnabled(not self._review_paused)
        self.dialog.retranslate_ui()
        # Playback time, including the fail-safe, freezes during operator pauses.
        if paused and self._timeout.isActive():
            self._remaining_ms = self._timeout.remainingTime()
            self._timeout.stop()
        elif not paused and not self._timeout.isActive():
            self._timeout.start(getattr(self, "_remaining_ms", 30000))

    def suspend_for_model_review(self):
        self._review_paused = True
        self._apply_pause()

    def resume_from_model_review(self):
        self._review_paused = False
        self._apply_pause()

    def cancel(self):
        self._fail(self.tr("Сценарий отменён"), cancelled=True)

    def _fail(self, message, *, cancelled=False):
        if self._terminal:
            return
        self._terminal = True
        self._evidence["cancelled"] = cancelled
        self._cleanup()
        self.failed.emit(message, json.dumps(self._evidence, ensure_ascii=False))

    def _cleanup(self):
        self._timeout.stop()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            self.player.setVideoOutput(None)
            self.player.setAudioOutput(None)
        if self.dialog is not None:
            self.dialog._finishing = True
            self.dialog.hide()
            self.dialog.close()
        # Keep wrappers parented/alive until execution disposal; never delete a
        # video widget while native multimedia callbacks may still reference it.
