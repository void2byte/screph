"""Fixed-step film of real approach commands and actual QWidget geometry.

This is a component fixture, with one actor at a selected size. Rendering is explicit;
importing this module creates neither a QApplication nor a window.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
import json
import math
import os
from pathlib import Path
import subprocess
import traceback

import imageio_ffmpeg
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QCoreApplication
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from screph_character.demos.preview import configure_preview
from screph_character.demos.render_presentation import FPS, HEIGHT, WIDTH, digest
from screph_character.paths import ARTIFACTS_ROOT
from screph_character.robot_actor import RobotActor


DURATION = 24


class ApproachPlayground(QWidget):
    """Captions live outside the world; only the real scene controls are solids."""

    def __init__(self, *, base_scale=1):
        super().__init__()
        if base_scale not in {1, 3}:
            raise ValueError("Approach film base scale must be 1 or 3")
        self.base_scale = base_scale
        self.setWindowTitle(self.tr("Screph — подойти и указать"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel(self.tr("Подойти к элементу и указать на него"), self)
        font = title.font()
        font.setPointSize(font.pointSize()+7)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)
        self.caption = QLabel(self.tr("Один персонаж обычного размера среди настоящих элементов Qt.")
                              if base_scale == 1 else
                              self.tr("Один персонаж полного размера среди настоящих элементов Qt."), self)
        self.caption.setWordWrap(True)
        self.caption.setFixedHeight(54)
        layout.addWidget(self.caption)
        self.status = QLabel(self.tr("Персонаж готов к команде."), self)
        self.status.setFixedHeight(32)
        layout.addWidget(self.status)
        self.stage = QFrame(self)
        self.stage.setFrameShape(QFrame.Shape.StyledPanel)
        self.stage.setAutoFillBackground(True)
        layout.addWidget(self.stage, 1)
        layout.addWidget(QLabel(self.tr("Компонентная площадка · обычный размер 1/3 · скорость фильма 1× · без звука")
                                if base_scale == 1 else
                                self.tr("Компонентная площадка · полный размер 1:1 · скорость фильма 1× · без звука"), self))
        self.primary = self._button(self.tr("Сохранить настройки"), "approachPrimary", (660, 170, 180, 40))
        self.primary_label = self._label(self.tr("Сохранение\nтекущих настроек"), "approachPrimaryLabel", (400, 132, 240, 104))
        self.secondary = self._button(self.tr("Открыть папку"), "approachSecondary", (480, 330, 180, 40))
        self.secondary_label = self._label(self.tr("Папка\nсохранённых файлов"), "approachSecondaryLabel", (220, 292, 240, 104))
        self.blocked = self._button(self.tr("Проверить доступ"), "approachBlocked", (200, 460, 130, 40))
        self.blocked_left = self._label(self.tr("Параметры\nподключения"), "approachBlockedLeft", (80, 430, 110, 100))
        self.blocked_right = self._label(self.tr("Состояние\nслужбы"), "approachBlockedRight", (340, 430, 110, 100))
        self.sources = (self.primary, self.secondary, self.blocked)
        self.labels = (self.primary_label, self.secondary_label, self.blocked_left, self.blocked_right)
        self.click_counts = {source.objectName(): 0 for source in self.sources}
        for source in self.sources:
            source.clicked.connect(lambda checked=False, widget=source: self._clicked(widget))
        self.actor = RobotActor(self.stage, base_scale=base_scale)
        self.actor.timer.stop()
        self.actor.set_facing("auto")
        self.actor.show()

    def _button(self, text, name, geometry):
        widget = QPushButton(text, self.stage)
        widget.setObjectName(name)
        widget.setGeometry(*geometry)
        return widget

    def _label(self, text, name, geometry):
        widget = QLabel(text, self.stage)
        widget.setObjectName(name)
        widget.setGeometry(*geometry)
        widget.setWordWrap(True)
        widget.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return widget

    def _clicked(self, source):
        self.click_counts[source.objectName()] += 1

    def arrange(self):
        if self.stage.width() < 1200 or self.stage.height() < 530:
            raise RuntimeError("Approach stage is too small for the prepared controls")
        self.actor.place(QPointF(1050, min(460, self.stage.height()-145)))
        self.actor.raise_()
        self.actor.advance_frame(0.)

    def describe_state(self):
        state, motion = self.actor.approach_state, self.actor.motion_frame
        if state.point_ready:
            text = self.tr("Указание готово · подпись остаётся открытой")
        elif state.phase == "moving":
            text = {"ignite": self.tr("Подлёт · запуск джетпака"),
                    "accelerate": self.tr("Подлёт · разгон"),
                    "cruise": self.tr("Подлёт · ровное движение"),
                    "brake": self.tr("Подлёт · торможение"),
                    "settle": self.tr("Подлёт · остановка джетпака")}.get(
                        motion.flight_phase, self.tr("Персонаж движется к элементу"))
        elif state.phase == "settling":
            text = self.tr("Персонаж завершает поворот и жест")
        elif state.outcome == "geometry_changed":
            text = self.tr("Команда отменена · положение элемента изменилось")
        elif state.outcome == "blocked":
            text = self.tr("Подход отклонён · обе стороны заняты")
        elif state.phase == "cancelled":
            text = self.tr("Команда отменена владельцем")
        else:
            text = self.tr("Персонаж готов к команде")
        self.status.setText(text)

    def closeEvent(self, event):
        self.actor.stop()
        super().closeEvent(event)


def _rect(rect):
    return None if rect is None else [rect.x(), rect.y(), rect.width(), rect.height()]


def _point(point):
    return [point.x(), point.y()]


def widget_geometry(widget, actor):
    """Independent source geometry, without resolving the actor target again."""
    local = actor.viewport().mapFromGlobal(widget.mapToGlobal(QPoint()))
    origin = actor.mapToScene(local)
    end = actor.mapToScene(local+QPoint(widget.width(), widget.height()))
    return {"name": widget.objectName(), "visible": widget.isVisible(), "enabled": widget.isEnabled(),
            "local_rect": _rect(QRectF(widget.geometry())),
            "scene_rect": _rect(QRectF(origin, end))}


def telemetry(window):
    actor, robot, snapshot = window.actor, window.actor.robot, window.actor.target_snapshot
    fingertip = robot.finger_tip(actor.point_side)
    contact = {"finger_tip": _point(fingertip), "target_point": None, "error": None}
    if snapshot.available:
        contact["target_point"] = _point(snapshot.point)
        contact["error"] = math.hypot(fingertip.x()-snapshot.point.x(), fingertip.y()-snapshot.point.y())
    return {"approach": asdict(actor.approach_state), "point_ready": actor.approach_state.point_ready,
            "approach_candidate": asdict(actor.approach.candidate) if actor.approach.active else None,
            "mode": actor.mode, "scale": robot.scale(), "position": [robot.x(), robot.y()],
            "motion": asdict(actor.motion_frame), "motion_busy": actor.motion.busy,
            "motion_reached": actor.motion.reached, "motion_blocked": actor.motion.blocked,
            "motion_goal": asdict(actor.motion.goal) if actor.motion.goal is not None else None,
            "motion_segments": [asdict(segment) for segment in actor.motion.segments],
            "body_yaw": actor.facing.body_yaw, "thrust": robot.thrust,
            "angles": dict(robot.angles), "hands": dict(robot.hands), "contact": contact,
            "target": {"identity": repr(snapshot.identity), "available": snapshot.available,
                       "rect": _rect(snapshot.rect), "point": _point(snapshot.point) if snapshot.available else None},
            "controls": [widget_geometry(widget, actor) for widget in (*window.sources, *window.labels)],
            "robot_bounds": _rect(robot.sceneBoundingRect()),
            "stage_size": [window.stage.width(), window.stage.height()],
            "click_counts": dict(window.click_counts)}


def render(output_directory: Path, *, offscreen=False, base_scale=1):
    """Exclusive output, retained partial MP4 and telemetry even on failure."""
    output_directory.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    partial, output = output_directory / "robot-approach.partial.mp4", output_directory / "robot-approach.mp4"
    window = process = None
    frames, commands, samples, cropped = [], [], [], []
    scene, simulation_time = "initial", 0.
    failure, decoded_hash = None, None
    sampled_phases = set()
    root = Path(__file__).resolve().parents[1]
    sources = [Path(__file__).resolve(), root / "robot_actor.py", root / "approach.py", root / "brand_robot.py",
               root / "attention.py", root / "robot_flight.py", root / "robot_orientation.py",
               root / "presentation/targets.py", root / "robot_interactions/approach_geometry.py",
               root / "robot_interactions/widgets.py", root / "robot_interactions/engine.py",
               root / "robot_interactions/planner.py", root / "robot_interactions/geometry.py", root / "demos/preview.py"]
    source_hashes = {str(path): digest(path) for path in sources}

    def capture(*, advance=True, sample=None):
        nonlocal simulation_time
        if len(frames) >= DURATION*FPS:
            raise RuntimeError("Approach recording exceeded twenty-four seconds")
        if advance:
            window.actor.advance_frame(1/FPS)
            simulation_time += 1/FPS
        window.describe_state()
        app.processEvents()
        state = {"frame": len(frames), "time": len(frames)/FPS, "simulation_time": simulation_time,
                 "scene": scene, "caption": window.caption.text(), "status_text": window.status.text(),
                 **telemetry(window)}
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
        image.setDevicePixelRatio(1.)
        phase = (scene, state["approach"]["phase"], state["motion"]["flight_phase"])
        if sample is None and phase not in sampled_phases:
            sample = "-".join(value for value in phase if value)
        sampled_phases.add(phase)
        if sample:
            path = output_directory / f"approach-{sample}.png"
            if not image.save(str(path)):
                raise RuntimeError(f"Cannot save {path}")
            samples.append({"name": sample, "image": str(path), "sha256": digest(path), "frame": state["frame"]})
        process.stdin.write(bytes(image.constBits()))
        return state

    def hold(seconds, *, command_id=None):
        for _ in range(round(seconds*FPS)):
            state = capture()
            if command_id is not None and (state["approach"]["command_id"] != command_id or not state["point_ready"]):
                raise RuntimeError("The pointing pose lost ownership during its hold")

    def issue(name, callback):
        before = capture(advance=False, sample=name+"-before")
        result = callback()
        after = capture(advance=False, sample=name+"-command")
        commands.append({"command": name, "simulation_time": simulation_time,
                         "before_frame": before["frame"], "after_frame": after["frame"],
                         "result": asdict(result) if is_dataclass(result) else result,
                         "chosen_pose": after["approach_candidate"],
                         "outcome": after["approach"]["outcome"]})
        return result

    def request(name, widget, avoid, speed):
        state = issue(name, lambda: window.actor.approach_and_point(widget, avoid=avoid, speed=speed))
        if not state.accepted or state.phase not in {"moving", "settling", "ready"}:
            raise RuntimeError(f"Prepared approach was rejected: {name}, {state}")
        return state.command_id

    def until_ready(command_id, timeout):
        for _ in range(round(timeout*FPS)):
            state = window.actor.approach_state
            if state.command_id != command_id or state.phase in {"cancelled", "rejected"}:
                raise RuntimeError(f"Approach failed before point-ready: {state}")
            if state.point_ready:
                return
            capture()
        state = window.actor.approach_state
        if state.command_id == command_id and state.point_ready:
            return
        raise RuntimeError("Approach did not reach point-ready within its scene budget")

    def require_cancel(command_id, outcome):
        state = window.actor.approach_state
        if state.command_id != command_id or state.phase != "cancelled" or state.outcome != outcome:
            raise RuntimeError(f"Expected cancellation was absent: {state}")
        if window.actor.point_target is not None or window.actor.target_snapshot.available:
            raise RuntimeError("Cancellation retained a pointing target")

    try:
        window = ApproachPlayground(base_scale=base_scale)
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
        hold(1.)
        scene = "protected-label"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "После остановки подпись остаётся открытой. Персонаж подлетает к свободной правой стороне кнопки."))
        primary_id = request("approach-primary", window.primary, (window.primary_label,), 180.)
        if window.actor.approach_state.side != "right":
            raise RuntimeError("Adjacent label did not force the intended opposite-side approach")
        until_ready(primary_id, 8.)
        hold(2.5, command_id=primary_id)

        scene = "geometry-cancellation"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "Во время подлёта элемент перемещается. Команда освобождает цель и останавливает движение."))
        changed_id = request("approach-secondary", window.secondary, (window.secondary_label,), 110.)
        hold(.6)
        if window.actor.approach_state.phase != "moving":
            raise RuntimeError("Geometry-change scene must interrupt actual travel")
        def move_secondary():
            window.secondary.move(window.secondary.pos()+QPoint(36, -24))
            window.secondary_label.move(window.secondary_label.pos()+QPoint(36, -24))
        issue("move-secondary-control", move_secondary)
        capture(sample="geometry-cancelled")
        require_cancel(changed_id, "geometry_changed")
        hold(1.2)

        scene = "explicit-recovery"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "Новый явный запрос использует новое положение. Подпись остаётся открытой после остановки."))
        recovered_id = request("request-secondary-again", window.secondary, (window.secondary_label,), 150.)
        if recovered_id <= changed_id:
            raise RuntimeError("Recovery did not create a fresh command")
        until_ready(recovered_id, 5.)
        hold(2.5, command_id=recovered_id)

        scene = "both-sides-blocked"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "Слева и справа нет места для безопасного жеста. Команда отклоняется; интерфейс сохраняет своё положение."))
        geometry_before = [widget_geometry(widget, window.actor) for widget in (*window.sources, *window.labels)]
        rejected = issue("request-blocked-control", lambda: window.actor.approach_and_point(
            window.blocked, avoid=(window.blocked_left, window.blocked_right)))
        if rejected.accepted or rejected.phase != "rejected" or rejected.outcome != "blocked":
            raise RuntimeError(f"Both-side rejection was absent: {rejected}")
        hold(3.)
        if geometry_before != [widget_geometry(widget, window.actor) for widget in (*window.sources, *window.labels)]:
            raise RuntimeError("Blocked approach changed source controls")

        scene = "explicit-cancellation"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "Владелец отменяет следующий подлёт своей командой. Персонаж возвращается к спокойной позе."))
        cancelled_id = request("approach-before-owner-cancel", window.primary, (window.primary_label,), 110.)
        hold(.5)
        if window.actor.approach_state.phase != "moving":
            raise RuntimeError("Owner cancellation must interrupt actual travel")
        cancelled = issue("owner-cancel", lambda: window.actor.cancel_approach(cancelled_id))
        if cancelled is not True:
            raise RuntimeError("Owner cancellation was rejected")
        require_cancel(cancelled_id, "cancelled")
        issue("explicit-idle", lambda: window.actor.command("idle"))
        hold(1.8)
        scene = "idle"
        window.caption.setText(QCoreApplication.translate("ApproachPlayground", "Показ завершён. Все элементы остаются доступными; активной команды указания нет."))
        while len(frames) < DURATION*FPS:
            capture(sample="final-idle" if len(frames) == DURATION*FPS-1 else None)
        if window.actor.approach.active or window.actor.point_target is not None or window.actor.mode != "idle":
            raise RuntimeError("Final idle retained approach ownership")
        if any(not widget.isVisible() or not widget.isEnabled() for widget in window.sources):
            raise RuntimeError("Final idle left source controls unavailable")
        if cropped:
            raise RuntimeError(f"Character crossed the stage boundary: {cropped}")
        flight = {frame["motion"]["flight_phase"] for frame in frames if frame["scene"] == "protected-label"}
        if not {"ignite", "accelerate", "brake", "settle"}.issubset(flight):
            raise RuntimeError(f"Missing real flight phases: {flight}")
        ready_errors = [frame["contact"]["error"] for frame in frames if frame["point_ready"]]
        if not ready_errors or any(error is None or error > .05 for error in ready_errors):
            raise RuntimeError("A point-ready frame did not touch its actual target boundary")
    except Exception:
        failure = traceback.format_exc()
        raise
    finally:
        encoding_error = None
        if process is not None:
            try:
                if process.stdin is not None:
                    try:
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
                    process.stdin = None
                _, errors = process.communicate(timeout=45)
                if process.returncode:
                    encoding_error = errors.decode("utf-8", errors="replace") or f"ffmpeg exit {process.returncode}"
            except Exception:
                encoding_error = traceback.format_exc()
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if window is not None:
            window.close()
            app.processEvents()
        if failure is None and encoding_error is None:
            try:
                decoded = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(partial),
                    "-map", "0:v:0", "-f", "hash", "-hash", "sha256", "-"],
                    check=True, capture_output=True, timeout=45, creationflags=flags)
                decoded_hash = decoded.stdout.decode().strip()
                partial.replace(output)
            except Exception:
                encoding_error = traceback.format_exc()
        failure = failure or encoding_error
        report = {"kind": "deterministic Qt component approach render", "status": "failed" if failure else "passed",
                  "error": failure, "capture_mode": "offscreen" if offscreen else "native-window",
                  "native_live_verified": False, "visual_readability_verified": False,
                  "video": str(output if output.exists() else partial),
                  "sha256": digest(output) if output.exists() else None, "video_decoded": decoded_hash is not None,
                  "decoded_video_hash": decoded_hash, "fps": FPS, "frame_count": len(frames),
                  "duration": len(frames)/FPS, "simulation_duration": simulation_time,
                  "width": WIDTH, "height": HEIGHT, "audio": False, "actor_count": 1,
                  "base_scale": base_scale, "character_scale": base_scale*RobotActor.SIZE_FACTOR,
                  "actual_scale": frames[0]["scale"] if frames else None,
                  "method": "Actual RobotActor at fixed 1/FPS; real source QWidgets; public approach/cancel commands; window.grab",
                  "source_hashes": source_hashes, "commands": commands, "samples": samples,
                  "robot_commands": list(window.actor.records) if window is not None else [],
                  "cropped_frames": cropped, "telemetry": frames}
        report_path = output_directory / "approach-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        if encoding_error is not None and failure == encoding_error:
            raise RuntimeError(encoding_error)
    print(json.dumps({"video": str(output), "report": str(report_path), "duration": len(frames)/FPS}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Record real approach-and-point component commands")
    parser.add_argument("--output-directory", type=Path, default=ARTIFACTS_ROOT / "approach-render")
    parser.add_argument("--offscreen", action="store_true", help="Qt offscreen capture; does not qualify native live repaint")
    parser.add_argument("--base-scale", type=int, choices=(1, 3), default=1,
                        help="1: normal 1/3 actor; 3: full-size actor")
    arguments = parser.parse_args()
    if arguments.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    render(arguments.output_directory.resolve(), offscreen=arguments.offscreen, base_scale=arguments.base_scale)


if __name__ == "__main__":
    main()
