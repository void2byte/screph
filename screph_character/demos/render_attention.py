"""Fixed-step attention recording using actual widgets and the actual robot paint."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QCoreApplication
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from screph_character.demos.preview import configure_preview
from screph_character.demos.render_presentation import FPS, HEIGHT, WIDTH, digest
from screph_character.paths import ARTIFACTS_ROOT
from screph_character.presentation.host import PresentationHost
from screph_character.robot_actor import RobotActor


class AttentionPlayground(QWidget):
    """A spatial fixture whose two real source buttons remain operable."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Screph — внимание персонажа"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        self.title = QLabel(self.tr("Сначала взгляд, затем голова и жест"), self)
        font = self.title.font()
        font.setPointSize(font.pointSize() + 7)
        font.setBold(True)
        self.title.setFont(font)
        layout.addWidget(self.title)
        self.caption = QLabel(self)
        self.caption.setWordWrap(True)
        self.caption.setMinimumHeight(48)
        layout.addWidget(self.caption)
        self.stage = QWidget(self)
        self.stage.setAutoFillBackground(True)
        layout.addWidget(self.stage, 1)
        self.click_count = 0
        self.left = QPushButton(self.tr("Левая цель"), self.stage)
        self.right = QPushButton(self.tr("Правая цель"), self.stage)
        self.left.setObjectName("attentionLeftTarget")
        self.right.setObjectName("attentionRightTarget")
        self.left.clicked.connect(self._pressed)
        self.right.clicked.connect(self._pressed)
        self.left_host = PresentationHost(self.left, self.stage)
        self.right_host = PresentationHost(self.right, self.stage)
        self.actor = RobotActor(self.stage, base_scale=2.1)
        self.actor.timer.stop()
        self.actor.set_facing("front")
        self.actor.show()
        self.footer = QLabel(self.tr("Увеличенная вставка — лицо из того же кадра Qt."), self)
        layout.addWidget(self.footer)

    def _pressed(self):
        self.click_count += 1

    def arrange(self):
        # Deliberate positions are part of this spatial demonstration scene.
        self.left_host.resize(self.left_host.sizeHint())
        self.right_host.resize(self.right_host.sizeHint())
        self.left_host.move(110, 210)
        self.right_host.move(self.stage.width()-110-self.right_host.width(), 210)
        self.actor.place(QPointF(self.stage.width()*.5, self.stage.height()*.70))
        self.actor.raise_()

    def closeEvent(self, event):
        self.actor.stop()
        super().closeEvent(event)


def telemetry(window, index, scene, simulation_time):
    actor, robot = window.actor, window.actor.robot
    snapshot, attention = actor.target_snapshot, actor.attention
    rect = snapshot.rect
    bounds = robot.sceneBoundingRect()
    session = actor.presentation.session
    elapsed = session.elapsed if session is not None else None
    item = actor.presentation.item
    return {
        "frame": index, "time": index/FPS, "simulation_time": simulation_time,
        "scene": scene, "caption": window.caption.text(), "mode": actor.mode,
        "state": actor.presentation.state, "position": [robot.x(), robot.y()],
        "scale": robot.scale(), "look": [robot.look.x(), robot.look.y()],
        "head_yaw": robot.head_yaw, "body_yaw": robot.body_yaw,
        "face_tilt": robot.face_tilt, "angles": dict(robot.angles),
        "hands": dict(robot.hands), "hand_angles": dict(robot.hand_angles),
        "holding": robot.holding, "point_rendered": actor._point_rendered,
        "attention_age": attention.age,
        "attention_look": [attention.look.x(), attention.look.y()],
        "attention_head_yaw": attention.head_yaw,
        "target": {"identity": repr(snapshot.identity), "available": snapshot.available,
                   "point": [snapshot.point.x(), snapshot.point.y()] if snapshot.available else None,
                   "rect": [rect.x(), rect.y(), rect.width(), rect.height()] if rect is not None else None},
        "session_elapsed": elapsed,
        "viewer_glance": actor.presentation.state == "hold" and elapsed is not None and .35 <= elapsed-2.0 < .95,
        "item_visible": item is not None and item.isVisible(),
        "robot_bounds": [bounds.x(), bounds.y(), bounds.width(), bounds.height()],
        "stage_size": [window.stage.width(), window.stage.height()],
        "sources_visible": [window.left.isVisible(), window.right.isVisible()],
        "click_count": window.click_count,
    }


