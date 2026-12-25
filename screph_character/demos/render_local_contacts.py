"""Twelve-second Qt component preview of local contact and direct boost travel."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPointF, QRectF, Qt, QCoreApplication
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from screph_character.paths import ARTIFACTS_ROOT
from screph_character.presentation.host import PresentationHost
from screph_character.robot_actor import RobotActor


WIDTH, HEIGHT, FPS, SECONDS = 1000, 560, 30, 12


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def control_digest(control):
    image = control.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    return hashlib.sha256(bytes(image.constBits())).hexdigest()


class Stage(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(WIDTH, HEIGHT)
        self.setWindowTitle(self.tr("Скреп — контакт с интерфейсом"))
        self.caption = self.tr("Скреп рядом с интерфейсом")
        self.detail = self.tr("Настоящие кнопки и один непрерывный показ")
        self.progress = 0.
        self.click_count = 0
        self.controls, self.hosts = [], []
        for name, text, x in (("source", "Источник", 290), ("operation", "Операция", 450),
                              ("result", "Результат", 610), ("incoming", "Параметры", 1010)):
            control = QPushButton(self.tr(text), self)
            control.setObjectName("localContacts_" + name)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.clicked.connect(self._clicked)
            control.setStyleSheet("QPushButton{background:#fff;color:#294853;border:1px solid #b7cdd2;"
                                  "border-radius:8px;font:15px 'Segoe UI';}")
            host = PresentationHost(control, self, margin=14)
            host.setGeometry(x, 265, 132, 66)
            host.show()
            self.controls.append(control)
            self.hosts.append(host)

    def _clicked(self):
        self.click_count += 1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#edf4f5"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#f8fbfc"))
        painter.drawRoundedRect(QRectF(25, 166, WIDTH - 50, 274), 18, 18)
        painter.setPen(QColor("#3c7c80"))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.drawText(30, 32, self.tr("SCREPH  /  ДВИЖЕНИЕ РЯДОМ С ИНТЕРФЕЙСОМ"))
        painter.setPen(QColor("#193e4c"))
        painter.setFont(QFont("Segoe UI", 25, QFont.Weight.DemiBold))
        painter.drawText(30, 78, self.caption)
        painter.setFont(QFont("Segoe UI", 14))
        painter.setPen(QColor("#59747e"))
        painter.drawText(QRectF(30, 98, 940, 52), Qt.TextFlag.TextWordWrap, self.detail)
        painter.setFont(QFont("Segoe UI", 13, QFont.Weight.DemiBold))
        painter.setPen(QColor("#193e4c"))
        painter.drawText(30, 485, self.tr("Нажатий на кнопки: %1").replace("%1", str(self.click_count)))
        painter.setFont(QFont("Segoe UI", 11))
        painter.setPen(QColor("#59747e"))
        painter.drawText(30, 514, self.tr("Контакт слегка сдвигает кнопку. Затем она возвращается на место."))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#d2e2e6"))
        painter.drawRoundedRect(QRectF(30, 539, 940, 4), 2, 2)
        painter.setBrush(QColor("#008e86"))
        painter.drawRoundedRect(QRectF(30, 539, 940 * self.progress, 4), 2, 2)
        painter.end()


def render(output: Path):
    output.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise RuntimeError("This component preview requires Qt offscreen")
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for filename in ("segoeui.ttf", "segoeuib.ttf"):
        path = fonts / filename
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont("Segoe UI", 12))
    host = Stage()
    actor = RobotActor(host, base_scale=1.6)
    host.show()
    actor.show()
    actor.timer.stop()
    app.processEvents()
    actor.place(QPointF(150, 300))  # The sole initial placement; all travel uses commands.
    actor.raise_()
    initial_hashes = {control.objectName(): control_digest(control) for control in host.controls}
    initial_geometry = {control.objectName(): [control.geometry().x(), control.geometry().y(),
                        control.width(), control.height()] for control in host.controls}
    movie = output / "local-contacts-preview.mp4"
    partial = output / "local-contacts-preview.partial.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    encoder = subprocess.Popen([
        ffmpeg, "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0", "-an",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(partial),
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    phase = "initial"
    commands, samples, images, contacts = [], [], [], []
    incoming_start = host.hosts[-1].x()
    checkpoints = {0: "initial", 38: "first-flight-contact", 52: "first-flight-arrival",
                   119: "incoming-control", 125: "incoming-reaction", 210: "teleport-start",
                   218: "teleport-light", 224: "teleport-arrival", 289: "return-flight-contact",
                   359: "finished"}
    recorded = 0
    complete = False

    def command(frame, name, goal, style):
        if actor.busy:
            raise RuntimeError(f"Previous command still owns motion: {name}")
        accepted = actor.relocate_to(QPointF(*goal), seconds=.8, style=style)
        row = {"time": frame / FPS, "name": name, "style": style, "anchor": list(goal),
               "seconds": .8, "accepted": accepted, "completed": False}
        commands.append(row)
        if not accepted:
            raise RuntimeError(f"Travel rejected: {row}")

    try:
        for frame in range(FPS * SECONDS):
            if frame == 30:
                phase = "first-boost"
                host.caption = QCoreApplication.translate("Stage", "Форсаж проходит прямо")
                host.detail = QCoreApplication.translate("Stage", "Кнопки слегка отзываются на касание. Перелёт продолжается.")
                command(frame, "boost-through-controls", (850, 300), "boost")
            if frame == 90:
                phase = "incoming-control"
                host.caption = QCoreApplication.translate("Stage", "Кнопка приближается к Скрепу")
                host.detail = QCoreApplication.translate("Stage", "Скреп замечает контакт, даже когда сам стоит на месте.")
            if 102 <= frame <= 126:
                t = (frame - 102) / 24
                host.hosts[-1].move(round(incoming_start + (805 - incoming_start) * t), 265)
            if 168 <= frame <= 192:
                t = (frame - 168) / 24
                host.hosts[-1].move(round(805 + (incoming_start - 805) * t), 265)
            if frame == 198:
                phase = "teleport"
                host.caption = QCoreApplication.translate("Stage", "Телепорт оставляет кнопки на месте")
                host.detail = QCoreApplication.translate("Stage", "Скреп исчезает и появляется слева. Между ними ничего не задевает.")
            if frame == 210:
                command(frame, "teleport-over-controls", (150, 300), "teleport")
            if frame == 276:
                phase = "second-boost"
                host.caption = QCoreApplication.translate("Stage", "Ещё один прямой перелёт")
                host.detail = QCoreApplication.translate("Stage", "Те же кнопки, новое касание. Нажатий по-прежнему нет.")
                command(frame, "second-boost-through-controls", (850, 300), "boost")
            if frame == 318:
                phase = "finished"
                host.caption = QCoreApplication.translate("Stage", "Кнопки вернулись на место")
                host.detail = QCoreApplication.translate("Stage", "Скреп завершил перелёты. Интерфейс готов к работе.")
            actor.advance_frame(1 / FPS)
            if commands and not commands[-1]["completed"] and not actor.relocation.active:
                commands[-1]["completed"] = actor.relocation.phase == "reached"
                commands[-1]["finished"] = (frame + 1) / FPS
                commands[-1]["actual_seconds"] = commands[-1]["finished"] - commands[-1]["time"]
            host.progress = (frame + 1) / (FPS * SECONDS)
            host.update()
            app.processEvents()
            new_records = actor.records[recorded:]
            recorded = len(actor.records)
            for record in new_records:
                if "interaction" in record:
                    interaction = dict(record["interaction"])
                    interaction["motion_time"] = interaction.pop("time", None)
                    contacts.append({**interaction, "time": (frame + 1) / FPS, "phase": phase})
            sample = {"frame": frame, "time": (frame + 1) / FPS, "phase": phase,
                      "feet": asdict(actor.motion.position), "action": actor.motion_frame.action,
                      "method": actor.relocation.method, "travel_phase": actor.relocation.phase,
                      "boost": actor.robot.boost_level, "click_count": host.click_count,
                      "source_offsets": {control.objectName(): [item.offset.x(), item.offset.y()]
                                         for control, item in zip(host.controls, host.hosts)},
                      "incoming_host_x": host.hosts[-1].x(), "emotion": actor.robot.emotion}
            samples.append(sample)
            image = host.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
            if (image.width(), image.height()) != (WIDTH, HEIGHT):
                image = image.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            image.setDevicePixelRatio(1)
            if frame in checkpoints:
                path = output / f"local-{checkpoints[frame]}.png"
                if not image.save(str(path)):
                    raise RuntimeError(f"Could not save {path}")
                images.append({"frame": frame, "phase": phase, "path": str(path), "sha256": digest(path)})
            encoder.stdin.write(bytes(image.constBits()))
        encoder.stdin.close()
        errors = encoder.stderr.read().decode("utf-8", errors="replace")
        if encoder.wait(timeout=30):
            raise RuntimeError("Encoding failed: " + errors)
        crossed = {actor.world._key(control) for control in host.controls[:3]}
        first_brushes = {event["obstacle"] for event in contacts
                         if event["phase"] == "first-boost" and event["action"] == "brush"}
        if first_brushes != crossed:
            raise RuntimeError(f"Missing direct flight contacts: {first_brushes}, expected {crossed}")
        incoming_key = actor.world._key(host.controls[-1])
        incoming = [event for event in contacts if event["obstacle"] == incoming_key
                    and event["action"] in {"bump", "head_bump", "stumble"}]
        if not incoming:
            raise RuntimeError("Incoming control did not produce an ordinary contact reaction")
        teleport_contacts = [event for event in contacts if event["phase"] == "teleport"
                             and event["obstacle"] in crossed]
        if teleport_contacts:
            raise RuntimeError(f"Teleport touched intermediate buttons: {teleport_contacts}")
        if host.click_count != 0 or not all(row["completed"] for row in commands):
            raise RuntimeError("Source click or unfinished travel")
        if any(abs(row["actual_seconds"] - .8) > 1 / FPS + 1e-8 for row in commands):
            raise RuntimeError("Contact delayed a travel command")
        final_hashes = {control.objectName(): control_digest(control) for control in host.controls}
        final_geometry = {control.objectName(): [control.geometry().x(), control.geometry().y(),
                          control.width(), control.height()] for control in host.controls}
        if initial_hashes != final_hashes or initial_geometry != final_geometry:
            raise RuntimeError("Prepared source buttons did not return to their original appearance/geometry")
        if not any(abs(offset) > .1 for sample in samples
                   for pair in sample["source_offsets"].values() for offset in pair):
            raise RuntimeError("No actual PresentationHost displacement was captured")
        reader = imageio_ffmpeg.read_frames(str(partial), pix_fmt="rgb24")
        metadata = next(reader)
        decoded = sum(1 for _ in reader)
        if decoded != FPS * SECONDS or tuple(metadata["size"]) != (WIDTH, HEIGHT):
            raise RuntimeError(f"Full video decode mismatch: {metadata}, {decoded}")
        partial.replace(movie)
        source_files = [Path(__file__), Path(__file__).parents[1] / "robot_actor.py",
                        Path(__file__).parents[1] / "robot_interactions/engine.py",
                        Path(__file__).parents[1] / "robot_interactions/widgets.py"]
        report = {"video": str(movie), "sha256": digest(movie), "duration_seconds": SECONDS,
                  "fps": FPS, "decoded_frames": decoded, "decoded_size": list(metadata["size"]),
                  "capture_mode": "offscreen", "native_qualification": False, "audio": False,
                  "narration": None, "explicit_placements": 1, "base_scale": 1.6,
                  "character_scale": actor.character_scale,
                  "method": "Real QPushButton/PresentationHost/RobotActor; one advance_frame(1/30); Qt window.grab",
                  "source_hashes": {str(path): digest(path) for path in source_files},
                  "control_hashes": {"initial": initial_hashes, "final": final_hashes},
                  "original_sources_restored": True, "click_count": host.click_count,
                  "commands": commands, "contacts": contacts,
                  "brush_keys": sorted({row["obstacle"] for row in contacts if row["action"] == "brush"}),
                  "incoming_reactions": incoming, "teleport_intermediate_contacts": teleport_contacts,
                  "actor_records": actor.records, "samples": samples, "images": images}
        report_path = output / "local-contacts-preview.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        complete = True
        print(json.dumps({"video": str(movie), "report": str(report_path), "duration_seconds": SECONDS,
                          "decoded_frames": decoded, "images": images}, ensure_ascii=False))
        return report
    finally:
        actor.stop()
        for item in host.hosts:
            item.close()
        host.close()
        app.processEvents()
        if not complete and encoder.poll() is None:
            encoder.kill()
            encoder.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description="Render real local contacts in a short component video")
    parser.add_argument("output", nargs="?", type=Path, default=ARTIFACTS_ROOT / "local-contacts-preview")
    render(parser.parse_args().output.resolve())


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
