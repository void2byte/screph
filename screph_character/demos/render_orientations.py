"""Close-up preview of the actual actor: profiles, gait and independent gaze."""
import hashlib
import json
import os
from screph_character.paths import ARTIFACTS_ROOT, NARRATION_ROOT
import subprocess

os.environ["QT_QPA_PLATFORM"] = "windows"

import imageio_ffmpeg
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from screph_character.demos.preview import configure_preview
from screph_character.robot_actor import RobotActor


def main():
    root = ARTIFACTS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([]); configure_preview(app)
    host = QWidget(); host.resize(960, 460)
    host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    host.setAutoFillBackground(True)
    actor = RobotActor(host, base_scale=3.9)  # Explicit close-up; playground scale is unchanged.
    actor.timer.stop()
    host.show(); actor.show(); app.processEvents()
    actor.place(QPointF(280, 300))
    fps, count, width, height = 30, 450, 960, 600
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output = root/"robot-orientations.mp4"
    staging = root/"robot-orientations.writing.mp4"
    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo",
               "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
               "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
               "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(staging)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    actions = {0:("front", "Анфас · приветствие"), 60:("right", "Профиль вправо · ходьба"),
               135:("shoulder", "Корпус вправо · взгляд на пользователя"),
               210:("left", "Профиль влево · зеркальная боковая грань"),
               285:("shoulder", "Корпус влево · взгляд через плечо"),
               360:("front", "Возвращение анфас · приветствие")}
    captures = {36:"front", 108:"right", 184:"shoulder-right", 259:"left", 335:"shoulder-left", 413:"front-wave"}
    samples, label = [], ""
    try:
        for index in range(count):
            if index in actions:
                view, label = actions[index]
                actor.set_facing(view)
                if index in (0, 360):
                    actor.wave(seconds=3)
                elif index in (60, 210):
                    actor.walk_feet_to(QPointF(680 if index == 60 else 280, 430), speed=80)
            actor.advance_frame(1/fps)
            canvas = QImage(width, height, QImage.Format.Format_RGB888)
            canvas.fill(QColor("#17232e"))
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor("#aeb3b7")); painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(28, 30, "SCREPH  /  КРУПНЫЙ ПЛАН ПЕРСОНАЖА")
            painter.setPen(QColor("#edf3f6")); painter.setFont(QFont("Segoe UI", 19, QFont.Weight.DemiBold))
            painter.drawText(28, 72, label)
            host.render(painter, QPoint(0, 100))
            painter.setPen(QPen(QColor("#49606c"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(35, 530, 925, 530)
            painter.setPen(QColor("#9fb1bf")); painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(28, 580, "Голова и корпус поворачиваются независимо. Масштаб в площадке сохранён: × ⅓.")
            painter.end()
            if index in captures:
                name = "orientation-"+captures[index]+".png"
                canvas.save(str(root/name))
                samples.append({"frame":index, "image":name, "body_yaw":actor.robot.body_yaw,
                                "head_yaw":actor.robot.head_yaw, "mode":actor.mode,
                                "action":actor.motion.frame.action})
            process.stdin.write(bytes(canvas.constBits()))
        process.stdin.close()
        errors = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=60):
            raise RuntimeError(errors)
    finally:
        if process.poll() is None:
            process.kill(); process.wait()
        actor.stop(); host.close()
    subprocess.run([ffmpeg,"-nostdin","-v","error","-i",str(staging),"-f","null","-"],
                   check=True,capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    staging.replace(output)
    report = {"kind":"deterministic actor close-up", "status":"passed", "fps":fps,
              "frame_count":count, "duration":count/fps, "video":str(output),
              "samples":samples,"video_decoded":True,"audio":False,
              "sha256":hashlib.sha256(output.read_bytes()).hexdigest()}
    (root/"orientation-preview-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({key:value for key,value in report.items() if key != "samples"},ensure_ascii=False))
    app.quit()


if __name__ == "__main__":
    main()
