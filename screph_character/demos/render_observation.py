"""Read-only offscreen receipts for the tour's actual settings components.

This deliberately constructs neither MainWindow nor application services. Page
geometry follows the previous component audit; native composition is unqualified.
"""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QFrame, QListWidget, QListWidgetItem, QWidget

from gui.logging_settings_tab import LoggingSettingsTab
from gui.main_window import MainWindow
from gui.theme import apply_global_theme
from gui.tray_app_tab import TrayAppTab
from screph_character.demos.robot_scenario import RobotCursor, RobotDemoExecution, Wait
from screph_character.presentation.recovery import PoseSample
from screph_character.robot_actor import RobotActor
from ui_common.assets import load_icon


CONSUMERS = (
    ("tray_app_tab", "autostart_checkbox", ("autostart_label", "save_dir_label")),
    ("tray_app_tab", "save_dir_edit", ("save_dir_label", "autostart_label", "hotkey_label", "save_dir_button")),
    ("logging_settings_tab", "root_level_combo", ("root_level_label", "log_to_file_checkbox", "console_enabled_checkbox")),
)


class Translation(QObject):
    language_changed = Signal(str)


class MouseReceipts(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.events = []

    def eventFilter(self, widget, event):
        if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease}:
            self.events.append((widget.objectName(), event.type().name))
        return False


def rectangle(value):
    return [value.x(), value.y(), value.width(), value.height()]


