"""30 fps deterministic preview of the real Qt playground and motion controller.

This is a component render, not a live Screph window recording. Every frame
advances the same engine/poses as the interactive preview. No scripted poses.
"""
from __future__ import annotations

import hashlib
import json
import os
from screph_character.paths import ARTIFACTS_ROOT, NARRATION_ROOT
import subprocess

os.environ["QT_QPA_PLATFORM"] = "windows"

import imageio_ffmpeg
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette
from PySide6.QtWidgets import QApplication

from screph_character.demos.interaction_playground import InteractionArena


def main():
    root = ARTIFACTS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    snapshots = root/"interaction-frames"
    snapshots.mkdir(exist_ok=True)
    app = QApplication([])
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in ((QPalette.Window, "#17232e"), (QPalette.WindowText, "#edf3f6"),
                        (QPalette.Base, "#17232e"), (QPalette.Text, "#edf3f6"),
                        (QPalette.Button, "#293a48"), (QPalette.ButtonText, "#edf3f6"),
                        (QPalette.Highlight, "#70d7c1")):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    arena = InteractionArena()
    arena.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    arena.resize(920, 400)
    arena.timer.stop(); arena.actor.timer.stop(); arena.auto_walk = False
    arena.show(); app.processEvents()
    status = [""]
    arena.statusChanged.connect(lambda text: status.__setitem__(0, text))
    width, height, fps = 960, 570, 30
    expected = {"step":"step_over", "hop":"hop_over", "detour":"detour", "duck":"duck_under",
                "brake":"brake", "bump":"bump", "stumble":"stumble", "head":"head_bump",
                "blocked":"blocked", "edge":"edge_balance", "press":"yield"}
    staging, output = root/"robot-interactions.writing.mp4", root/"robot-interactions.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo",
               "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
               "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
               "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(staging)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    count, scenes = 0, []
    try:
        for number, (key, action) in enumerate(expected.items(), 1):
            arena.set_scene(key)
            first, saved = count, []
            for index in range(600):
                arena.advance_scene(1/fps)
                arena.actor.advance_frame(1/fps)
                canvas = QImage(width, height, QImage.Format.Format_RGB888)
                canvas.fill(QColor("#17232e"))
                painter = QPainter(canvas)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QColor("#aeb3b7")); painter.setFont(QFont("Segoe UI", 10))
                painter.drawText(24, 28, "SCREPH  /  РОБОТ В ИНТЕРФЕЙСЕ")
                painter.setPen(QColor("#edf3f6")); painter.setFont(QFont("Segoe UI", 18, QFont.Weight.DemiBold))
                painter.drawText(QRect(24, 39, width-48, 40), Qt.AlignmentFlag.AlignLeft, arena.scene_title(key))
                painter.setPen(QColor("#9fb1bf")); painter.setFont(QFont("Segoe UI", 10))
                painter.drawText(24, 101, "Размер × ⅓   •   Обычные кнопки и поля Qt   •   Автоматическая реакция")
                arena.render(painter, QPoint(20, 115))
                painter.setPen(QColor("#70d7c1"))
                painter.drawText(24, 548, status[0])
                painter.setPen(QColor("#9fb1bf"))
                painter.drawText(QRect(740, 529, 196, 28), Qt.AlignmentFlag.AlignRight, f"{number:02d} / {len(expected):02d}")
                painter.end()
                frame = arena.actor.motion_frame
                stage = "before" if index == 0 else "reaction" if frame.action == action and .3 <= frame.progress <= .7 else "after" if not arena.scene_running else None
                if stage is not None and stage not in saved:
                    canvas.save(str(snapshots/f"{key}-{stage}.png"))
                    saved.append(stage)
                process.stdin.write(bytes(canvas.constBits()))
                count += 1
                if not arena.scene_running:
                    break
            if arena.scene_running or action not in {event["action"] for event in arena.events}:
                raise RuntimeError(f"Scene did not complete its expected automatic action: {key}")
            scenes.append({"scene":key, "expected_action":action, "first_frame":first,
                           "last_frame":count-1, "events":list(arena.events), "frames":saved})
            print(f"Rendered {key}: {count-first} frames", flush=True)
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=60):
            raise RuntimeError(stderr)
    finally:
        if process.poll() is None:
            process.kill(); process.wait()
        arena.close()
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(staging), "-f", "null", "-"],
                   check=True, capture_output=True, timeout=30,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    staging.replace(output)
    report = {"kind":"deterministic Qt component render", "status":"passed",
              "video":str(output), "fps":fps, "frame_count":count, "duration":count/fps,
              "size_factor":arena.actor.SIZE_FACTOR, "preview_scale":arena.actor.robot.scale(),
              "method":"Real Qt widgets + WidgetWorld + MotionEngine + RobotActor.advance_frame",
              "scenes":scenes, "video_decoded":True, "audio":False,
              "sha256":hashlib.sha256(output.read_bytes()).hexdigest()}
    (root/"interaction-preview-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({key:value for key,value in report.items() if key != "scenes"}, ensure_ascii=False))
    app.quit()


if __name__ == "__main__":
    main()
