"""Record real quadrant attention and automatic travel on one offscreen clock."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPointF, QRectF, Qt, QCoreApplication
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from screph_character.activity_following import ActivityFollower
from screph_character.paths import ARTIFACTS_ROOT
from screph_character.robot_actor import RobotActor


WIDTH, HEIGHT, FPS, SECONDS = 1280, 800, 30, 32


class Stage(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(WIDTH, HEIGHT)
        self.setWindowTitle(self.tr("Скреп — устойчивое внимание и перемещение"))
        self.caption = self.tr("Приветствие")
        self.detail = self.tr("Один жест в начале, один — в конце показа")
        self.section = 0
        self.progress = 0.
        self.target = None
        self.travel = []
        self.follow_count = 0
        self.controls = []
        for name, text, x, y in (
            ("source", "Источник", 80, 240),
            ("method", "Операция", 1060, 210),
            ("result", "Результат", 80, 590),
            ("save", "Сохранить", 1060, 590),
            ("settings", "Параметры", 700, 310),
            ("preview", "Превью", 1060, 340),
        ):
            control = QPushButton(self.tr(text), self)
            control.setObjectName("quadrantPreview_" + name)
            control.setGeometry(x, y, 145, 42)
            control.setStyleSheet(
                "QPushButton{background:#ffffff;color:#354f61;border:1px solid #bfcfd4;"
                "border-radius:9px;font:15px 'Segoe UI';padding:5px;}")
            self.controls.append(control)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#eef3f4"))
        for x, y in ((28, 174), (650, 174), (28, 414), (650, 414)):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f8fafb"))
            p.drawRoundedRect(QRectF(x, y, 602, 295 if y == 414 else 208), 18, 18)
        p.setPen(QPen(QColor("#c8d8dc"), 1, Qt.PenStyle.DashLine))
        p.drawLine(640, 175, 640, 713)
        p.drawLine(28, 400, 1252, 400)
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        p.setPen(QColor("#467e83"))
        p.drawText(32, 34, self.tr("SCREPH   /   ХАРАКТЕР ДВИЖЕНИЯ"))
        p.setFont(QFont("Segoe UI", 25, QFont.Weight.DemiBold))
        p.setPen(QColor("#183c49"))
        p.drawText(32, 78, self.caption)
        p.setFont(QFont("Segoe UI", 14))
        p.setPen(QColor("#536b75"))
        p.drawText(QRectF(34, 94, 1210, 58), Qt.TextFlag.TextWordWrap, self.detail)
        p.setFont(QFont("Segoe UI", 10))
        for x, y, text in ((48, 197, "ВЕРХ СЛЕВА"), (670, 197, "ВЕРХ СПРАВА"),
                           (48, 440, "НИЗ СЛЕВА"), (670, 440, "НИЗ СПРАВА")):
            p.drawText(x, y, self.tr(text))
        if self.target is not None:
            rect = QRectF(self.target.geometry()).adjusted(-7, -7, 7, 7)
            p.setPen(QPen(QColor("#00958d"), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, 13, 13)
        p.setFont(QFont("Segoe UI", 12, QFont.Weight.DemiBold))
        p.setPen(QColor("#183c49"))
        p.drawText(34, 750, self.tr("Смена четверти после долгой работы: %1").replace("%1", str(self.follow_count)))
        for i, method in enumerate(self.travel):
            x = 815 + i * 84
            color = QColor("#008e85" if method == "boost" else "#c27e35")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, 727, 73, 31), 8, 8)
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
            p.drawText(QRectF(x, 727, 73, 31), Qt.AlignmentFlag.AlignCenter,
                       "CRT" if method == "teleport" else self.tr("Форсаж"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#d5e1e5"))
        p.drawRoundedRect(QRectF(32, 778, 1216, 4), 2, 2)
        p.setBrush(QColor("#008e85"))
        p.drawRoundedRect(QRectF(32, 778, 1216 * self.progress, 4), 2, 2)
        p.end()


def render(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise RuntimeError("This preview requires QT_QPA_PLATFORM=offscreen")
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for filename in ("segoeui.ttf", "segoeuib.ttf"):
        font = fonts / filename
        if font.exists():
            QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont("Segoe UI", 12))
    host = Stage()
    actor = RobotActor(host, base_scale=2.1)
    host.show()
    actor.show()
    actor.timer.stop()
    app.processEvents()
    actor.place(QPointF(365, 570))  # The only explicit placement: initial setup.
    clock = [0.]
    follower = ActivityFollower(lambda: actor, lambda: clock[0])
    initial = actor.motion.position
    token = None
    events, samples, travel, images, waves = [], [], [], [], []
    stable_position = None
    checkpoints = {7 * FPS: "short-actions", 13 * FPS: "sustained-work",
                   19 * FPS: "same-quarter", 27 * FPS: "crt", 31 * FPS: "farewell"}
    movie = output / "quadrant-travel-preview.mp4"
    partial = output / "quadrant-travel-preview.partial.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    encoder = subprocess.Popen([
        ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(partial),
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    completed = False

    def begin(index):
        nonlocal token
        if token is not None:
            follower.end(token)
        host.target = host.controls[index]
        token = follower.begin(host.target, kind="point")
        events.append({"time": clock[0], "event": "begin", "widget": host.target.objectName()})

    try:
        for frame in range(FPS * SECONDS):
            clock[0] = frame / FPS
            if frame in {0, 30 * FPS}:
                if frame:
                    host.caption = QCoreApplication.translate("Stage", "До встречи")
                    host.detail = QCoreApplication.translate("Stage", "Четыре перелёта на форсаже и один переход CRT")
                actor.wave(seconds=1.8)
                waves.append({"time": clock[0], "duration": 1.8})
            if 2 * FPS <= frame < 8 * FPS and frame % FPS == 0:
                host.caption = QCoreApplication.translate("Stage", "Короткие действия — без погони")
                host.detail = QCoreApplication.translate("Stage", "Работа переключается между четвертями. Скреп сохраняет свою позицию.")
                begin((0, 1, 2, 3, 0, 2)[frame // FPS - 2])
            if frame == 8 * FPS:
                host.caption = QCoreApplication.translate("Stage", "Долгая работа — одна смена четверти")
                host.detail = QCoreApplication.translate("Stage", "После трёх секунд внимания Скреп перемещается в верхнюю правую область.")
                begin(1)
            if frame in {14 * FPS, 16 * FPS, 18 * FPS}:
                if frame == 14 * FPS:
                    if len(follower.records) != 1 or actor.relocation.active:
                        raise RuntimeError("Sustained work must finish exactly one real relocation")
                    stable_position = actor.motion.position
                    follower.clear_scopes()
                    token = None
                host.caption = QCoreApplication.translate("Stage", "Внутри четверти — без мелких поправок")
                host.detail = QCoreApplication.translate("Stage", "Цели далеко друг от друга, но остаются в той же четверти. Позиция сохраняется.")
                begin({14 * FPS: 4, 16 * FPS: 5, 18 * FPS: 1}[frame])
            if frame == 20 * FPS:
                if len(follower.records) != 1:
                    raise RuntimeError("Same-quarter actions unexpectedly moved the actor")
                follower.clear_scopes()
                token, host.target = None, None
            if frame in {20 * FPS, 22 * FPS, 24 * FPS, 26 * FPS, 28 * FPS}:
                host.caption = QCoreApplication.translate("Stage", "Пять запросов автоматического перемещения")
                host.detail = QCoreApplication.translate("Stage", "Здесь маршрут задан сценарием: четыре форсажа и один CRT, отдельно от слежения за работой.")
                index = (frame // FPS - 20) // 2
                goal = ((420, 500), (820, 500), (420, 260), (960, 260), (640, 500))[index]
                if actor.busy:
                    raise RuntimeError("Previous travel has not completed")
                if not actor.relocate_to(QPointF(*goal), seconds=1.3, style="auto"):
                    raise RuntimeError(f"Automatic travel {index + 1} rejected: {actor.records[-1]}")
                record = {"time": clock[0], "destination": list(goal), "method": actor.relocation.method,
                          "auto_sequence": actor.relocation.accepted_auto_moves, "completed": False}
                travel.append(record)
                host.travel.append(record["method"])
            follower.advance()
            actor.advance_frame(1 / FPS)
            if travel and not travel[-1]["completed"] and not actor.relocation.active:
                travel[-1]["completed"] = actor.relocation.phase == "reached"
                travel[-1]["finished"] = (frame + 1) / FPS
            if frame < 8 * FPS and actor.motion.position != initial:
                raise RuntimeError("Short actions changed initial position")
            if 14 * FPS <= frame < 20 * FPS and actor.motion.position != stable_position:
                raise RuntimeError("Same-quarter actions adjusted the position")
            host.follow_count = len(follower.records)
            host.progress = (frame + 1) / (FPS * SECONDS)
            app.processEvents()
            host.update()
            image = host.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
            sample = {"frame": frame, "time": clock[0], "feet": asdict(actor.motion.position),
                      "method": actor.relocation.method, "phase": actor.relocation.phase,
                      "mode": actor.mode, "boost": actor.robot.boost_level,
                      "hands": dict(actor.robot.hands), "follower_count": len(follower.records)}
            samples.append(sample)
            if frame in checkpoints:
                path = output / f"quadrant-{checkpoints[frame]}.png"
                if not image.save(str(path)):
                    raise RuntimeError(f"Cannot save {path}")
                images.append(str(path))
            encoder.stdin.write(bytes(image.constBits()))
        encoder.stdin.close()
        errors = encoder.stderr.read().decode("utf-8", errors="replace")
        if encoder.wait() != 0:
            raise RuntimeError("Preview encoding failed: " + errors)
        methods = [row["method"] for row in travel]
        if methods.count("boost") != 4 or methods.count("teleport") != 1 or not all(row["completed"] for row in travel):
            raise RuntimeError(f"Unexpected travel distribution or completion: {travel}")
        if len(follower.records) != 1 or follower.records[0]["status"] != "reached":
            raise RuntimeError(f"Following did not finish: {list(follower.records)}")
        for wave in waves:
            wave_frames = samples[int(wave["time"] * FPS):int((wave["time"] + 1.7) * FPS)]
            if not any("wave" in row["hands"].values() for row in wave_frames):
                raise RuntimeError("A requested greeting was not rendered")
        reader = imageio_ffmpeg.read_frames(str(partial), pix_fmt="rgb24")
        metadata = next(reader)
        decoded = sum(1 for _ in reader)
        if decoded != FPS * SECONDS or tuple(metadata["size"]) != (WIDTH, HEIGHT):
            raise RuntimeError(f"Decoded video does not match: {metadata}, {decoded} frames")
        partial.replace(movie)
        report = {"movie": str(movie), "fps": FPS, "duration_seconds": SECONDS,
                  "decoded_frames": decoded, "decoded_size": list(metadata["size"]),
                  "qualification": "Offscreen component preview; actual RobotActor and ActivityFollower, one 30fps clock. Native coins integration is separately qualified.",
                  "explicit_placements": 1, "waves": waves, "events": events,
                  "follower_records": list(follower.records), "scripted_auto_travel": travel,
                  "scripted_method_counts": {"boost": methods.count("boost"), "teleport": methods.count("teleport")},
                  "short_actions_position_unchanged": True, "same_quarter_position_unchanged": True,
                  "actor_records": actor.records, "images": images, "samples": samples}
        report_path = output / "quadrant-travel-preview.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        completed = True
        print(json.dumps({"movie": str(movie), "report": str(report_path), "images": images,
                          "counts": report["scripted_method_counts"], "decoded_frames": decoded}, ensure_ascii=False))
    finally:
        follower.reset()
        actor.stop()
        host.close()
        if not completed and encoder.poll() is None:
            encoder.stdin.close()
            encoder.terminate()
            encoder.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", nargs="?", type=Path, default=ARTIFACTS_ROOT / "quadrant-travel-preview")
    render(parser.parse_args().output.resolve())


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