class ObservationComponents:
    """Real controls, injected settings, actual owner nav definitions and cursor."""
    def __init__(self, app, output):
        self.app = app
        assert app.platformName() == "offscreen", "This fixture must not open native windows"
        self.old_font = app.font()
        self.old_palette = app.palette()
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
        if font.exists():
            QFontDatabase.addApplicationFont(str(font))
        app.setFont(QFont("Segoe UI", 9))
        self.settings = Mock()
        self.settings.get_setting.side_effect = lambda key, default=None, **kw: default
        self.settings.set_setting.return_value = True
        apply_global_theme(app, self.settings)
        self.translation = Translation()
        self.host = QWidget()
        self.host.resize(1280, 756)
        self.host.account_page = SimpleNamespace(support_available=True)
        self.nav = QListWidget(self.host)
        self.host.nav_list = self.nav
        # Exact QListWidget allocation recorded by native cmd1 diagnostic;
        # owner stylesheet adds the viewport's six-pixel top padding.
        self.nav.setGeometry(0, 47, 210, 681)
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setSpacing(0)
        self.nav.setIconSize(QSize(24, 24))
        MainWindow._apply_nav_stylesheet(self.host)
        self.rows = {}
        self.row_wrappers = []
        for label, icon_file in MainWindow._get_nav_labels(self.host):
            item = QListWidgetItem()
            item.setText(label)
            if not icon_file:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                font = QFont()
                font.setPointSize(8)
                font.setBold(True)
                item.setFont(font)
                item.setSizeHint(QSize(0, 32))
            else:
                item.setIcon(load_icon(icon_file))
                item.setSizeHint(QSize(0, 36))
                self.rows[icon_file] = item
            self.nav.addItem(item)
            self.row_wrappers.append(item)
        with patch("gui.base_tab.get_translation_manager", lambda *args: self.translation):
            self.tray = TrayAppTab(self.settings, self.host)
            self.logging = LoggingSettingsTab(self.settings, self.host)
        for page in (self.tray, self.logging):
            page.setGeometry(214, 23, 1066, 708)
            page.hide()
        self.pages = {"tray_app_tab": self.tray, "logging_settings_tab": self.logging}
        self.mouse = MouseReceipts(self.host)
        for widget in (self.nav.viewport(), *self.tray.findChildren(QWidget), *self.logging.findChildren(QWidget)):
            widget.installEventFilter(self.mouse)
        context = SimpleNamespace(workspace_root=Path(output), application=SimpleNamespace(main_window=self.host))
        self.execution = RobotDemoExecution(context)
        self.actor = RobotActor(self.host)
        self.actor.timer.stop()
        self.cursor = RobotCursor(self.host, timing=self.execution.timing)
        self.execution.actor, self.execution.cursor = self.actor, self.cursor
        self.execution._settle = lambda seconds: Wait(lambda: True, float("inf"))
        self.flows = []
        self.host.show()
        self.actor.show()
        self.app.processEvents()
        self.actor.place(QPointF(self.host.width()/2, 460))
        self.actor.advance_frame(0)
        self.initial_values = self.values()

    def values(self):
        return (self.tray.autostart_checkbox.isChecked(), self.tray.save_dir_edit.text(),
                self.tray.hotkey_edit.keySequence().toString(), self.logging.root_level_combo.currentData(),
                self.logging.log_to_file_checkbox.isChecked(), self.logging.console_enabled_checkbox.isChecked())

    def show_page(self, name, *, place=True):
        for key, page in self.pages.items():
            page.setVisible(key == name)
        self.app.processEvents()
        if place:
            entrance = QPointF(320, 200) if name == "tray_app_tab" else QPointF(self.host.width()*.72, 200)
            self.actor.place(entrance)
            self.actor.advance_frame(0)

    def start_observation(self, page_name, name, avoid_names):
        page = self.pages[page_name]
        flow = self.execution._observe(getattr(page, name), avoid=tuple(getattr(page, key) for key in avoid_names),
                                       target_name=page_name+"."+name)
        self.flows.append(flow)
        return flow

    def drive(self, flow):
        for wait in flow:
            for frame in range(1800):
                if wait.predicate():
                    break
                self.actor.advance_frame(1/60)
            else:
                raise AssertionError("The real consumer did not finish after 1800 actor frames")
        self.cursor._refresh_highlight()
        self.cursor.finish_point()
        self.app.processEvents()

    def strict_nav(self, icon_file):
        item = self.rows[icon_file]
        self.nav.scrollToItem(item)
        self.app.processEvents()
        flow = self.execution._point(self.nav.viewport(), lambda: self.nav.visualItemRect(item), target_name="nav."+icon_file)
        self.flows.append(flow)
        self.drive(flow)
        return self.actor.approach_state

    def receipt(self, widget, avoids):
        snapshot = self.actor.target_snapshot
        full = self.actor.robot.sceneBoundingRect()
        protected = []
        for item in (widget, *avoids):
            origin = self.actor.viewport().mapFromGlobal(item.mapToGlobal(QPoint()))
            protected.append(item.rect().translated(origin))
        return {"observation": asdict(self.actor.observation_state),
                "target_scene_rect": rectangle(snapshot.rect) if snapshot.rect is not None else None,
                "robot_scene_bounds": rectangle(full), "protected_rectangles": [rectangle(item) for item in protected],
                "whole_robot_overlaps": [full.intersects(item) for item in protected],
                "position": [self.actor.robot.pos().x(), self.actor.robot.pos().y()],
                "cursor_visible": self.cursor.isVisible(), "cursor_class": type(self.cursor).__name__,
                "highlight_rect": rectangle(self.cursor.target_rect) if self.cursor.target_rect is not None else None,
                "held_buttons": len(self.cursor._held_buttons), "settings_writes": self.settings.set_setting.call_count,
                "mouse_events": list(self.mouse.events), "settings_values_unchanged": self.values() == self.initial_values}

    def save(self, path):
        # Use the cursor's actual wall clock and ordinary Qt timers so the
        # captured frame does not contain a pending highlight crossfade.
        from PySide6.QtTest import QTest
        QTest.qWait(round(max(self.execution.timing.pointer_move, self.execution.timing.highlight_transition)*1000)+40)
        self.cursor.finish_point()
        self.cursor.raise_()
        self.host.repaint()
        self.app.processEvents()
        assert self.host.grab().save(str(path))

    def close(self):
        for flow in self.flows:
            flow.close()
        self.execution.timer.stop()
        self.cursor.stop()
        self.actor.stop()
        self.host.hide()
        self.host.deleteLater()
        self.app.processEvents()
        self.app.setFont(self.old_font)
        self.app.setPalette(self.old_palette)


