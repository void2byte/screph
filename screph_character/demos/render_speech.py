"""Deterministic 30 fps component preview of the real mouth curves and WAV.

This renders the character itself; it is not a recording of the Screph UI.
The live player/transport adapter is covered separately by test_lip_sync.py.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from screph_character.paths import ARTIFACTS_ROOT, NARRATION_ROOT
import subprocess

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import imageio_ffmpeg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QGraphicsScene

from screph_character.brand_robot import BrandRobot
from screph_character.lip_sync import SpeechTrack


def main():
    root = ARTIFACTS_ROOT
    root.mkdir(parents=True, exist_ok=True)
    clips = json.loads((NARRATION_ROOT/"manifest.json").read_text(encoding="utf-8"))["clips"]
    clip = next(iter(clips.values()))
    path = (NARRATION_ROOT/clip["file"]).resolve(strict=True)
    if not path.is_relative_to((NARRATION_ROOT).resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != clip["sha256"]:
        raise ValueError("Narration file integrity mismatch")
    track = SpeechTrack.from_wav(path)
    fps, lead, tail = 30, .35, .55
    count = math.ceil((lead + track.duration + tail) * fps)
    poses = [track.at(frame/fps - lead) for frame in range(count)]
    peak_frame = max(range(count), key=lambda index: poses[index].opening)
    app = QApplication([])
    scene = QGraphicsScene()
    robot = BrandRobot()
    scene.addItem(robot)
    width, height = 720, 480
    staging = root/"robot-speech.writing.mp4"
    output = root/"robot-speech.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo",
               "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
               "-framerate", str(fps), "-i", "pipe:0", "-itsoffset", str(lead),
               "-i", str(path), "-map", "0:v:0", "-map", "1:a:0",
               "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
               "-af", "apad", "-c:a", "aac", "-b:a", "160k", "-t", str(count/fps),
               "-movflags", "+faststart", str(staging)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for index, pose in enumerate(poses):
            robot.time = index/fps
            robot.mouth = pose
            robot.face_tilt = .5 * math.sin(robot.time * 1.3)
            canvas = QImage(width, height, QImage.Format.Format_RGB888)
            canvas.fill(QColor("#17232e"))
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            scene.render(painter, QRectF(60, 36, 600, 408), QRectF(-75, -128, 150, 102),
                         Qt.AspectRatioMode.KeepAspectRatio)
            painter.end()
            if index in (0, peak_frame):
                canvas.save(str(root/("speech-closed.png" if index == 0 else "speech-open.png")))
            process.stdin.write(bytes(canvas.constBits()))
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=60):
            raise RuntimeError(stderr)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    # Decode both streams before promoting the finished artifact.
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(staging),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                   check=True, capture_output=True, timeout=30,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    staging.replace(output)
    report = {"kind": "offline character component preview", "status": "passed",
              "video": str(output), "fps": fps, "frame_count": count, "duration": count/fps,
              "audio_offset": lead, "source_audio_sha256": clip["sha256"],
              "method": "Same SpeechTrack.at() and BrandRobot.paint(); video frame and audio share source time",
              "streams_decoded": ["video", "audio"], "phoneme_recognition": False,
              "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    (root/"speech-preview-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    scene.clear()
    app.quit()


if __name__ == "__main__":
    main()
