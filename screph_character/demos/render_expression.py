"""Deterministic component expression film: two actual actors at two sizes.

Explicit caller reactions illustrate the character API, not Screph operations.
Native repaint qualification is a separate live check.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
from PySide6.QtCore import QPointF, Qt, QCoreApplication
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from screph_character.demos.preview import configure_preview
from screph_character.demos.render_presentation import FPS, HEIGHT, WIDTH, digest
from screph_character.paths import ARTIFACTS_ROOT
from screph_character.presentation.host import PresentationHost
from screph_character.robot_actor import RobotActor


class ExpressionPlayground(QWidget):
    """Equal panels contain separately painted actors and functional sources."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Screph — выражение персонажа"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel(self.tr("Один компонент · два размера"), self)
        font = title.font()
        font.setPointSize(font.pointSize()+7)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)
        self.caption = QLabel(self.tr("Явные команды персонажу на компонентной площадке."), self)
        self.caption.setWordWrap(True)
        self.caption.setMinimumHeight(48)
        layout.addWidget(self.caption)
        row = QHBoxLayout()
        row.setSpacing(20)
        layout.addLayout(row, 1)
        self.stages, self.actors, self.sources, self.hosts = [], [], [], []
        self.click_counts = [0, 0]
        for index, scale in enumerate((1.0, 3.0)):
            panel = QFrame(self)
            panel.setFrameShape(QFrame.Shape.StyledPanel)
            column = QVBoxLayout(panel)
            label = QLabel(self.tr("Обычный размер · 1/3") if index == 0 else self.tr("Крупный размер · 1:1"), panel)
            column.addWidget(label)
            stage = QWidget(panel)
            stage.setAutoFillBackground(True)
            column.addWidget(stage, 1)
            source = QPushButton(self.tr("Кнопка A") if index == 0 else self.tr("Кнопка B"), stage)
            source.setObjectName("expressionSourceA" if index == 0 else "expressionSourceB")
            source.clicked.connect(lambda checked=False, slot=index: self._pressed(slot))
            host = PresentationHost(source, stage)
            actor = RobotActor(stage, base_scale=scale)
            actor.timer.stop()
            actor.set_facing("front")
            actor.show()
            self.stages.append(stage)
            self.actors.append(actor)
            self.sources.append(source)
            self.hosts.append(host)
            row.addWidget(panel, 1)
        layout.addWidget(QLabel(self.tr("Два настоящих персонажа; лицо рисуется отдельно в каждом размере."), self))

    def _pressed(self, slot):
        self.click_counts[slot] += 1

    def arrange(self):
        for stage, host, actor in zip(self.stages, self.hosts, self.actors):
            host.resize(host.sizeHint())
            host.move(round(stage.width()*.5-host.width()*.5), 70)
            actor.place(QPointF(stage.width()*.5, stage.height()*.65))
            actor.raise_()

    def closeEvent(self, event):
        for actor in self.actors:
            actor.stop()
        super().closeEvent(event)


def _rect(rect):
    return None if rect is None else [rect.x(), rect.y(), rect.width(), rect.height()]


def actor_telemetry(actor, stage):
    robot, expression, snapshot = actor.robot, actor.expression, actor.target_snapshot
    face = robot.expression
    item, session = actor.presentation.item, actor.presentation.session
    contacts = {}
    if robot.holding and item is not None:
        for side, x in (("l", item.rect.left()-6), ("r", item.rect.right()+6)):
            wrist = robot.mapToScene(robot.wrist(side))
            contact = robot.mapToScene(QPointF(x, item.rect.center().y()))
            contacts[side] = {"wrist": [wrist.x(), wrist.y()], "contact": [contact.x(), contact.y()],
                              "distance": math.hypot(wrist.x()-contact.x(), wrist.y()-contact.y())}
    return {
        "active_kind": expression.active_kind, "manual_emotion": expression.manual_emotion,
        "expression": asdict(face), "controller_frame": asdict(expression.frame),
        "mode": actor.mode, "state": actor.presentation.state,
        "base_scale": actor.character_scale, "scale": robot.scale(),
        "position": [robot.x(), robot.y()], "look": [robot.look.x(), robot.look.y()],
        "head_base": {"yaw": robot.head_yaw, "tilt": robot.face_tilt, "bob": 0.},
        "head_effective": {"yaw": max(-1., min(1., robot.head_yaw+face.head_yaw)),
                           "tilt": robot.face_tilt+face.head_tilt, "bob": face.head_bob},
        "arms": {key: robot.angles.get(key) for key in ("la", "lf", "ra", "rf")},
        "hands": dict(robot.hands), "palms": dict(robot.hand_angles),
        "holding": robot.holding, "contacts": contacts,
        "session_elapsed": session.elapsed if session else None,
        "viewer_glance": bool(session and actor.presentation.state == "hold" and .35 <= session.elapsed-2. < .95),
        "item_visible": bool(item and item.isVisible()),
        "target": {"identity": repr(snapshot.identity), "available": snapshot.available,
                   "point": [snapshot.point.x(), snapshot.point.y()] if snapshot.available else None,
                   "rect": _rect(snapshot.rect)},
        "bounds": _rect(robot.sceneBoundingRect()), "stage_size": [stage.width(), stage.height()],
    }


