"""Real offscreen recorder pixels; no native compositor or FPS qualification."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRect, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QWidget

from application_test_lab.guided_tour.recording import rgba_bytes
from application_test_lab.guided_tour.window_capture import capture_window
from screph_character.demos.robot_scenario import RobotDemoExecution, RobotRecording
from screph_character.robot_actor import RobotActor
from screph_character.tests.test_lip_sync import voice_sample, write_wav


class ClockedPlayer(QObject):
    """Synthetic transport only; real LipSyncController samples an actual PCM WAV."""
    sourceChanged = Signal(QUrl)
    positionChanged = Signal(int)
    playbackStateChanged = Signal(object)
    playbackRateChanged = Signal(float)
    mediaStatusChanged = Signal(object)
    errorOccurred = Signal(object, str)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.url = QUrl.fromLocalFile(str(path))
        self.position_ms = 100

    def source(self):
        return self.url

    def position(self):
        return self.position_ms

    def playbackState(self):
        return QMediaPlayer.PlaybackState.PlayingState

    def playbackRate(self):
        return 1.

    def mediaStatus(self):
        return QMediaPlayer.MediaStatus.BufferedMedia

    def seek(self, position):
        self.position_ms = position
        self.positionChanged.emit(position)


class CaptureSurface(QWidget):
    def __init__(self):
        super().__init__()
        self.grabs = 0
        self.resize(720, 420)

    def grab(self, *args):
        self.grabs += 1
        return super().grab(*args)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#24333f"))
        painter.setPen(QPen(QColor("#435665"), 1))
        for x in range(0, self.width(), 24):
            painter.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 24):
            painter.drawLine(0, y, self.width(), y)
        painter.end()


def pixels(image):
    return np.frombuffer(rgba_bytes(image), dtype=np.uint8).reshape(image.height(), image.width(), 4)


def different_region(first, second, rectangle):
    region = np.any(first != second, axis=2)
    return int(region[rectangle.top():rectangle.bottom()+1, rectangle.left():rectangle.right()+1].sum())


def test_recorder_captures_fresh_tick_and_mouth_without_old_position_pixels(qtbot, qapp, tmp_path, monkeypatch):
    assert qapp.platformName() == "offscreen", "This check must not launch native windows"
    clock = SimpleNamespace(now=10., paused=False)
    clock.elapsed = lambda: clock.now
    monkeypatch.setattr("screph_character.robot_actor.monotonic", clock.elapsed)
    monkeypatch.setattr("screph_character.lip_sync.player.monotonic", clock.elapsed)
    host = CaptureSurface()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    assert host.devicePixelRatioF() == 1
    background = pixels(capture_window(host).image).copy()
    context = SimpleNamespace(workspace_root=tmp_path, application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    execution.output.mkdir()
    execution.clock = clock
    assert execution.logging_diagnostic is None
    actor = RobotActor(host)
    actor.timer.stop()
    actor.show()
    actor.place(QPointF(180, 270))
    wav = write_wav(tmp_path / "capture-mouth.wav", voice_sample())
    player = ClockedPlayer(wav, execution)
    actor.bind_audio(player, [wav])
    execution.actor = actor
    execution.demo_narration = SimpleNamespace(audio=SimpleNamespace(player=player), busy=True)
    recording = RobotRecording(execution, video=True, viewport=(720, 420), fps=24)
    recording.timer.stop()
    execution.recording = recording
    samples, references, images, grab_deltas = [], [], [], []
    old_region = actor.robot.sceneBoundingRect().adjusted(-8, -8, 8, 8).toAlignedRect()
    mouth_region = QRect(166, 248, 29, 14)

    def capture(label, *, first=False):
        before = host.grabs
        if first:
            recording.start_step({"id": "capture-regression"}, "", record=True)
        else:
            recording._capture()
        grab_deltas.append(host.grabs-before)
        assert grab_deltas[-1] == 1
        assert len(recording.frames) == len(samples)+1
        samples.append({"label": label, "time": clock.now, "position": [actor.robot.x(), actor.robot.y()],
                        "mouth": asdict(actor.robot.mouth), "lip_sample": execution.lip_samples[-1]})
        images.append(np.frombuffer(recording._last_frame_pixels, dtype=np.uint8).reshape(420, 720, 4).copy())
        # The actual captured pixels above must stand on their own. Only now
        # flush painting for an independent reference at the SAME pose/clock.
        actor.viewport().repaint()
        reference = capture_window(host).image
        references.append(reference)
        assert np.array_equal(images[-1], pixels(reference))

    try:
        capture("01-closed", first=True)
        assert actor.robot.mouth.opening == 0
        player.seek(1600)
        clock.now += .05
        assert actor.robot.mouth.opening == 0  # new audio position has not ticked
        capture("02-speaking")
        assert actor.robot.mouth.opening > .8
        mouth_changes = different_region(images[0], images[1], mouth_region)
        assert mouth_changes > 8, "Recorded mouth pixels did not follow the sampled PCM pose"
        start_position = QPointF(actor.robot.pos())
        actor.walk_to(QPointF(550, 270), speed=800)
        assert actor.robot.pos() == start_position  # command alone must not render destination
        player.seek(2500)
        clock.now += .25
        capture("03-moved")
        assert 350 < actor.robot.x() < 550 and actor.robot.mouth.opening == 0
        assert actor.robot.pos() != start_position
        populated = different_region(images[0], background, old_region)
        residual = different_region(images[2], background, old_region)
        assert populated > 500, "Initial frame did not contain a visible robot"
        assert residual == 0, "Old head/limb pixels remain in the captured previous region"
        assert recording._capture_time is None
        assert [x["time"] for x in execution.lip_samples] == [10., 10.05, 10.3]
        assert [x["position_ms"] for x in execution.lip_samples] == [100, 1600, 2500]
        recording.close()
        assert recording.writer.written == 3 and not recording.writer.thread.is_alive()
        for frame, reference in zip(recording.frames, references, strict=True):
            disk = QImage(str(execution.output / frame["file"]))
            assert not disk.isNull() and np.array_equal(pixels(disk), pixels(reference))
        actor.stop()
        assert not actor.timer.isActive() and not actor.motion.busy and not actor.isVisible()
        report = {"platform": qapp.platformName(), "native_backing_store_verified": False,
                  "fps_measured": False, "audio_backend": "synthetic clock, real PCM analysis and LipSyncController",
                  "host_grabs_per_recorded_frame": grab_deltas, "written_frames": recording.writer.written,
                  "png_equals_post_capture_repaint_reference": [True]*3,
                  "mouth_changed_pixels": mouth_changes, "old_region": list(old_region.getRect()),
                  "initial_robot_pixels_in_old_region": populated, "residual_old_region_pixels": residual,
                  "samples": samples, "writer_stopped": True, "actor_stopped": True}
        evidence = os.environ.get("SCREPH_CAPTURE_B_EVIDENCE")
        if evidence:
            output = Path(evidence)
            output.mkdir(parents=True, exist_ok=True)
            for frame, sample in zip(recording.frames, samples, strict=True):
                shutil.copy2(execution.output / frame["file"], output / (sample["label"]+".png"))
            report["image_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in output.glob('*.png')}
            (output / "capture-evidence.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    finally:
        recording.close()
        actor.stop()
