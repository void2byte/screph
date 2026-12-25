"""Short, fixed-step recovery recording; never overwrites the original movie."""
from __future__ import annotations

import argparse
from collections import deque
import json
import math
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import Qt, QCoreApplication
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from screph_character.demos.presentation_playground import PresentationPlayground
from screph_character.demos.preview import configure_preview
from screph_character.demos.render_presentation import FPS, HEIGHT, WIDTH, digest, record
from screph_character.paths import ARTIFACTS_ROOT


def telemetry(window, index, scene, simulation_time):
    state = record(window, index, scene)
    robot, controller = window.actor.robot, window.actor.presentation
    item = controller.item
    transform = robot.transform()
    palm_angles = {}
    for side in ("l", "r"):
        _, elbow, wrist = robot._arm_points(side)
        natural = math.degrees(math.atan2(wrist.y()-elbow.y(), wrist.x()-elbow.x()))
        palm_angles[side] = robot.hand_angles.get(side, natural) % 360
    state.update(
        simulation_time=round(simulation_time, 6),
        angles=dict(robot.angles), hands=dict(robot.hands),
        hand_angles=dict(robot.hand_angles), body_yaw=robot.body_yaw,
        palm_angles=palm_angles,
        head_yaw=robot.head_yaw, face_tilt=robot.face_tilt,
        transform=[transform.m11(), transform.m12(), transform.m21(), transform.m22(),
                   transform.dx(), transform.dy()],
        thrust=robot.thrust, jet_vector=[robot.jet_vector.x(), robot.jet_vector.y()],
        holding=robot.holding, hand_overlay_visible=controller.hands.isVisible(),
        contact_active=bool(robot.holding and item is not None and item.isVisible()),
        item_exists=item is not None, item_visible=item is not None and item.isVisible(),
        item_identity=id(item) if item is not None else None,
        item_rect=([item.rect.x(), item.rect.y(), item.rect.width(), item.rect.height()]
                   if item is not None else None),
        session_elapsed=(controller.session.elapsed if controller.session is not None else None),
        hold=(controller.session.hold if controller.session is not None else None),
        caption=window.caption.text(),
    )
    return state


def assert_continuity(before, after):
    """A command may change ownership, but not its already displayed pose."""
    for key in ("position", "scale", "angles", "body_yaw", "head_yaw", "face_tilt", "transform"):
        if before[key] != after[key]:
            raise RuntimeError(f"Command changed visible {key}: {before[key]} -> {after[key]}")
    for side in ("l", "r"):
        delta = (after["palm_angles"][side]-before["palm_angles"][side]+180) % 360-180
        if abs(delta) > 1e-7:
            raise RuntimeError(f"Command rotated palm {side}: {delta} degrees")