def render(output_directory: Path, *, offscreen=False):
    """Create one exclusive recording directory; preserve partial video on error."""
    output_directory.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    window, process = None, None
    frames, samples, commands, cropped = [], [], [], []
    scene, simulation_time = "initial", 0.
    previous_image = previous_state = None
    blink_seen, blink_neighbour = set(), False
    partial = output_directory / "robot-expression.partial.mp4"
    output = output_directory / "robot-expression.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def save(image, state, name):
        path = output_directory / f"expression-{name}.png"
        if not image.save(str(path)):
            raise RuntimeError(f"Cannot save {path}")
        samples.append({"name": name, "image": str(path), "sha256": digest(path), **state})

    def capture(*, advance=True, sample=None):
        nonlocal simulation_time, previous_image, previous_state, blink_neighbour
        if len(frames) >= 24*FPS:
            raise RuntimeError("Expression recording exceeded twenty-four seconds")
        if advance:
            for actor in window.actors:
                actor.advance_frame(1/FPS)
            simulation_time += 1/FPS
        app.processEvents()
        state = {"frame": len(frames), "time": len(frames)/FPS, "simulation_time": simulation_time,
                 "scene": scene, "caption": window.caption.text(), "click_counts": list(window.click_counts),
                 "sources_visible": [source.isVisible() for source in window.sources],
                 "actors": [actor_telemetry(actor, stage) for actor, stage in zip(window.actors, window.stages)]}
        frames.append(state)
        for index, entry in enumerate(state["actors"]):
            x, y, width, height = entry["bounds"]
            sw, sh = entry["stage_size"]
            if x < 0 or y < 0 or x+width > sw or y+height > sh:
                cropped.append({"frame": state["frame"], "actor": index})
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
        if (window.width(), window.height()) != (WIDTH, HEIGHT):
            raise RuntimeError("Unexpected client size")
        if (image.width(), image.height()) != (WIDTH, HEIGHT):
            image = image.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        # QImage.scaled retains native DPR. Normalize before any further painting.
        image.setDevicePixelRatio(1.)
        if sample:
            save(image, state, sample)
        blink = state["actors"][1]["expression"]["blink"]
        if blink_neighbour:
            save(image, state, "blink-closed-next")
            blink_neighbour = False
        if .25 < blink < .85 and "intermediate" not in blink_seen:
            blink_seen.add("intermediate")
            save(image, state, "blink-intermediate")
        if blink > .99 and "closed" not in blink_seen:
            blink_seen.add("closed")
            if previous_image is not None:
                save(previous_image, previous_state, "blink-closed-previous")
            save(image, state, "blink-closed")
            blink_neighbour = True
        if blink < .01 and "closed" in blink_seen and "open" not in blink_seen:
            blink_seen.add("open")
            save(image, state, "blink-open")
        previous_image, previous_state = image, state
        process.stdin.write(bytes(image.constBits()))
        return state

    def hold(seconds, *, key=None):
        for step in range(round(seconds*FPS)):
            capture(sample=f"{key}-{step+1}" if key and step in {0, 2, 4, 9, 10, 11, 14, 29, round(seconds*FPS)-1} else None)

    def issue(name, callback):
        before = capture(advance=False, sample=f"{name}-before")
        results = [callback(index, actor) for index, actor in enumerate(window.actors)]
        if name == "present-source" and not all(value is True for value in results):
            raise RuntimeError(f"Presentation command rejected: {results}")
        if ("react-" in name or name.startswith("replacement-")) and any(value is None for value in results):
            raise RuntimeError(f"Reaction command rejected: {name}")
        if name == "owner-cancel" and not all(value is True for value in results):
            raise RuntimeError(f"Owner cancellation rejected: {results}")
        if name == "stale-cancel" and not all(value is False for value in results):
            raise RuntimeError(f"Stale cancellation changed ownership: {results}")
        after = capture(advance=False, sample=f"{name}-command")
        commands.append({"command": name, "simulation_time": simulation_time,
                         "before_frame": before["frame"], "after_frame": after["frame"],
                         "results": [value if value is None or isinstance(value, (bool, str, int, float)) else "reaction-token" for value in results],
                         "active_kind_before": [entry["active_kind"] for entry in before["actors"]],
                         "active_kind_after": [entry["active_kind"] for entry in after["actors"]]})
        return results

    try:
        window = ExpressionPlayground()
        window.resize(WIDTH, HEIGHT)
        window.show()
        app.processEvents()
        window.arrange()
        process = subprocess.Popen([
            ffmpeg, "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0", "-an",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(partial),
        ], stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
        capture(advance=False, sample="initial")
        hold(.5)
        # The first outcome silhouettes receive no outcome-name captions.
        scene = "idle-success"
        issue("react-success", lambda index, actor: actor.react("success"))
        hold(1.75, key="success")
        scene = "idle-error"
        issue("react-error", lambda index, actor: actor.react("error"))
        hold(2., key="error")
        scene = "idle-waiting"
        waiting = issue("react-waiting", lambda index, actor: actor.react("waiting"))
        hold(3., key="waiting")
        scene = "owner-cancel"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Владелец снимает свою длительную реакцию."))
        issue("owner-cancel", lambda index, actor: actor.cancel_reaction(waiting[index]))
        hold(.35, key="owner-cancel")
        stale = issue("replacement-waiting", lambda index, actor: actor.react("waiting"))
        hold(.3)
        scene = "stale-token"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Новая явная команда; отмена старого владельца её не снимает."))
        issue("replacement-success", lambda index, actor: actor.react("success"))
        issue("stale-cancel", lambda index, actor: actor.cancel_reaction(stale[index]))
        hold(1.8, key="replacement")
        scene = "manual-face"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Короткое ручное выражение плавно меняет форму лица."))
        issue("manual-surprised", lambda index, actor: actor.emotion("surprised", seconds=.8))
        hold(1.1, key="manual")
        issue("clear-manual", lambda index, actor: actor.clear_emotion())
        scene = "held-item"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Удерживая копию кнопки, персонаж сохраняет оба контакта рук."))
        issue("present-source", lambda index, actor: actor.present_widget(window.sources[index], hold=4.3, scale=1.))
        hold(2.35, key="presentation-entry")
        scene = "held-success"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Явная реакция во время короткого взгляда на зрителя. Руки удерживают элемент."))
        issue("held-react-success", lambda index, actor: actor.react("success"))
        hold(.5, key="held-success")
        scene = "held-error"
        issue("held-react-error", lambda index, actor: actor.react("error"))
        hold(2., key="held-error")
        scene = "presentation-return"
        for _ in range(5*FPS):
            if not any(actor.presentation.busy for actor in window.actors):
                break
            capture()
        else:
            raise RuntimeError("Presentation did not finish")
        scene = "source-input"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Настоящие кнопки A и B принимают нажатия. Нажатие не запускает реакцию."))
        for source in window.sources:
            QTest.mouseClick(source, Qt.MouseButton.LeftButton)
        capture(sample="source-input")
        hold(.8)
        scene = "cleanup"
        window.caption.setText(QCoreApplication.translate("ExpressionPlayground", "Завершение: временные элементы и владельцы реакций освобождены."))
        for actor in window.actors:
            actor.stop()
        capture(advance=False, sample="cleanup")
        while len(frames) < 24*FPS:
            capture(advance=False)
        process.stdin.close()
        process.stdin = None  # communicate must not flush the closed input pipe.
        _, errors = process.communicate(timeout=45)
        if process.returncode:
            raise RuntimeError(errors.decode("utf-8", errors="replace"))
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        if window is not None:
            window.close()
            app.processEvents()

    decoded = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(partial), "-map", "0:v:0",
                              "-f", "hash", "-hash", "sha256", "-"],
                             check=True, capture_output=True, timeout=45, creationflags=flags)
    if cropped:
        raise RuntimeError(f"Character crossed a panel boundary: {cropped}")
    if frames[-1]["click_counts"] != [1, 1] or not all(frames[-1]["sources_visible"]):
        raise RuntimeError("Source input was not preserved")
    if any(entry["active_kind"] or entry["manual_emotion"] or entry["holding"] or
           entry["target"]["available"] or entry["item_visible"] for entry in frames[-1]["actors"]):
        raise RuntimeError("Final cleanup retained transient ownership")
    held_contacts = [contact["distance"] for state in frames for actor in state["actors"]
                     if actor["state"] == "hold" for contact in actor["contacts"].values()]
    for actor_index in range(2):
        for held_scene in ("held-success", "held-error"):
            states = [state["actors"][actor_index] for state in frames if state["scene"] == held_scene]
            if not states or any(state["state"] != "hold" or not state["holding"] or
                                 set(state["contacts"]) != {"l", "r"} for state in states):
                raise RuntimeError(f"Missing complete held-item contacts: {actor_index}, {held_scene}")
            if any(state["expression"]["gesture_weight"] != 0. for state in states):
                raise RuntimeError(f"Reaction replaced held arm ownership: {actor_index}, {held_scene}")
    if not held_contacts or max(held_contacts) >= .05:
        raise RuntimeError(f"Held contact error exceeds tolerance: {max(held_contacts, default=None)}")
    partial.replace(output)
    evidence = []
    for number, command in enumerate(commands):
        if "react-" not in command["command"] and command["command"] != "replacement-success":
            continue
        baseline = frames[command["before_frame"]]["actors"][1]
        end = next((later["before_frame"] for later in commands[number+1:]
                    if later["command"] != "stale-cancel"), len(frames))
        # A later presentation return moves arms for another reason. Only this
        # reaction scene can substantiate its face/head/arm onset.
        reaction_scene = frames[command["after_frame"]]["scene"]
        segment = [state for state in frames[command["after_frame"]+1:end]
                   if state["scene"] == reaction_scene]
        def onset(field, keys):
            state = next((state for state in segment if any(abs(state["actors"][1][field][key]-baseline[field][key]) > 1e-6 for key in keys)), None)
            return None if state is None else {"frame": state["frame"], "seconds_after_command": state["simulation_time"]-command["simulation_time"]}
        finished = next((state for state in segment if state["actors"][1]["active_kind"] is None), None)
        evidence.append({"command": command["command"], "face_onset": onset("expression", ("eye_scale", "eye_open", "smile", "mouth_width")),
                         "head_onset": onset("expression", ("head_bob", "head_yaw", "head_tilt")),
                         "arms_onset": onset("arms", ("la", "lf", "ra", "rf")),
                         "finished_after_command": None if finished is None else finished["simulation_time"]-command["simulation_time"]})
    root = Path(__file__).resolve().parents[1]
    sources = [Path(__file__).resolve(), root / "expression.py", root / "robot_actor.py", root / "brand_robot.py",
               root / "attention.py", root / "presentation/session.py", root / "presentation/targets.py", root / "demos/preview.py"]
    report = {"kind": "deterministic Qt component expression render", "status": "passed",
              "capture_mode": "offscreen" if offscreen else "native-window", "native_live_verified": False,
              "video": str(output), "sha256": digest(output), "video_decoded": True,
              "decoded_video_hash": decoded.stdout.decode().strip(), "fps": FPS, "frame_count": len(frames),
              "duration": len(frames)/FPS, "simulation_duration": simulation_time, "width": WIDTH, "height": HEIGHT,
              "audio": False, "cropped_frames": cropped, "method": "Synchronized explicit public commands; two actual actor paints; window.grab; no face inset",
              "source_hashes": {str(path): digest(path) for path in sources}, "commands": commands,
              "lead_finish_evidence": evidence, "stale_cancel_evidence": [command for command in commands if command["command"] == "stale-cancel"],
              "maximum_held_contact_error": max(held_contacts),
              "expression_extrema": [{"head_bob": max(abs(state["actors"][index]["expression"]["head_bob"]) for state in frames),
                  "head_yaw": max(abs(state["actors"][index]["expression"]["head_yaw"]) for state in frames),
                  "head_tilt_min": min(state["actors"][index]["expression"]["head_tilt"] for state in frames),
                  "held_gesture_weight_max": max((state["actors"][index]["expression"]["gesture_weight"]
                      for state in frames if state["actors"][index]["holding"]), default=0.)}
                  for index in range(2)],
              "visual_readability_verified": False, "samples": samples, "telemetry": frames}
    report_path = output_directory / "expression-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"video": str(output), "report": str(report_path), "duration": len(frames)/FPS}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Record deterministic character expressions")
    parser.add_argument("--output-directory", type=Path, default=ARTIFACTS_ROOT / "expression-render")
    parser.add_argument("--offscreen", action="store_true", help="Qt offscreen capture; does not qualify native live repaint")
    arguments = parser.parse_args()
    if arguments.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    render(arguments.output_directory.resolve(), offscreen=arguments.offscreen)


if __name__ == "__main__":
    main()