def render(output_directory: Path, *, offscreen=False):
    # The entire directory is a new recording session; no existing artifact is overwritten.
    output_directory.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    window = AttentionPlayground()
    window.resize(WIDTH, HEIGHT)
    window.show()
    app.processEvents()
    window.arrange()
    output = output_directory / "robot-attention.mp4"
    partial = output_directory / "robot-attention.partial.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process = subprocess.Popen([
        ffmpeg, "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0", "-an",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(partial),
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    frames, samples, commands, cropped = [], [], [], []
    scene, simulation_time = "initial", 0.0
    held_samples = set()

    def capture(*, advance=True, sample=None):
        nonlocal simulation_time
        if len(frames) >= 25*FPS:
            raise RuntimeError("Attention recording exceeded twenty-five seconds")
        if advance:
            window.actor.advance_frame(1/FPS)
            simulation_time += 1/FPS
        app.processEvents()
        state = telemetry(window, len(frames), scene, simulation_time)
        frames.append(state)
        x, y, width, height = state["robot_bounds"]
        sw, sh = state["stage_size"]
        if x < 0 or y < 0 or x+width > sw or y+height > sh:
            cropped.append(state["frame"])
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
        if (window.width(), window.height()) != (WIDTH, HEIGHT):
            raise RuntimeError("Unexpected client size")
        if (image.width(), image.height()) != (WIDTH, HEIGHT):
            image = image.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        # Coordinates below describe the normalized video pixels. QImage.scaled
        # retains the native DPR, which would scale the inset a second time.
        image.setDevicePixelRatio(1.0)
        # Enlarge only pixels already present in this exact native widget capture.
        face = window.actor.robot.mapRectToScene(QRectF(-48, -137, 96, 86))
        top_left = window.actor.viewport().mapTo(window, window.actor.mapFromScene(face.topLeft()))
        bottom_right = window.actor.viewport().mapTo(window, window.actor.mapFromScene(face.bottomRight()))
        crop = QRect(top_left, bottom_right).intersected(window.rect())
        inset_origin = window.stage.mapTo(window, QPoint(window.stage.width()-250,
                                                         window.stage.height()-225))
        inset = QRect(inset_origin, QPoint(inset_origin.x()+239, inset_origin.y()+214))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(inset, image.copy(crop))
        painter.end()
        state["face_inset_source"] = [crop.x(), crop.y(), crop.width(), crop.height()]
        state["face_inset_destination"] = [inset.x(), inset.y(), inset.width(), inset.height()]
        if scene == "holding-item" and state["holding"]:
            key = "viewer" if state["viewer_glance"] else ("back-to-item" if (state["session_elapsed"] or 0) >= 3 else "item")
            if key not in held_samples:
                held_samples.add(key)
                sample = f"holding-{key}"
            if state["state"] == "hold" and 2.70 <= state["session_elapsed"] < 2.70+1/FPS:
                sample = "holding-viewer-middle"
        if sample:
            path = output_directory / f"attention-{sample}.png"
            if not image.save(str(path)):
                raise RuntimeError(f"Cannot save {path}")
            samples.append({**state, "image": str(path), "sha256": digest(path)})
        process.stdin.write(bytes(image.constBits()))
        return state

    def hold(seconds):
        for _ in range(round(seconds*FPS)):
            capture()

    def issue(name, callback):
        before = capture(advance=False, sample=f"{name}-before")
        result = callback()
        if result is False:
            raise RuntimeError(f"Command rejected: {name}")
        after = capture(advance=False, sample=f"{name}-after-command")
        for key in ("position", "scale", "look", "head_yaw", "body_yaw", "angles"):
            if before[key] != after[key]:
                raise RuntimeError(f"Command changed the displayed {key}: {name}")
        commands.append({"command": name, "simulation_time": simulation_time,
                         "before_frame": before["frame"], "after_frame": after["frame"]})
        for step in range(1, 8):
            capture(sample=f"{name}-step-{step}")

    def point(widget):
        return window.actor.point_at(widget, anchor=lambda rect: QPointF(rect.center()))

    try:
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Две настоящие кнопки. Персонаж смотрит на выбранную цель."))
        capture(advance=False, sample="initial")
        hold(.6)
        scene = "left-target"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Левая цель: глаза начинают движение раньше головы и руки."))
        issue("point-left", lambda: point(window.left))
        hold(1.6)
        scene = "same-target"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Повтор той же команды сохраняет внимание и уже начатый жест."))
        issue("repeat-left", lambda: point(window.left))
        hold(1.0)
        scene = "moving-target"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Та же кнопка плавно движется: взгляд и жест следуют за ней."))
        initial = window.left_host.pos()
        for step in range(60):
            window.left_host.move(initial+QPoint(round(36*(step+1)/60), round(-22*(step+1)/60)))
            capture(sample="moving-target-end" if step == 59 else None)
        scene = "jump-target"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Резкий перенос той же цели: новый поворот начинается из текущей позы."))
        issue("jump-same-widget", lambda: window.left_host.move(round(window.stage.width()*.70), 175))
        hold(1.6)
        scene = "new-target"
        window.right_host.move(110, 210)
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Другая кнопка слева: взгляд снова опережает указательный жест."))
        issue("point-right", lambda: point(window.right))
        hold(1.6)
        scene = "target-loss"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Цель скрывается: персонаж прекращает указание и освобождает внимание."))
        issue("hide-current-target", window.right_host.hide)
        hold(.5)
        if window.actor.target_snapshot.available or window.actor.mode == "point":
            raise RuntimeError("Hidden target retained attention ownership")
        window.right_host.show()
        scene = "holding-item"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Удерживая элемент, робот ненадолго смотрит на зрителя и возвращает взгляд."))
        issue("present-right", lambda: window.actor.present_widget(window.right, hold=1.8, scale=1.7))
        for _ in range(8*FPS):
            if not window.actor.presentation.busy:
                break
            capture()
        else:
            raise RuntimeError("Held presentation did not finish")
        if held_samples != {"item", "viewer", "back-to-item"}:
            raise RuntimeError(f"Missing held gaze phases: {held_samples}")
        scene = "source-input"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Исходные кнопки остаются видимыми и принимают нажатия."))
        QTest.mouseClick(window.left, Qt.MouseButton.LeftButton)
        QTest.mouseClick(window.right, Qt.MouseButton.LeftButton)
        if window.click_count != 2 or not window.left.isVisible() or not window.right.isVisible():
            raise RuntimeError("Original source buttons lost input")
        capture(sample="source-input")
        hold(.6)
        scene = "ordinary-size"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Обычный размер персонажа: те же цели, тот же порядок взгляда и жеста."))
        capture(sample="ordinary-size-before")
        old_actor = window.actor
        old_actor.stop()
        old_actor.hide()
        old_actor.deleteLater()
        window.actor = RobotActor(window.stage)
        window.actor.timer.stop()
        window.actor.set_facing("front")
        window.actor.show()
        window.actor.place(QPointF(window.stage.width()*.5, window.stage.height()*.70))
        window.actor.raise_()
        commands.append({"command": "new-default-scale-actor", "simulation_time": simulation_time,
                         "base_scale": 1.0, "character_scale": window.actor.character_scale})
        capture(advance=False, sample="ordinary-size-after")
        issue("ordinary-point-left", lambda: point(window.right))
        hold(.7)
        issue("ordinary-point-right", lambda: point(window.left))
        hold(.7)
        scene = "cleanup"
        window.caption.setText(QCoreApplication.translate("AttentionPlayground", "Завершение: цели доступны, временные объекты освобождены."))
        window.actor.stop()
        capture(advance=False, sample="cleanup")
        if window.actor.target_snapshot.available or window.actor.presentation.busy:
            raise RuntimeError("Final cleanup retained target or presentation ownership")
        process.stdin.close()
        errors = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=45):
            raise RuntimeError(errors)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        window.close()
        app.processEvents()

    decoded = subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-i", str(partial), "-map", "0:v:0",
        "-f", "hash", "-hash", "sha256", "-",
    ], check=True, capture_output=True, timeout=45, creationflags=flags)
    if cropped:
        raise RuntimeError(f"Character crossed the stage boundary: {cropped}")
    partial.replace(output)
    lead_evidence = []
    for index, command in enumerate(commands):
        if "before_frame" not in command or not ("point" in command["command"] or command["command"] == "jump-same-widget"):
            continue
        baseline = frames[command["before_frame"]]
        end = next((entry["before_frame"] for entry in commands[index+1:]
                    if "before_frame" in entry), len(frames))
        segment = frames[command["after_frame"]+1:end]
        def onset(keys):
            for state in segment:
                if any(abs(state[key]-baseline[key]) > 1e-5 for key in keys):
                    return {"frame": state["frame"], "simulation_time": state["simulation_time"],
                            "seconds_after_command": state["simulation_time"]-command["simulation_time"]}
            return None
        eyes = next((state for state in segment if any(abs(a-b) > 1e-5
                     for a, b in zip(state["look"], baseline["look"]))), None)
        arm = next((state for state in segment if any(abs(state["angles"].get(key, 0)-baseline["angles"].get(key, 0)) > 1e-5
                    for key in ("la", "lf", "ra", "rf"))), None)
        def stamp(state):
            return None if state is None else {"frame": state["frame"],
                "simulation_time": state["simulation_time"],
                "seconds_after_command": state["simulation_time"]-command["simulation_time"]}
        lead_evidence.append({"command": command["command"], "eyes_onset": stamp(eyes),
                              "head_onset": onset(("head_yaw",)), "arm_onset": stamp(arm)})
    report = {
        "kind": "deterministic Qt component attention render", "status": "passed",
        "capture_mode": "offscreen" if offscreen else "native-window",
        "native_live_verified": False, "video": str(output), "sha256": digest(output),
        "video_decoded": True, "decoded_video_hash": decoded.stdout.decode().strip(),
        "fps": FPS, "frame_count": len(frames), "duration": len(frames)/FPS,
        "simulation_duration": simulation_time, "width": WIDTH, "height": HEIGHT,
        "audio": False, "cropped_frames": cropped,
        "timing": {"head_lead": .10, "hand_lead": .20, "hand_blend": .25},
        "method": "Public QWidget commands; one advance_frame(1/30); actual window.grab; face inset from same pixels",
        "commands": commands, "lead_evidence": lead_evidence, "samples": samples, "telemetry": frames,
    }
    report_path = output_directory / "attention-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"video": str(output), "report": str(report_path),
                      "duration": len(frames)/FPS}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Record deterministic character attention")
    parser.add_argument("--output-directory", type=Path, default=ARTIFACTS_ROOT / "attention-render")
    parser.add_argument("--offscreen", action="store_true",
                        help="Qt offscreen capture; does not qualify native live repaint")
    arguments = parser.parse_args()
    if arguments.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    render(arguments.output_directory.resolve(), offscreen=arguments.offscreen)


if __name__ == "__main__":
    main()