def render(output_directory: Path, *, offscreen=False):
    output_directory.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    window = PresentationPlayground()
    window.resize(WIDTH, HEIGHT)
    window.actor.timer.stop()
    window.show()
    app.processEvents()
    window.place_actor()
    window.push_action.setFocus()
    output = output_directory / "robot-presentation-recovery.mp4"
    partial = output_directory / "robot-presentation-recovery.partial.mp4"
    report_path = output_directory / "presentation-recovery-report.json"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    process = subprocess.Popen([
        ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0", "-an",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(partial),
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    frames, samples, commands, cropped = [], [], [], []
    recent = deque(maxlen=2)
    scene, simulation_time = "initial", 0.0

    def save_sample(state, image, name):
        path = output_directory / f"recovery-{name}.png"
        if not image.save(str(path)):
            raise RuntimeError(f"Cannot save {path}")
        samples.append({**state, "image": str(path), "sha256": digest(path)})

    def capture(*, advance=True, sample=None):
        nonlocal simulation_time
        if len(frames) >= 30 * FPS:
            raise RuntimeError("Recording exceeded the thirty-second safety limit")
        if advance:
            window.actor.advance_frame(1 / FPS)
            simulation_time += 1 / FPS
        app.processEvents()
        state = telemetry(window, len(frames), scene, simulation_time)
        frames.append(state)
        x, y, width, height = state["robot_bounds"]
        sw, sh = state["stage_size"]
        if x < 0 or y < 0 or x + width > sw or y + height > sh:
            cropped.append(state["frame"])
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
        if (image.width(), image.height()) != (WIDTH, HEIGHT):
            image = image.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        if sample:
            save_sample(state, image, sample)
        recent.append((state, image.copy()))
        process.stdin.write(bytes(image.constBits()))
        return state

    def hold(seconds):
        for _ in range(round(seconds * FPS)):
            capture()

    def until_state(target):
        for _ in range(5 * FPS):
            if window.actor.presentation.state == target:
                return
            capture()
        raise RuntimeError(f"Did not reach {target}")

    def settle(reason):
        for _ in range(2 * FPS):
            if not window.actor.presentation.busy:
                break
            capture()
        else:
            raise RuntimeError("Recovery exceeded two seconds")
        state = capture(advance=False, sample=f"{scene}-settled")
        if (state["state"] != "idle" or state["last_reason"] != reason or state["item_exists"]
                or state["holding"] or state["hand_overlay_visible"]
                or not math.isclose(state["scale"], window.actor.character_scale)):
            raise RuntimeError(f"Recovery did not release ownership: {state}")
        hold(.2)

    def issue(name, callback):
        for offset, (state, image) in enumerate(tuple(recent), start=-len(recent)):
            save_sample(state, image, f"{name}-neighbor-{offset}")
        before = capture(advance=False, sample=f"{name}-before")
        result = callback()
        if result is False:
            raise RuntimeError(f"Command rejected: {name}")
        after = capture(advance=False, sample=f"{name}-after-command")
        assert_continuity(before, after)
        commands.append({"command": name, "simulation_time": simulation_time,
                         "before_frame": before["frame"], "after_frame": after["frame"]})
        for index in range(1, 4):
            capture(sample=f"{name}-moving-{index}")

    try:
        window.title.setText(QCoreApplication.translate("PresentationPlayground", "Плавное завершение показа"))
        capture(advance=False, sample="initial")
        for phase, seconds, caption in (
            ("approach", .3, QCoreApplication.translate("PresentationPlayground", "Отмена во время подхода: движение продолжается плавно.")),
            ("forward", .3, QCoreApplication.translate("PresentationPlayground", "Отмена во время увеличения: масштаб возвращается постепенно.")),
            ("hold", .2, QCoreApplication.translate("PresentationPlayground", "Отмена удержания: персонаж отпускает элемент и отлетает.")),
            ("back", .3, QCoreApplication.translate("PresentationPlayground", "Отмена возврата: персонаж завершает движение без скачка.")),
        ):
            scene = f"cancel-{phase}"
            window.caption.setText(caption)
            if not window.actor.present_widget(window.button, hold=.5, scale=2.0):
                raise RuntimeError(f"Could not start {scene}")
            until_state(phase)
            hold(seconds)
            issue(scene, window.actor.cancel_presentation)
            if window.actor.presentation.state != "recover":
                raise RuntimeError("Ordinary cancellation must enter recover")
            settle("cancelled")

        scene = "replace-mid-recovery"
        window.caption.setText(QCoreApplication.translate("PresentationPlayground", "Новая команда во время восстановления начинается из текущей позы."))
        if not window.actor.present_widget(window.button, hold=.5, scale=2.0):
            raise RuntimeError("Could not start replacement fixture")
        until_state("hold")
        issue("replacement-cancel", window.actor.cancel_presentation)
        hold(.1)
        if window.actor.presentation.state != "recover":
            raise RuntimeError("Replacement must interrupt an active recovery")
        issue("replacement-field", lambda: window.actor.present_widget(window.field, hold=.5, scale=2.0))
        # Completion of the replacement proves no old recovery callback owns the pose.
        for _ in range(7 * FPS):
            if not window.actor.presentation.busy:
                break
            capture()
        else:
            raise RuntimeError("Replacement did not complete")
        settle("completed")

        scene = "replace-during-forward"
        window.caption.setText(QCoreApplication.translate("PresentationPlayground", "Замена во время переноса: новая цель продолжает текущую траекторию."))
        if not window.actor.present_widget(window.button, hold=.3, scale=2.0):
            raise RuntimeError("Could not start forward replacement fixture")
        until_state("forward")
        hold(.3)
        old_item = window.actor.presentation.item
        issue("forward-replacement-field", lambda: window.actor.present_widget(window.field, hold=.3, scale=2.0))
        if (old_item is not None and isValid(old_item)
                and (old_item.isVisible() or old_item.scene() is not None)):
            raise RuntimeError("Old held item survived replacement")
        for _ in range(7 * FPS):
            if not window.actor.presentation.busy:
                break
            capture()
        else:
            raise RuntimeError("Forward replacement did not complete")
        settle("completed")
        final = frames[-1]
        if not final["button_visible"] or not final["field_visible"]:
            raise RuntimeError("Original controls were hidden")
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

    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(partial), "-f", "null", "-"],
                   check=True, capture_output=True, timeout=45, creationflags=flags)
    if cropped:
        raise RuntimeError(f"Character crossed stage boundary in frames: {cropped}")
    partial.replace(output)
    report = {
        "kind": "deterministic Qt component recovery render", "status": "passed",
        "capture_mode": "offscreen" if offscreen else "native-window",
        "native_live_verified": False, "video": str(output), "sha256": digest(output),
        "fps": FPS, "frame_count": len(frames), "duration": len(frames) / FPS,
        "simulation_duration": simulation_time, "width": WIDTH, "height": HEIGHT,
        "audio": False, "video_decoded": True, "cropped_frames": cropped,
        "method": "Public actor commands; one RobotActor.advance_frame(1/30); window.grab()",
        "commands": commands, "samples": samples, "telemetry": frames,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"video": str(output), "report": str(report_path),
                      "frame_count": len(frames), "duration": len(frames) / FPS}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Record cancellation and replacement recovery")
    parser.add_argument("--output-directory", type=Path, default=ARTIFACTS_ROOT)
    parser.add_argument("--offscreen", action="store_true",
                        help="Capture with Qt offscreen; does not qualify native live repaint")
    arguments = parser.parse_args()
    if arguments.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    render(arguments.output_directory.resolve(), offscreen=arguments.offscreen)


if __name__ == "__main__":
    main()
