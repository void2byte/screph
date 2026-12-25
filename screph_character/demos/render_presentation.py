"""Record the real presentation fixture through fixed-step component APIs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from screph_character.demos.presentation_playground import PresentationPlayground
from screph_character.demos.preview import configure_preview
from screph_character.paths import ARTIFACTS_ROOT

FPS = 30
WIDTH, HEIGHT = 1280, 800


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def geometry(widget, stage):
    point = widget.mapTo(stage, QPoint())
    return [point.x(), point.y(), widget.width(), widget.height()]


def record(window, index, scene):
    actor = window.actor
    bounds = actor.robot.sceneBoundingRect()
    return {
        "frame": index, "time": round(index / FPS, 6), "scene": scene,
        "state": actor.presentation.state, "busy": actor.presentation.busy,
        "scale": actor.robot.scale(), "zoom": actor.presentation.zoom,
        "last_reason": actor.presentation.last_reason,
        "position": [actor.robot.x(), actor.robot.y()],
        "robot_bounds": [bounds.x(), bounds.y(), bounds.width(), bounds.height()],
        "stage_size": [window.stage.width(), window.stage.height()],
        "button_geometry": geometry(window.button, window.stage),
        "button_host_geometry": geometry(window.button_host, window.stage),
        "field_geometry": geometry(window.field, window.stage),
        "field_host_geometry": geometry(window.field_host, window.stage),
        "field_value": window.field.text(), "click_count": window.click_count,
        "button_visible": window.button.isVisible(), "field_visible": window.field.isVisible(),
        "field_has_focus": window.field.hasFocus(),
    }


def render(output_directory: Path):
    output_directory.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    window = PresentationPlayground()
    window.resize(WIDTH, HEIGHT)
    # The real fixture is shown normally; only its client area is captured.
    window.actor.timer.stop()
    window.show()
    app.processEvents()
    window.place_actor()
    window.field.setFocus()
    output = output_directory / "robot-presentation.mp4"
    partial = output_directory / "robot-presentation.partial.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    command = [
        ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo",
        "-pixel_format", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}",
        "-framerate", str(FPS), "-i", "pipe:0", "-an", "-c:v", "libx264",
        "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(partial),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    telemetry, samples, actions, captured, cropped = [], [], [], set(), []
    scene = "initial"

    def capture(*, advance=True, sample=None):
        if advance:
            window.actor.advance_frame(1 / FPS)
        app.processEvents()
        state = record(window, len(telemetry), scene)
        telemetry.append(state)
        x, y, width, height = state["robot_bounds"]
        stage_width, stage_height = state["stage_size"]
        if x < 0 or y < 0 or x + width > stage_width or y + height > stage_height:
            cropped.append(state["frame"])
        frame = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
        if (window.width(), window.height()) != (WIDTH, HEIGHT):
            raise RuntimeError(f"Unexpected client size: {window.width()}x{window.height()}")
        if (frame.width(), frame.height()) != (WIDTH, HEIGHT):
            frame = frame.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        key = sample or f"{scene}-{state['state']}"
        if key not in captured:
            path = output_directory / f"presentation-{key}.png"
            if not frame.save(str(path)):
                raise RuntimeError(f"Cannot save {path}")
            samples.append({**state, "image": str(path), "sha256": digest(path)})
            captured.add(key)
        # WIDTH * RGB is divisible by four, so Qt has no scanline padding.
        process.stdin.write(bytes(frame.constBits()))
        return state

    def hold(seconds):
        for _ in range(round(seconds * FPS)):
            capture()

    try:
        capture(advance=False, sample="initial")
        hold(.8)
        for key, action in (
            ("push-button", window.run_push),
            ("show-button", window.run_button),
            ("show-field", window.run_field),
            ("approach-viewer", window.run_depth),
        ):
            scene = key
            first_frame = len(telemetry)
            if not action():
                raise RuntimeError(f"Presentation rejected: {key}: {window.actor.presentation.last_reason}")
            for _ in range(FPS * 18):
                capture()
                if not window.actor.presentation.busy:
                    break
            else:
                raise RuntimeError(f"Presentation did not finish: {key}")
            capture(sample=f"{key}-completed")
            actions.append({"action": key, "first_frame": first_frame, "last_frame": len(telemetry) - 1})
            hold(.65)

        # Editing and activating the original controls proves they survived.
        scene = "source-controls"
        previous = window.click_count
        QTest.mouseClick(window.button, Qt.MouseButton.LeftButton)
        QTest.mouseClick(window.field, Qt.MouseButton.LeftButton)
        window.field.selectAll()
        QTest.keyClicks(window.field, "Screph live field")
        if window.click_count != previous + 1 or not window.field.isVisible():
            raise RuntimeError("Original source controls were not preserved")
        capture(sample="source-controls-after")
        hold(.8)

        # Cancellation uses the same public route as the interactive button.
        scene = "cancel"
        if not window.run_button():
            raise RuntimeError("Cancellation fixture rejected")
        hold(2.4)
        capture(sample="cancel-before")
        QTest.mouseClick(window.cancel_action, Qt.MouseButton.LeftButton)
        for _ in range(FPS * 8):
            capture()
            if not window.actor.presentation.busy:
                break
        else:
            raise RuntimeError("Cancelled presentation did not settle")
        capture(sample="cancel-completed")
        hold(.6)
        process.stdin.close()
        errors = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=60):
            raise RuntimeError(errors)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        window.close()
        app.processEvents()

    subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(partial), "-f", "null", "-"],
        check=True, capture_output=True, timeout=45, creationflags=flags,
    )
    if cropped:
        raise RuntimeError(f"Character crossed the stage boundary in frames: {cropped}")
    partial.replace(output)
    report = {
        "kind": "deterministic Qt component render", "status": "passed",
        "video": str(output), "sha256": digest(output), "fps": FPS,
        "frame_count": len(telemetry), "duration": len(telemetry) / FPS,
        "width": WIDTH, "height": HEIGHT, "audio": False, "video_decoded": True,
        "cropped_frames": cropped,
        "method": "Public fixture actions and RobotActor.advance_frame(1/30); actual window.grab()",
        "actions": actions, "samples": samples, "telemetry": telemetry,
    }
    report_path = output_directory / "presentation-preview-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"video": str(output), "report": str(report_path), "frame_count": len(telemetry)}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Render the character presentation component")
    parser.add_argument("--output-directory", type=Path, default=ARTIFACTS_ROOT)
    arguments = parser.parse_args()
    render(arguments.output_directory.resolve())


if __name__ == "__main__":
    main()
