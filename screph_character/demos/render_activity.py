"""Offscreen recording of actual action following, moving supports and CRT travel."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QCoreApplication
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QWidget

from screph_character.activity_following import ActivityFollower
from screph_character.paths import ARTIFACTS_ROOT
from screph_character.robot_actor import RobotActor


WIDTH, HEIGHT, FPS, SECONDS = 1080, 760, 30, 20


class ActivityMarker(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def follow(self, target):
        if target is None:
            self.hide()
            return
        rectangle = target.rect().translated(target.mapTo(self.parentWidget(), QPoint()))
        self.setGeometry(rectangle.adjusted(-12, -12, 42, 12))
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rectangle = QRectF(5, 5, self.width() - 40, self.height() - 10)
        painter.setPen(QPen(QColor("#1687af"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rectangle, 10, 10)
        point = rectangle.topRight() + QPointF(12, 4)
        painter.setBrush(QColor("#1687af"))
        painter.drawEllipse(point, 5, 5)
        painter.drawLine(point, point + QPointF(9, 13))
        painter.end()


class Stage(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Скреп — внимание и опора"))
        self.resize(WIDTH, HEIGHT)
        self.caption = self.tr("Короткие действия в разных областях")
        self.detail = self.tr("Скреп остаётся на месте, пока работа переключается каждые две секунды")
        self.target = None
        self.left = self.block(40, self.tr("Источник"), "leftBlock")
        self.right = self.block(700, self.tr("Обработка"), "rightBlock")
        self.left_button = self.button(self.left, self.tr("Выбрать файл"), "sourceAction")
        self.right_button = self.button(self.right, self.tr("Применить"), "processingAction")
        self.marker = ActivityMarker(self)

    def block(self, x, title, name):
        block = QFrame(self)
        block.setObjectName(name)
        # The full standing body must fit in the active bottom quarter.
        # At this scale it is 154px high: 540 - 154 > HEIGHT / 2.
        block.setGeometry(x, 540, 340, 155)
        block.setFrameShape(QFrame.Shape.Box)
        block.setLineWidth(2)
        block.setStyleSheet("QFrame {background:#e4eaf0;border:2px solid #b3bdc7;border-radius:0px;}")
        label = QLabel(title, block)
        label.setGeometry(20, 88, 280, 32)
        label.setStyleSheet("border:0;background:transparent;color:#596a79;font:15px 'Segoe UI';")
        return block

    def button(self, block, text, name):
        button = QPushButton(text, block)
        button.setObjectName(name)
        button.setGeometry(80, 42, 180, 42)
        button.setStyleSheet("QPushButton {background:#ffffff;color:#203345;border:1px solid #8fa3b4;"
                            "border-radius:6px;font:16px 'Segoe UI';}")
        return button

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#f7f8fa"))
        painter.setPen(QColor("#607586"))
        painter.setFont(QFont("Segoe UI", 12))
        painter.drawText(40, 40, self.tr("SCREPH / СКРЕП"))
        painter.setPen(QColor("#233746"))
        painter.setFont(QFont("Segoe UI", 23, QFont.Weight.DemiBold))
        painter.drawText(40, 83, self.caption)
        painter.setFont(QFont("Segoe UI", 14))
        painter.setPen(QColor("#607586"))
        painter.drawText(QRectF(40, 104, 1000, 76), Qt.TextFlag.TextWordWrap, self.detail)
        painter.setFont(QFont("Segoe UI", 12))
        painter.drawText(40, 730, self.tr("Настоящие Qt-виджеты · время кадра управляется сценарием"))
        painter.end()


def render(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise RuntimeError("Activity preview requires the offscreen Qt platform")
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont("Segoe UI", 12))
    host = Stage()
    actor = RobotActor(host, base_scale=2.1)
    host.show()
    actor.show()
    actor.timer.stop()
    app.processEvents()
    actor.place(QPointF(480, 365))
    clock = [0.]
    follower = ActivityFollower(lambda: actor, lambda: clock[0])
    movie = output / "activity-preview.mp4"
    partial = output / "activity-preview.partial.mp4"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process = subprocess.Popen([
        imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-y",
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}",
        "-framerate", str(FPS), "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "fast",
        "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(partial),
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    samples, images, action_events = [], [], []
    token, platform = None, None
    initial_feet = actor.motion.position
    checkpoints = {165: "short-actions", 315: "supported", 424: "moving-support", 513: "crt-arrival"}
    completed = False
    try:
        for frame in range(FPS * SECONDS):
            clock[0] = frame / FPS
            if frame in {0, 60, 120, 180}:
                if token is not None:
                    follower.end(token)
                    action_events.append({"event": "end", "time": clock[0], "token": token})
                target = host.left_button if frame in {0, 120} else host.right_button
                token = follower.begin(target, kind="point")
                host.target = target
                action_events.append({"event": "begin", "time": clock[0], "token": token,
                                      "widget": target.objectName()})
            if frame == 180:
                host.caption = QCoreApplication.translate("Stage", "Работа продолжается в одной области")
                host.detail = QCoreApplication.translate("Stage", "После трёх секунд Скреп приближается и выбирает настоящую опору")
            if frame == 360:
                follower.end(token)
                action_events.append({"event": "end", "time": clock[0], "token": token})
                token, host.target = None, None
                landing = actor.support.landing
                if landing is None or landing.widget is None:
                    raise RuntimeError("Automatic following did not reach a real support")
                platform = landing.widget
                # Move the actual support's owning block, never the robot.
                if platform is host.right or host.right.isAncestorOf(platform):
                    platform = host.right
                elif platform is host.left or host.left.isAncestorOf(platform):
                    platform = host.left
                else:
                    raise RuntimeError("Automatic landing chose a support outside the visible blocks")
                host.caption = QCoreApplication.translate("Stage", "Опора движется вместе с интерфейсом")
                host.detail = QCoreApplication.translate("Stage", "Начало движения вверх сжимает ноги, движение вниз вызывает короткий отскок")
            if 360 <= frame < 390:
                platform.move(platform.x(), platform.y() - 1)
            if 420 <= frame < 450:
                platform.move(platform.x(), platform.y() + 1)
            if frame == 480:
                host.caption = QCoreApplication.translate("Stage", "Перемещение за полторы секунды")
                host.detail = QCoreApplication.translate("Stage", "Экран гаснет в прежней точке и включается в новой; в воздухе работает джетпак")
                if not actor.relocate_to(QPointF(465, 355), seconds=1.5, style="teleport"):
                    raise RuntimeError("Explicit CRT relocation was rejected")
            follower.advance()
            actor.advance_frame(1 / FPS)
            host.marker.follow(host.target)
            app.processEvents()
            host.update()
            image = host.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
            state = {"frame": frame, "time": clock[0], "feet": asdict(actor.motion.position),
                     "support": asdict(actor.support.frame), "relocation": actor.relocation.phase,
                     "power": asdict(actor.power.frame), "jetpack_thrust": actor.robot.thrust,
                     "support_widget": (actor.support.landing.widget.objectName()
                                        if actor.support.landing and actor.support.landing.widget else None)}
            samples.append(state)
            if frame < 180 and actor.motion.position != initial_feet:
                raise RuntimeError("Short alternating actions unexpectedly relocated the actor")
            if frame in checkpoints:
                path = output / f"activity-{checkpoints[frame]}.png"
                if not image.save(str(path)):
                    raise RuntimeError(f"Cannot save {path}")
                images.append({"file": str(path), **state})
            process.stdin.write(bytes(image.constBits()))
        process.stdin.close()
        error = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait() != 0:
            raise RuntimeError("Activity video encoding failed: " + error)
        phases = {state["support"]["phase"] for state in samples}
        if not {"hover", "standing", "compress", "bounce"} <= phases:
            raise RuntimeError(f"Missing actual support behavior: {phases}")
        records = list(follower.records)
        if len(records) != 1 or records[0]["active_seconds"] <= 3 or records[0]["surface"] is None:
            raise RuntimeError(f"Automatic relocation receipt is not supported: {records}")
        partial.replace(movie)
        completed = True
        report = {"fps": FPS, "duration_seconds": SECONDS, "movie": str(movie),
                  "scope": "Actual RobotActor and ActivityFollower with QWidget supports; fixed active frame clock",
                  "native_qualification": False, "action_events": action_events,
                  "follower_records": records, "actor_records": actor.records,
                  "images": images, "samples": samples}
        (output / "activity-preview.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"movie": str(movie), "images": [item["file"] for item in images],
                          "support_phases": sorted(phases), "follower_records": records}, ensure_ascii=False))
    finally:
        follower.reset()
        actor.stop()
        host.close()
        if not completed and process.poll() is None:
            process.stdin.close()
            process.terminate()
            process.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", nargs="?", type=Path, default=ARTIFACTS_ROOT / "activity-preview")
    options = parser.parse_args()
    render(options.output.resolve())


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
