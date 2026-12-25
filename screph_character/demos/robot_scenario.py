"""Short, narrated tour of real Screph settings, owned by Application Test Lab."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import sys
from time import monotonic
import traceback

from PySide6.QtCore import QPointF, QRect, Qt, QTimer
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout
from shiboken6 import isValid

from application_test_lab.execution import ScenarioExecution
from application_test_lab.demo_gestures import click_widget
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.guided_tour.window_capture import capture_window
from application_test_lab.narration import DemoNarration, narration_asset
from ui_common.demo_timing import DemoTiming
from ui_common.presentation_cursor import DemoCursor
from ui_common.highlight_overlay import HighlightOverlay

from screph_character.demos.bootstrap import SCENARIO_ID
from screph_character.demos.robot_demo_evidence import (
    NavigationInputEvidence, observation_sample, pointing_sample, stopped_resources,
)
from screph_character.demos.robot_observation import ObservationPresentation
from screph_character.demos.robot_presenter_move import PresenterMove, PresenterMoveId
from screph_character.demos.robot_demo_state import DemoUiState
from screph_character.demos.robot_approach_diagnostic import approach_with_diagnostic
from screph_character.paths import NARRATION_ROOT
from screph_character.robot_actor import RobotActor
from screph_character.observation import ObservationId, ObservationState

INTRO = "Показ пройдёт в текущем окне Скреп. Он откроет разделы настроек, не меняя ваш проект. После показа вы продолжите работу."
TRAY = "Настройки трея определяют запуск приложения и папку сохранения снимков. Указатель покажет эти поля."
LOGGING = "Уровень логирования определяет подробность сообщений при диагностике ошибок. Покажем его расположение, чтобы к настройке можно было вернуться после сбоя."


class RobotRecording(TourRecording):
    """Keep this fixed-speed demo's exported audio on the player's clock.

    PlayingState can precede device playback. For each completed narration,
    its final source position and completion time estimate the clip origin.
    Preserve the correction in movie.json instead of guessing a fixed offset.
    """

    def _capture(self):
        # A busy main window can defer the ordinary animation timer. Refresh
        # the mouth for the exact frame being captured, on the GUI thread.
        actor = self.execution.actor
        diagnostic = self.execution.logging_diagnostic
        if diagnostic is None:
            actor._tick()
        else:
            with diagnostic.capture_phase("actor_tick"):
                actor._tick()
        # The shared host.grab() renders the updated scene during capture.
        captured_at = self.execution.clock.elapsed()
        player = self.execution.demo_narration.audio.player
        pose = actor.robot.mouth
        sample = {"time": round(captured_at, 4), "file": player.source().fileName(),
                  "position_ms": player.position(), "state": player.playbackState().name,
                  "opening": round(pose.opening, 4), "width": round(pose.width, 4)}
        before = len(self.frames)
        self._capture_time = captured_at
        try:
            if diagnostic is None:
                super()._capture()
            else:
                with diagnostic.capture_phase("capture"):
                    super()._capture()
            if len(self.frames) > before:
                sample["video_frame"] = self.frames[-1]["file"]
                self.execution.lip_samples.append(sample)
                if before > self.current["first_frame"]:
                    self.last_time = captured_at
        finally:
            self._capture_time = None

    def _finish_frame(self, now):
        # Timestamp the sampled pixels before capture I/O, whose latency can
        # otherwise shift the delivered mouth image behind the audio track.
        captured_at = getattr(self, "_capture_time", None)
        super()._finish_frame(captured_at if captured_at is not None else now)

    def end_audio(self, *, duration=None):
        if self.current_audio is not None and duration is not None:
            elapsed = self.execution.clock.elapsed() - self.current_audio["started_at"]
            correction = max(0.0, elapsed - duration)
            self.current_audio["start"] += correction
            self.current_audio["started_at"] += correction
            self.current_audio["playback_clock_correction"] = correction
        super().end_audio(duration=duration)


class RobotCursor(DemoCursor):
    def __init__(self, parent, *, timing=None):
        self.pointer_mode = "read_only_observation"
        super().__init__(parent, timing=timing)

    def set_pointer_mode(self, mode):
        if mode not in {"strict_point", "read_only_observation"}:
            raise ValueError("Unknown robot cursor presentation mode")
        self.pointer_mode = mode
        self._request_repaint()

    def stop(self, *, keep_position=False):
        if not keep_position:
            self.set_highlights(QRect(), animate=False)
        super().stop(keep_position=keep_position)

    def paintEvent(self, event):
        if self.pointer_mode == "strict_point":
            # The actor is the pointer only during a genuine contact command.
            if not self._drawing_suppressed:
                HighlightOverlay.paintEvent(self, event)
        else:
            super().paintEvent(event)


class Target:
    def __init__(self, widget, rectangle=None):
        self.widget, self.rectangle = widget, rectangle

    def isVisible(self):
        return self.widget.isVisible()

    def rect(self):
        return self.rectangle() if self.rectangle else self.widget.rect()

    def mapTo(self, host, point):
        return self.widget.mapTo(host, point)


@dataclass
class Wait:
    predicate: object
    deadline: float


class RobotDemoExecution(ScenarioExecution):
    def __init__(self, context, parent=None, *, parameters=None):
        super().__init__(parent)
        profile_logging = (parameters or {}).get("profile_logging_navigation", False)
        if type(profile_logging) is not bool:
            raise ValueError("profile_logging_navigation must be bool")
        self.context = context
        self.scenario_id = SCENARIO_ID
        self.parameters = {"show_hints": False, "narration_enabled": True,
                           "narration_locale": "ru-RU", "debug_capture_actions": False}
        self.output = context.workspace_root / "robot-demo"
        self.host = context.application.main_window
        self.clock = ActiveClock()
        self.timing = DemoTiming().with_overrides(
            reason="Short character experiment: leave time to see full-body gestures",
            pointer_move=1.1, feedback=.55, result_hold=2.4)
        self.done = self.cancel_requested = False
        self.waiting = self.flow = None
        self.recording = self.actor = self.cursor = self.demo_narration = None
        self.intro = None
        self.evidence = []
        self.lip_samples = []
        self.pointing_events = []
        self.observation_events = []
        self.interaction_events = []
        self.movement_events = []
        self._movement_serial = 0
        self._presenter_move = None
        self._pointing_errors = []
        self._point_context = self._point_observed = None
        self._observation_context = self._observation_presentation = None
        self.ui_state = None
        self.final_evidence = {}
        self.logging_diagnostic = None
        if profile_logging:
            from screph_character.demos.robot_logging_diagnostic import LoggingDiagnostic
            self.logging_diagnostic = LoggingDiagnostic(self)
            self.parameters["profile_logging_navigation"] = True
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._advance)
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(10)
        self._cleanup_timer.timeout.connect(self._complete_cleanup)

    def start(self):
        self.output.mkdir(parents=True, exist_ok=False)
        self.ui_state = DemoUiState(self.host)
        self.host.showNormal()
        screen = self.host.screen().availableGeometry()
        self.host.resize(min(1280, screen.width()-40), min(820, screen.height()-60))
        self.host.move(screen.center()-self.host.rect().center())
        self.host.show()
        self.host.raise_()
        self.host.activateWindow()
        self.flow = self._journey()
        self.timer.start()

    def _settle(self, seconds):
        until = monotonic()+seconds
        return Wait(lambda: monotonic() >= until, until+10)

    def _wait_voice(self):
        yield Wait(lambda: not self.demo_narration.busy, monotonic()+35)
        if self.demo_narration.error:
            raise RuntimeError(self.demo_narration.error)

    def _advance(self):
        if self.done:
            return
        try:
            if self.recording is not None:
                self.recording.check()
            if self.actor is not None and self.actor.lip_sync is not None and self.actor.lip_sync.error:
                raise RuntimeError(self.actor.lip_sync.error)
            self._observe_pointing()
            if self.waiting is not None:
                if not self.waiting.predicate():
                    if monotonic() > self.waiting.deadline:
                        raise TimeoutError("Robot demonstration step timed out")
                    return
            self.waiting = next(self.flow)
        except StopIteration:
            self._finish()
        except Exception as exc:
            self._finish(str(exc), traceback.format_exc())

    def _capture(self, name, **data):
        image = capture_window(self.host).image
        path = self.output / (name+".png")
        if not image.save(str(path)):
            raise RuntimeError("Cannot save robot demonstration frame")
        self.evidence.append({"action": name, "time": self.clock.elapsed(),
                              "screenshot": str(path), **data})

    def _record_point(self, event, **details):
        context = self._point_context
        if context is None or self.actor is None or not isValid(self.actor):
            return
        sample = pointing_sample(self.actor, context["widget"], context["avoid"],
                                 expected_command_id=context["command_id"])
        sample.update(event=event, time=self.clock.elapsed(),
                      expected_command_id=context["command_id"], target_name=context["name"], **details)
        if self.demo_narration is not None:
            player = self.demo_narration.audio.player
            sample["audio"] = {"file": player.source().fileName(), "position_ms": player.position(),
                               "state": player.playbackState().name}
        self._append_interaction(sample)
        self.pointing_events.append(sample)
        state = self.actor.approach_state
        self._point_observed = (state.command_id, state.phase, state.outcome,
                                self.actor.motion_frame.flight_phase)
        # A bounded current receipt lets an operator time Stop without an IPC hook.
        if self.output.is_dir():
            (self.output / "active-point.json").write_text(
                json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")

    def _append_interaction(self, sample):
        if len(self.interaction_events) >= 160:
            raise RuntimeError("Character tour interaction evidence exceeded its finite limit")
        self.interaction_events.append(sample)

    def _record_observation(self, event):
        context = self._observation_context
        if context is None or self.actor is None or not isValid(self.actor):
            return
        sample = observation_sample(self.actor, context["widget"], context["avoid"],
                                    expected_command_id=context["command_id"])
        sample.update(event=event, time=self.clock.elapsed(),
                      expected_command_id=asdict(context["command_id"]), target_name=context["name"])
        self._append_interaction(sample)
        self.observation_events.append(sample)
        if self.output.is_dir():
            (self.output / "active-observation.json").write_text(
                json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")

    def _observation_changed(self, state):
        # Signal callbacks must finish stopping the presentation even when
        # diagnostics fail; report that failure through ordinary demo cleanup.
        try:
            self._record_observation("terminal" if state.phase in {"cancelled", "target_unavailable"}
                                     else "phase")
        except Exception as exc:
            self._pointing_errors.append("Observation evidence: " + str(exc))

    def _observe_pointing(self):
        if self._point_context is None or self.actor is None or not isValid(self.actor):
            return
        state = self.actor.approach_state
        key = (state.command_id, state.phase, state.outcome, self.actor.motion_frame.flight_phase)
        if key != self._point_observed:
            self._record_point("phase")

    def _require_point_ready(self, command_id):
        if isinstance(command_id, (ObservationId, ObservationState)) or type(command_id) is not int:
            raise RuntimeError("Read-only observation cannot authorize a navigation click")
        if self.actor is None or not isValid(self.actor):
            raise RuntimeError("Robot pointing actor is unavailable")
        # Resolve dynamic regions now, including the gap after the shared hold.
        self.actor._tick()
        if self.actor.observation_state.phase in {"acquiring", "observed"}:
            raise RuntimeError("Read-only observation cannot authorize a navigation click")
        state = self.actor.approach_state
        if state.command_id != command_id:
            raise RuntimeError("Robot pointing command was superseded")
        if not state.point_ready:
            raise RuntimeError("Robot could not point at the highlighted control: "
                               + str(state.outcome or state.phase))

    def _record_interruption(self):
        primary = sys.exception()
        try:
            self._record_point("interrupted")
        except Exception as diagnostic:
            self._pointing_errors.append("Pointing evidence: "+str(diagnostic))
            if primary is None:
                raise
            primary.add_note(self._pointing_errors[-1])

    def _point(self, widget, rectangle=None, *, avoid=(), target_name=""):
        target = Target(widget, rectangle)
        self.actor.advance_frame(0)
        self.actor.cancel_observation()
        self.actor.cancel_approach()
        self.cursor.set_pointer_mode("strict_point")
        self.cursor.point(lambda: target, round(self.timing.pointer_move*1000), reduced_motion=False)
        cursor_seconds = self.cursor.duration/1000
        command = approach_with_diagnostic(self, widget, region=rectangle,
                                          avoid=avoid, target_name=target_name,
                                          travel_seconds=min(.45, max(.2, cursor_seconds*.4)))
        command_id = command.command_id
        self._observation_context = None
        self._point_context = {"widget": widget, "avoid": tuple(avoid),
                               "command_id": command_id,
                               "name": target_name or widget.objectName() or type(widget).__name__}
        completed = False
        presentation_deadline = monotonic() + cursor_seconds

        def finished():
            state = self.actor.approach_state
            return (state.command_id != command_id
                    or state.phase in {"ready", "cancelled", "rejected"}
                    or monotonic() >= presentation_deadline)

        try:
            self._record_point("request")
            if not command.accepted:
                self._require_point_ready(command_id)
            self.actor.raise_()
            yield Wait(finished, presentation_deadline)
            state = self.actor.approach_state
            if state.command_id != command_id or state.phase in {"cancelled", "rejected"}:
                self._require_point_ready(command_id)
            self._record_point("ready" if state.point_ready else "cursor_arrived")
            remaining = max(0., (self.cursor.duration-self.cursor.clock.elapsed())/1000)
            if remaining:
                yield self._settle(remaining)
                state = self.actor.approach_state
                if state.command_id != command_id or state.phase in {"cancelled", "rejected"}:
                    self._require_point_ready(command_id)
            self.cursor.finish_point()
            self.actor.raise_()
            # The shared click gesture owns the one before-click hold.
            completed = True
            return command_id
        finally:
            if not completed and self.actor is not None and isValid(self.actor):
                self.actor.cancel_approach(command_id)
                self._record_interruption()

    def _observe(self, widget, rectangle=None, *, avoid=(), target_name=""):
        """Show a field without attempting contact or dispatching any input."""
        self.cursor.stop()
        if self._observation_presentation is None:
            self._observation_presentation = ObservationPresentation(
                self.actor, self.cursor, self._observation_changed, self)
        command = self.actor.observe_widget(widget, region=rectangle, avoid=avoid)
        command_id = command.command_id
        self._point_context = self._point_observed = None
        self._observation_context = {"widget": widget, "avoid": tuple(avoid),
                                     "command_id": command_id,
                                     "name": target_name or widget.objectName() or type(widget).__name__}
        completed = False
        presentation_deadline = monotonic() + self.timing.pointer_move

        def finished():
            state = self.actor.observation_state
            return (state.command_id != command_id or state.phase != "acquiring"
                    or monotonic() >= presentation_deadline)

        def require_observed():
            self.actor.advance_frame(0)
            state = self.actor.observation_state
            if state.command_id != command_id or state.phase != "observed":
                raise RuntimeError("Robot read-only observation unavailable: "
                                   + str(state.reason or state.phase))

        try:
            self._record_observation("request")
            if command.phase in {"cancelled", "target_unavailable"}:
                require_observed()
            self._observation_presentation.start(command_id, round(self.timing.pointer_move * 1000))
            yield Wait(finished, presentation_deadline)
            require_observed()
            self._record_observation("observed")
            # Gaze may settle before the stock cursor has finished its smooth
            # travel. Retain the same gesture budget instead of jumping early.
            remaining = max(0., (self.cursor.duration - self.cursor.clock.elapsed()) / 1000)
            if remaining:
                yield self._settle(remaining)
                require_observed()
            self.cursor.finish_point()
            self.actor.raise_()
            yield self._settle(self.timing.before_click)
            require_observed()
            completed = True
            return command_id
        finally:
            if not completed and self.actor is not None and isValid(self.actor):
                self.actor.cancel_observation(command_id)

    def _click_navigation(self, widget, rectangle, *, target_name, on_clicked=None):
        command_id = None
        clicked = False
        diagnostic = self.logging_diagnostic
        if diagnostic is not None and target_name != diagnostic.TARGET:
            diagnostic = None

        def move(target):
            nonlocal command_id
            if diagnostic is not None:
                diagnostic.start()
            command_id = yield from self._point(target, rectangle, target_name=target_name)
            if self.output.is_dir():
                self._capture(target_name.replace(".", "-")+"-ready", command_id=command_id)

        def position():
            return rectangle().center()

        def before_press():
            self._require_point_ready(command_id)
            self._record_point("press_ready")

        def before_release():
            self._require_point_ready(command_id)
            self._record_point("release_ready")

        def after_click():
            nonlocal clicked
            if diagnostic is not None:
                diagnostic.revoke("after_click_without_release_boundary")
            # The shared gesture may finish after destruction of its pressed
            # viewport. A missing target is never a completed navigation.
            if not isValid(widget):
                raise RuntimeError("Robot navigation click did not complete: target destroyed")
            clicked = True
            if on_clicked is not None:
                on_clicked()

        observer = NavigationInputEvidence(widget, self._record_point, self)
        try:
            yield from click_widget(self, widget, move=move, position=position,
                                    before_press=before_press, before_release=before_release,
                                    after_click=after_click)
            if not clicked and not self.cancel_requested and not self.done:
                raise RuntimeError("Robot navigation click did not complete")
        finally:
            if diagnostic is not None:
                diagnostic.revoke("navigation_closed")
            observer.close()
            if not clicked and command_id is not None and self.actor is not None and isValid(self.actor):
                self.actor.cancel_approach(command_id)
                self._record_interruption()
            if observer.errors:
                message = "Navigation evidence failed: " + "; ".join(observer.errors)
                self._pointing_errors.append(message)
                primary = sys.exception()
                if primary is None:
                    raise RuntimeError(message)
                primary.add_note(message)

    def _move_presenter(self):
        """One ordinary tray-scene walk with its own finite movement receipt."""
        if self._presenter_move is not None:
            raise RuntimeError("The tray presenter movement was already requested")
        self._movement_serial += 1
        self._presenter_move = PresenterMove(
            self, PresenterMoveId(self._movement_serial), narration_asset(TRAY, root=NARRATION_ROOT))
        return (yield from self._presenter_move.run(Wait))

    def _navigate(self, attr):
        nav = self.host.nav_list
        row = next(row for row, (_item, index) in enumerate(self.host._nav_items)
                   if index is not None and self.host._page_specs[index]["attr"] == attr)
        item = nav.item(row)
        nav.scrollToItem(item)
        yield self._settle(.2)
        rect = lambda: nav.visualItemRect(item)

        previous_row = nav.currentRow()
        expected = None

        def enter_scene():
            nonlocal expected
            expected = getattr(self.host, attr, None)
            if expected is None or self.host.pages.currentWidget() is not expected:
                raise AssertionError("Navigation did not open " + attr)
            if self.ui_state is not None:
                self.ui_state.watch_page(attr, expected)
            entrance = QPointF(640, 200) if attr == "tray_app_tab" else QPointF(self.host.width()*.72, 200)
            if not self.actor.relocate_to(entrance, seconds=min(.5, self.timing.feedback), style="teleport"):
                raise RuntimeError("Character scene entrance is obstructed")
            self.actor.records.append({"scene_entry": attr, "transition": "crt"})

        try:
            yield from self._click_navigation(nav.viewport(), rect, target_name="nav."+attr,
                                              on_clicked=enter_scene)
        except BaseException:
            # QListWidget selects on press. Roll back that tentative selection
            # after shared finally releases an interrupted held gesture.
            if isValid(nav):
                nav.setCurrentRow(previous_row)
            raise
        # CRT travel fits inside shared click feedback; no extra scene wait.
        self.actor._tick()
        self._capture("opened-"+attr, page=attr, navigation_label=item.text())
        return expected

    def _journey(self):
        yield self._settle(.6)
        self.cursor = RobotCursor(self.host, timing=self.timing)
        self.actor = RobotActor(self.host)
        self.actor.show()
        self.recording = RobotRecording(self, video=True,
            viewport=(self.host.width()//2*2, self.host.height()//2*2), fps=24)
        self.demo_narration = DemoNarration(self, asset_directory=NARRATION_ROOT,
                                            text_resolver=lambda text, locale: text)
        self.actor.bind_audio(self.demo_narration.audio.player,
            [narration_asset(text, root=NARRATION_ROOT) for text in (INTRO, TRAY, LOGGING)])

        self.intro = QFrame(self.host)
        self.intro.setObjectName("robotDemoIntroduction")
        self.intro.setAutoFillBackground(True)
        self.intro.setFrameShape(QFrame.Shape.StyledPanel)
        self.intro.setGeometry(self.host.width()//2-360, 145, 720, 450)
        layout = QVBoxLayout(self.intro)
        layout.setContentsMargins(36, 28, 36, 28)
        title = QLabel(self.tr("Робот Screph"), self.intro)
        font = title.font(); font.setPointSize(29); font.setBold(True); title.setFont(font)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel(self.tr("Короткая прогулка по Screph"), self.intro)
        font = subtitle.font(); font.setPointSize(15); subtitle.setFont(font)
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title); layout.addWidget(subtitle); layout.addStretch(1)
        self.intro.show()
        self.actor.place(QPointF(self.host.width()/2, 460))
        self.actor.raise_()
        self.recording.start_step({"id": "introduction"}, INTRO, record=True)
        self.demo_narration.play(INTRO)
        self.actor.wave(3.2)
        yield self._settle(1.4)
        self._capture("01-wave", speech_text=INTRO)
        yield from self._wait_voice()
        self.intro.hide()

        self.recording.start_step({"id": "tray"}, TRAY, record=True)
        page = yield from self._navigate("tray_app_tab")
        self.demo_narration.play(TRAY)
        yield from self._observe(page.autostart_checkbox,
                               avoid=(page.autostart_label, page.save_dir_label),
                               target_name="tray_app_tab.autostart_checkbox")
        self._capture("02-autostart", speech_text=TRAY, target="autostart_checkbox")
        yield self._settle(1.2)
        yield from self._observe(page.save_dir_edit,
                               avoid=(page.save_dir_label, page.autostart_label,
                                      page.hotkey_label, page.save_dir_button),
                               target_name="tray_app_tab.save_dir_edit")
        self._capture("03-save-folder", speech_text=TRAY, target="save_dir_edit")
        yield from self._wait_voice()

        self.recording.start_step({"id": "diagnostics"}, LOGGING, record=True)
        page = yield from self._navigate("logging_settings_tab")
        self.demo_narration.play(LOGGING)
        yield from self._observe(page.root_level_combo,
                               avoid=(page.root_level_label, page.log_to_file_checkbox,
                                      page.console_enabled_checkbox),
                               target_name="logging_settings_tab.root_level_combo")
        self._capture("04-log-level", speech_text=LOGGING, target="root_level_combo",
                      current_level=page.root_level_combo.currentText())
        yield from self._wait_voice()

        self.recording.start_step({"id": "farewell"}, "", record=True)
        self.cursor.stop()
        self.actor.relocate_to(QPointF(self.host.width()-210, self.host.height()-230), seconds=.5)
        # Travel shares the existing farewell hold rather than adding a busy wait.
        yield self._settle(.5)
        self.actor._tick()
        self.actor.gesture("thumbs_up", self.timing.result_hold)
        yield self._settle(.2)
        self._capture("05-finish")
        yield self._settle(self.timing.result_hold-.7)

    def cancel(self):
        self.cancel_requested = True
        self._finish("Demonstration cancelled")

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self._finish_error, self._finish_details = error, details
        self._cleanup_errors = list(self._pointing_errors)
        # Disable diagnostics even if closing the navigation generator fails.
        # On Stop this marks a truncated interval before cleanup releases input.
        if self.logging_diagnostic is not None:
            self.logging_diagnostic.revoke("scenario_finish")
        self._robot_commands = list(self.actor.records) if self.actor is not None else []
        for name, callback in [
                ("flow", lambda: self.flow.close() if self.flow else None),
                ("actor", lambda: self.actor.stop() if self.actor is not None and isValid(self.actor) else None),
                ("observation", lambda: self._observation_presentation.close()
                 if self._observation_presentation is not None else None),
                ("cursor", lambda: self.cursor.stop() if self.cursor is not None and isValid(self.cursor) else None),
                ("intro", lambda: self.intro.hide() if self.intro is not None and isValid(self.intro) else None),
                ("narration", lambda: self.demo_narration.stop() if self.demo_narration else None),
                ("recording", lambda: self.recording.close() if self.recording else None)]:
            try:
                callback()
            except Exception as exc:
                self._cleanup_errors.append(name+": "+str(exc))
        self._cleanup_errors.extend(message for message in self._pointing_errors
                                    if message not in self._cleanup_errors)
        self.flow = self.waiting = self._point_context = self._observation_context = None
        self._observation_presentation = None
        if self.ui_state is not None:
            try:
                self._cleanup_errors.extend(self.ui_state.restore())
            except Exception as exc:
                self._cleanup_errors.append("restore: "+str(exc))
        self._cleanup = {"stopped_resources": stopped_resources(self.actor, self.cursor, self.intro)}
        resources = self._cleanup["stopped_resources"]
        if (any(any(value.values()) for value in (resources["actor"], resources["cursor"])
                if value is not None) or resources["intro_visible"]):
            self._cleanup_errors.append("Presentation resources remain active after stop")
        self._cleanup_capture("cleanup-before-dispose")
        self._save_cleanup_json("cleanup-evidence.json", self._cleanup)
        self._owned_cleanup = {"actor": self.actor, "cursor": self.cursor, "intro": self.intro}
        for value in self._owned_cleanup.values():
            if value is not None and isValid(value):
                value.deleteLater()
        self.actor = self.cursor = self.intro = None
        self._cleanup_deadline = monotonic()+1
        # Leave Qt ownership intact: finish only after deferred destruction,
        # while the managed main window is still available for evidence.
        self._cleanup_timer.start()

    def _save_cleanup_json(self, name, data):
        try:
            (self.output/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self._cleanup_errors.append(name+": "+str(exc))

    def _cleanup_capture(self, name):
        if not isValid(self.host):
            self._cleanup_errors.append(name+": main window was destroyed")
            return
        try:
            self._capture(name)
        except Exception as exc:
            self._cleanup_errors.append(name+": "+str(exc))

    def _complete_cleanup(self):
        disposed = {name: value is None or not isValid(value)
                    for name, value in self._owned_cleanup.items()}
        if not all(disposed.values()) and monotonic() < self._cleanup_deadline:
            return
        self._cleanup_timer.stop()
        if not all(disposed.values()):
            self._cleanup_errors.append("Owned presentation objects did not finish destruction")
        self._cleanup["disposed"] = disposed
        self._owned_cleanup.clear()
        try:
            ui_state = self.ui_state.evidence() if self.ui_state is not None else None
            if ui_state is not None and (ui_state["settings_changed"] or ui_state["differences"]
                                         or ui_state["restoration_errors"]):
                self._cleanup_errors.append("UI state differs after restoration")
        except Exception as exc:
            ui_state = None
            self._cleanup_errors.append("state evidence: "+str(exc))
        if self.logging_diagnostic is not None:
            self.logging_diagnostic.save_after_cleanup()
            receipt = self.logging_diagnostic.receipt()
            if receipt["error"]:
                self._cleanup_errors.append("logging diagnostic: "+receipt["error"])
        self._cleanup_capture("restored-ui")
        self._cleanup["screenshot"] = next((item["screenshot"] for item in self.evidence
                                             if item["action"] == "restored-ui"), None)
        self._save_cleanup_json("lip-sync.json", {
            "method": "PCM energy and spectrum, synchronized to QMediaPlayer",
            "phoneme_recognition": False, "samples": self.lip_samples,
        })
        self._save_cleanup_json("pointing-events.json", {"events": self.pointing_events})
        self._save_cleanup_json("observation-events.json", {"events": self.observation_events})
        self._save_cleanup_json("movement-events.json", {"events": self.movement_events})
        self._save_cleanup_json("interaction-events.json", {"events": self.interaction_events})
        self._cleanup["status"] = "failed" if self._cleanup_errors else "passed"
        self._save_cleanup_json("cleanup-evidence.json", self._cleanup)
        error = self._finish_error or "; ".join(self._cleanup_errors)
        report = {"status": "failed" if error else "passed", "error": error,
                  "scenario_id": self.scenario_id, "scope": "Screph character demonstration",
                  "acceptance_contract": "S0-budgeted-character-v2",
                  "expected_interactions": {"strict_navigation": 2, "read_only_fields": 3,
                                            "scene_crt_transitions": 2},
                  "steps": self.evidence, "robot_commands": self._robot_commands,
                  "cleanup_errors": self._cleanup_errors, "cleanup": self._cleanup,
                  "ui_state": ui_state, "settings_changed": ui_state["settings_changed"] if ui_state else None,
                  "pointing_trace": str(self.output/"pointing-events.json"),
                  "observation_trace": str(self.output/"observation-events.json"),
                  "movement_trace": str(self.output/"movement-events.json"),
                  "interaction_trace": str(self.output/"interaction-events.json"),
                  "lip_sync_trace": str(self.output/"lip-sync.json"),
                  "movie_manifest": str(self.output/"movie.json")}
        if self.logging_diagnostic is not None:
            report["logging_diagnostic"] = self.logging_diagnostic.receipt()
        self._save_cleanup_json("tour-report.json", report)
        if self._cleanup_errors:
            report["status"] = "failed"
            report["error"] = error = error or "; ".join(self._cleanup_errors)
            self._cleanup["status"] = "failed"
        self.final_evidence = report
        if error:
            self.failed.emit(error, self._finish_details)
        else:
            self.completed.emit(report)