def probe_standard_walk(surface):
    """One independent S1 feasibility receipt; never part of the tour journey."""
    surface.show_page("tray_app_tab")
    start = QPointF(surface.actor.robot.pos())
    requested = QPointF(640, 200)
    surface.actor.walk_to(requested)
    route = [{"action": part.action, "start": asdict(part.start), "end": asdict(part.end),
              "duration": part.duration} for part in surface.actor.motion.segments]
    result = {"scope": "Independent offscreen standard walk_to probe, not an implemented S1 tour",
              "from_anchor": [start.x(), start.y()], "requested_anchor": [requested.x(), requested.y()],
              "accepted_current_route": bool(route) and not surface.actor.motion.blocked,
              "route": route, "samples": []}
    for frame in range(1800):
        surface.actor.advance_frame(1/60)
        if frame % 10 == 0 or not surface.actor.motion.busy:
            current = surface.actor.robot.pos()
            result["samples"].append({"frame": frame, "position": [current.x(), current.y()],
                                      "motion_action": surface.actor.motion_frame.action})
        if not surface.actor.motion.busy:
            break
    final = surface.actor.robot.pos()
    result.update(final_anchor=[final.x(), final.y()], reached=surface.actor.motion.reached,
                  blocked=surface.actor.motion.blocked, movement_distance=(final-start).manhattanLength(),
                  target_error=(final-requested).manhattanLength(), settings_writes=surface.settings.set_setting.call_count,
                  mouse_events=surface.mouse.events)
    return result


def probe_observation_transition(surface, output):
    """Capture the actual synchronous pose handoff, without smoothing or input."""
    actor = surface.actor
    actor.command("idle")
    for page in surface.pages.values():
        page.hide()
    surface.app.processEvents()
    actor.place(QPointF(surface.host.width()/2, 460))
    actor.advance_frame(0)
    surface.strict_nav("nav_tray.svg")
    samples = []

    def capture(label, seconds):
        # No settle or actor tick: these are the exact immediate/frame poses.
        image_path = output / ("transition-"+label+".png")
        surface.host.repaint()
        assert surface.host.grab().save(str(image_path))
        samples.append({"label": label, "observation_elapsed": seconds, "image": image_path.name,
                        "approach": asdict(actor.approach_state), "observation": asdict(actor.observation_state),
                        "pose": PoseSample.capture(actor).values, "raw_angles": dict(actor.robot.angles),
                        "hands": dict(actor.robot.hands), "hand_angles": dict(actor.robot.hand_angles),
                        "cursor_mode": surface.cursor.pointer_mode, "cursor_visible": surface.cursor.isVisible(),
                        "robot_scene_bounds": rectangle(actor.robot.sceneBoundingRect())})

    capture("00-strict-ready", None)
    # Match _navigate's declared scene boundary. Do not use show_page's frame-0
    # convenience, which would conceal the previous point pose before observe.
    surface.show_page("tray_app_tab", place=False)
    actor.command("idle")
    actor.place(QPointF(320, 200))
    capture("01-scene-entry-before-observe", None)
    flow = surface.start_observation(*CONSUMERS[0])
    wait = next(flow)
    capture("02-observe-immediate", 0.)
    actor.advance_frame(1/60)
    capture("03-observe-frame-1", 1/60)
    actor.advance_frame(1/60)
    capture("04-observe-frame-2", 2/60)
    elapsed = 2/60
    for frame in range(60):
        if wait.predicate():
            break
        actor.advance_frame(1/60)
        elapsed += 1/60
    else:
        raise AssertionError("Observation did not finish within the bounded transition probe")
    surface.drive(flow)
    capture("05-observed", elapsed)
    actor.cancel_observation(actor.observation_state.command_id)
    capture("06-cancel-immediate", elapsed)
    actor.advance_frame(1/60)
    capture("07-cancel-frame-1", elapsed+1/60)

    def differences(before, after):
        first, second = samples[before]["pose"], samples[after]["pose"]
        keys = ("la", "lf", "ra", "rf", "head_yaw", "face_tilt", "look_x", "look_y", "lean", "x", "y")
        return {key: second[key]-first[key] for key in keys}

    observe_delta = differences(1, 2)
    cancel_delta = differences(5, 6)
    arm_delta = {key: (observe_delta[key]+180)%360-180 for key in ("la", "lf", "ra", "rf")}
    return {"scope": "Bounded actual _point(nav tray) -> declared scene-entry -> _observe(autostart) -> cancellation; no input or smoothing changes",
            "samples": samples, "scene_entry_delta": differences(0, 1),
            "synchronous_observe_delta": observe_delta, "synchronous_observe_shortest_arm_degrees": arm_delta,
            "first_frame_delta": differences(2, 3), "second_frame_delta": differences(3, 4),
            "synchronous_cancel_delta": cancel_delta, "cancel_first_frame_delta": differences(6, 7),
            "remaining_jump": f"Measured synchronous upper-arm shortest delta {arm_delta['la']:.3f} degrees, elbow {arm_delta['lf']:.3f} degrees; left-hand shape {samples[1]['hands']['l']}->{samples[2]['hands']['l']}. Cancellation changes head yaw by {cancel_delta['head_yaw']:.6f} and face tilt by {cancel_delta['face_tilt']:.6f} degrees immediately. Position and lean deltas are recorded independently, without assuming continuity or a snap.",
            "qualification": "Numeric deltas describe the current synchronous start/cancellation behavior. Position relocation belongs to the declared scene-entry command; no observation movement is introduced. Cursor/highlight frames are captured at their real transition time without waiting for visual settle.",
            "settings_writes": surface.settings.set_setting.call_count, "mouse_events": surface.mouse.events,
            "settings_values_unchanged": surface.values() == surface.initial_values}


def render_pose_transition(surface, output):
    """A bounded 60fps actual pose-only handoff, with explicit scene boundary."""
    import imageio_ffmpeg
    from PIL import Image
    from PySide6.QtTest import QTest

    actor = surface.actor
    frame_directory = output / "animation-frames"
    frame_directory.mkdir(parents=True, exist_ok=True)
    frames, samples = [], []
    fps = 60

    def state(label, elapsed):
        pose = PoseSample.capture(actor).values
        residual = actor.observation._pose_handoff
        return {"label": label, "observation_elapsed": elapsed, "pose": pose,
                "position": [actor.robot.x(), actor.robot.y()], "scale": actor.robot.scale(),
                "raw_angles": dict(actor.robot.angles), "hands": dict(actor.robot.hands),
                "hand_angles": dict(actor.robot.hand_angles), "approach": asdict(actor.approach_state),
                "observation": asdict(actor.observation_state), "attention_age": actor.attention.age,
                "pose_recovery": None if residual is None else {"pose_only": residual.pose_only,
                    "elapsed": residual.elapsed, "duration": residual.duration, "finished": residual.finished,
                    "owns_motion": actor.presentation.owns_motion},
                "point_target_present": actor.point_target is not None,
                "point_ready": actor.approach_state.point_ready, "cursor_mode": surface.cursor.pointer_mode,
                "cursor_visible": surface.cursor.isVisible(),
                "robot_scene_bounds": rectangle(actor.robot.sceneBoundingRect())}

    def capture(label, elapsed, *, sample=False):
        surface.host.repaint()
        image = surface.host.grab().toImage()
        index = len(frames)
        filename = frame_directory / f"{index:04d}.png"
        assert image.save(str(filename))
        receipt = state(label, elapsed)
        receipt.update(movie_frame=index, movie_time=index/fps, image=str(filename.relative_to(output)))
        frames.append(receipt)
        if sample:
            sample_filename = output / ("pose-transition-"+label+".png")
            assert image.save(str(sample_filename))
            samples.append({**receipt, "image": sample_filename.name})
        return receipt

    def strict_entry():
        actor.command("idle")
        for page in surface.pages.values():
            page.hide()
        surface.app.processEvents()
        actor.place(QPointF(surface.host.width()/2, 460))
        actor.advance_frame(0)
        surface.strict_nav("nav_tray.svg")

    strict_entry()
    for frame in range(12):
        if frame:
            actor.advance_frame(1/fps)
        capture("00-strict-ready", None, sample=frame == 11)
        QTest.qWait(round(1000/fps))
    surface.show_page("tray_app_tab", place=False)
    actor.command("idle")
    actor.place(QPointF(320, 200))
    before = capture("01-before-observe", None, sample=True)
    flow = surface.start_observation(*CONSUMERS[0])
    next(flow)
    initial = capture("02-t0", 0., sample=True)
    assert initial["pose_recovery"] is not None and initial["pose_recovery"]["pose_only"]
    assert initial["observation"]["phase"] == "acquiring"
    assert initial["position"] == before["position"] and initial["scale"] == before["scale"]
    assert not initial["point_target_present"] and not initial["point_ready"]
    pose_keys = ("la", "lf", "ra", "rf", "palm_l", "palm_r", "head_yaw", "face_tilt", "look_x", "look_y", "lean")
    pose_delta = {key: initial["pose"][key]-before["pose"][key] for key in pose_keys}
    assert max(abs(delta) for delta in pose_delta.values()) < 1e-7, "The numeric pose changed synchronously at observe start"
    sample_frames = {1: "03-frame-1", 3: "04-t005", 6: "05-t010", 9: "06-t015", 12: "07-t020", 18: "08-t030", 27: "09-t045", 60: "10-settled"}
    pure_frames = [initial]
    for frame in range(1, 61):
        actor.advance_frame(1/fps)
        QTest.qWait(round(1000/fps))
        receipt = capture(sample_frames.get(frame, "observe"), frame/fps, sample=frame in sample_frames)
        pure_frames.append(receipt)
        assert receipt["position"] == before["position"] and receipt["scale"] == before["scale"]
        assert not receipt["point_target_present"] and not receipt["point_ready"]
        if receipt["pose_recovery"] is not None and not receipt["pose_recovery"]["finished"]:
            assert receipt["observation"]["phase"] == "acquiring"
            assert not receipt["pose_recovery"]["owns_motion"]
    surface.drive(flow)
    settled = pure_frames[-1]
    assert settled["observation"]["phase"] == "observed"
    assert abs(settled["pose"]["look_x"])+abs(settled["pose"]["look_y"]) > .1
    actor.cancel_observation(actor.observation_state.command_id)
    cancellation = capture("11-cancel-immediate", 1., sample=True)
    assert cancellation["pose_recovery"] is None
    for frame in range(45):
        actor.advance_frame(1/fps)
        QTest.qWait(round(1000/fps))
        capture("12-cancel-hold", 1.+(frame+1)/fps, sample=frame == 0)

    # Cancellation during the residual itself is a separate bounded receipt.
    # It does not add movement or another segment to the demonstration movie.
    strict_entry()
    surface.show_page("tray_app_tab", place=False)
    actor.command("idle")
    actor.place(QPointF(320, 200))
    interrupted_flow = surface.start_observation(*CONSUMERS[0])
    next(interrupted_flow)
    for _ in range(6):
        actor.advance_frame(1/fps)
    early_before = state("early-cancel-before", .1)
    assert early_before["pose_recovery"] is not None
    actor.cancel_observation(actor.observation_state.command_id)
    early_after = state("early-cancel-after", .1)
    assert early_after["pose_recovery"] is None and early_after["observation"]["phase"] == "cancelled"
    assert early_after["position"] == early_before["position"] and early_after["scale"] == early_before["scale"]
    assert not early_after["point_target_present"] and not early_after["point_ready"]
    assert not surface.cursor.isVisible()
    interrupted_flow.close()

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    animation = output / "observation-pose-transition.gif"
    encoded = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-framerate", str(fps),
                              "-i", str(frame_directory / "%04d.png"), "-frames:v", str(len(frames)),
                              "-filter_complex", "split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0", str(animation)],
                             capture_output=True, check=True, timeout=45, creationflags=flags)
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(animation), "-f", "null", "-"],
                   capture_output=True, check=True, timeout=45, creationflags=flags)
    with Image.open(animation) as decoded:
        encoded_frames = decoded.n_frames
        encoded_duration_ms = 0
        for index in range(encoded_frames):
            decoded.seek(index)
            encoded_duration_ms += decoded.info.get("duration", 0)
    assert abs(encoded_duration_ms-len(frames)/fps*1000) <= 20
    assert surface.settings.set_setting.call_count == 0 and surface.mouse.events == []
    assert surface.values() == surface.initial_values
    numeric_keys = ("la", "lf", "ra", "rf", "palm_l", "palm_r", "head_yaw", "face_tilt", "look_x", "look_y", "lean")
    return {"scope": "Actual strict nav tray -> declared scene entry -> existing Recovery pose-only handoff -> observed hold -> explicit cancel, offscreen only",
            "fps": fps, "animation": animation.name, "animation_frames": len(frames), "animation_seconds": len(frames)/fps,
            "samples": samples, "frames": frames, "pure_observation_invariants": {"position_unchanged": True,
                "scale_unchanged": True, "physical_target_absent": True, "point_ready_false": True,
                "numeric_t0_continuity": True, "acquiring_until_pose_finished": True, "final_observed": True, "final_gaze_retained": True},
            "synchronous_pose_delta": {key: initial["pose"][key]-before["pose"][key] for key in numeric_keys},
            "early_cancel": {"before": early_before, "after": early_after, "pose_residual_cleared": True},
            "settings_writes": surface.settings.set_setting.call_count, "mouse_events": surface.mouse.events,
            "settings_values_unchanged": surface.values() == surface.initial_values,
            "encoding": {"method": "existing imageio_ffmpeg executable, actual Qt-grab PNG frames", "exit": encoded.returncode,
                         "decode_validation_exit": 0, "encoded_frames": encoded_frames,
                         "encoded_duration_ms": encoded_duration_ms, "sha256": sha256(animation.read_bytes()).hexdigest()},
            "qualification": "The explicit page-entry relocation is captured before the pure observation interval. The GIF displays all 60fps actual poses at 1x; no runtime journey movement, synthetic pose or additional controller is introduced. Cancellation remains separate from successful handoff."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", type=Path)
    parser.add_argument("--transition-only", action="store_true")
    arguments = parser.parse_args()
    output = arguments.output_directory or (Path(__file__).resolve().parents[1] / "artifacts/read-only-observation-components")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    surface = ObservationComponents(app, output)
    report = {"scope": "Actual settings components with owner-defined QListWidget navigation, offscreen only; MainWindow composition and native execution are unqualified", "platform": app.platformName(), "host_rect": rectangle(surface.host.rect()), "dpr": surface.host.devicePixelRatioF(), "offscreen_screen_rect": rectangle(surface.host.screen().geometry()), "page_geometry": [214, 23, 1066, 708], "nav_geometry": rectangle(surface.nav.geometry()), "screenshot_gap": "The offscreen virtual screen is smaller than the 1280-pixel host; the shared highlight painter clips the save_dir_edit frame at the virtual screen boundary. Full target geometry and clearance are tested independently. Representative screenshot qualification uses autostart_checkbox, root_level_combo and strict nav_tray.", "consumers": {}, "navigation": {}}
    root = Path(__file__).resolve().parents[2]
    source_files = ("screph_character/robot_actor.py", "screph_character/observation.py", "screph_character/presentation/recovery.py", "screph_character/presentation/session.py", "screph_character/demos/robot_scenario.py", "screph_character/demos/robot_observation.py", "screph_character/demos/robot_demo_evidence.py", "screph_character/demos/render_observation.py", "screph_character/tests/test_observation_consumers.py", "gui/main_window.py", "gui/tray_app_tab.py", "gui/logging_settings_tab.py")
    report["source_sha256"] = {name: sha256((root / name).read_bytes()).hexdigest() for name in source_files}
    report["navigation_prerequisites"] = {"nav_tray.svg": "Initial actor at (640,460), component page area empty; original MainWindow page is not qualified", "nav_logging.svg": "Actual TrayAppTab visible, actor at demo scene entry (320,200)"}
    try:
        if arguments.transition_only:
            report["observation_transition"] = render_pose_transition(surface, output)
            (output / "transition.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return
        for page_name, name, avoids in CONSUMERS:
            surface.show_page(page_name)
            before = surface.actor.robot.pos()
            try:
                surface.drive(surface.start_observation(page_name, name, avoids))
                detail = surface.receipt(getattr(surface.pages[page_name], name), tuple(getattr(surface.pages[page_name], key) for key in avoids))
                detail["position_unchanged"] = before == surface.actor.robot.pos()
                surface.save(output / (name+".png"))
            except Exception as error:
                detail = {"error": str(error), "observation": asdict(surface.actor.observation_state)}
            report["consumers"][name] = detail
        # Reproduce each strict row with the journey's preceding page state.
        surface.actor.command("idle")
        for page in surface.pages.values():
            page.hide()
        surface.actor.place(QPointF(surface.host.width()/2, 460))
        for icon, page_name in (("nav_tray.svg", "tray_app_tab"), ("nav_logging.svg", "logging_settings_tab")):
            try:
                state = surface.strict_nav(icon)
                detail = {"state": asdict(state), "region": rectangle(surface.nav.visualItemRect(surface.rows[icon]))}
                surface.save(output / ("strict-"+icon.replace(".svg", ".png")))
            except Exception as error:
                detail = {"error": str(error), "state": asdict(surface.actor.approach_state), "region": rectangle(surface.nav.visualItemRect(surface.rows[icon]))}
            report["navigation"][icon] = detail
            surface.show_page(page_name)
        report["standard_walk_probe"] = probe_standard_walk(surface)
        report["observation_transition"] = probe_observation_transition(surface, output)
        report["settings_writes"] = surface.settings.set_setting.call_count
        report["mouse_events"] = surface.mouse.events
        report["settings_values_unchanged"] = surface.values() == surface.initial_values
    finally:
        surface.close()
        if not arguments.transition_only:
            (output / "components.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
