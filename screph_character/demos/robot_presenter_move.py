"""One narrated presenter leg through the existing actor motion controller."""
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import sys
from time import monotonic

from PySide6.QtCore import QPointF
from PySide6.QtMultimedia import QMediaPlayer
from shiboken6 import isValid


@dataclass(frozen=True)
class PresenterMoveId:
    """Consumer receipt identity; it cannot authorize a navigation click."""

    serial: int


class PresenterMove:
    ENTRY = QPointF(320, 200)
    GOAL = QPointF(640, 200)
    SPEED = 100.
    AUDIO_TIMEOUT = 10.
    MOVE_TIMEOUT = 20.
    TOLERANCE = 1e-5

    def __init__(self, execution, command_id, expected_file):
        self.execution, self.command_id = execution, command_id
        self.actor = execution.actor
        self.expected_file = Path(expected_file).resolve()
        self.phase = "waiting_audio"
        self.active = True
        self.path = []
        self.witness = []
        self._segments = ()
        self._requested_at = execution.clock.elapsed()
        self._started_at = None
        self.reason = None

    @staticmethod
    def _close(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1]) <= PresenterMove.TOLERANCE

    def _position(self):
        return ([self.actor.robot.x(), self.actor.robot.y()]
                if isValid(self.actor) else None)

    def _audio(self):
        player = self.execution.demo_narration.audio.player
        return {"file": player.source().toLocalFile(), "position_ms": player.position(),
                "state": player.playbackState().name}

    def _sample(self):
        return {"time": self.execution.clock.elapsed(), "position": self._position(),
                "audio": self._audio(),
                "engine_busy": bool(isValid(self.actor) and self.actor.motion.busy)}

    def _receipt(self, event):
        engine = self.actor.motion if isValid(self.actor) else None
        busy = bool(engine is not None and engine.busy)
        sample = self._sample()
        audio = sample["audio"]
        current_speech = (Path(audio["file"]).resolve() == self.expected_file
                          and audio["state"] == QMediaPlayer.PlaybackState.PlayingState.name
                          and bool(self.witness)
                          and audio["position_ms"] >= self.witness[-1]["audio"]["position_ms"])
        return {"kind": "presenter_move", "contract": "presenter-move-v1",
                "command_id": asdict(self.command_id), "event": event,
                "phase": self.phase, "reason": self.reason,
                "request": {"entry": [320., 200.], "goal": [640., 200.], "speed": self.SPEED},
                "path": self.path, "engine_busy": busy,
                "engine_goal": [engine.goal.x, engine.goal.y] if engine and engine.goal else None,
                "engine_reached": bool(engine is not None and engine.reached),
                "actual_goal_reached": self._close(sample["position"], [640., 200.])
                if sample["position"] is not None else False,
                "motion_speech_witness": len(self.witness) == 2,
                "witness": list(self.witness),
                "cancel_ready": (self.phase == "moving" and busy and len(self.witness) == 2
                                 and current_speech),
                **sample}

    def _publish(self, receipt):
        output = self.execution.output
        if output.is_dir():
            temporary = output / "active-presenter-move.tmp.json"
            temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(output / "active-presenter-move.json")

    def _record(self, event):
        receipt = self._receipt(event)
        self.execution._append_interaction(receipt)
        self.execution.movement_events.append(receipt)
        self._publish(receipt)

    def _finish(self, phase, reason=None):
        if not self.active:
            return
        self.active = False
        self.phase, self.reason = phase, reason
        self._record("terminal")

    def _fail(self, reason, *, cancelled=False):
        failure = RuntimeError("Presenter movement failed: " + reason)
        try:
            self._finish("cancelled" if cancelled else "rejected", reason)
        except Exception as diagnostic:
            message = "Presenter movement evidence: " + str(diagnostic)
            self.execution._pointing_errors.append(message)
            failure.add_note(message)
        raise failure

    def _check_audio(self):
        narration = self.execution.demo_narration
        if narration.error:
            self._fail("narration_error: " + str(narration.error))
        audio = self._audio()
        if Path(audio["file"]).resolve() != self.expected_file:
            self._fail("narration_superseded")
        return audio

    def _audio_ready(self):
        audio = self._check_audio()
        if not self.execution.demo_narration.busy:
            self._fail("narration_stopped_before_movement")
        if (audio["state"] == QMediaPlayer.PlaybackState.PlayingState.name
                and audio["position_ms"] > 0):
            return True
        if self.execution.clock.elapsed() - self._requested_at > self.AUDIO_TIMEOUT:
            self._fail("narration_start_timeout")
        return False

    def _start(self):
        actor = self.actor
        if not isValid(actor) or not actor.isVisible() or not actor.power.powered:
            self._fail("actor_unavailable", cancelled=True)
        if not self._close(self._position(), [320., 200.]):
            self._fail("scene_entry_not_reached")
        self.execution.cursor.stop()
        self.execution._point_context = self.execution._point_observed = None
        actor.walk_to(QPointF(self.GOAL), speed=self.SPEED)
        engine = actor.motion
        self._segments = tuple(engine.segments)
        self.path = [asdict(segment) for segment in self._segments]
        expected = actor._feet(self.GOAL)
        if engine.blocked:
            self._fail("blocked")
        if engine.goal is None or not self._close([engine.goal.x, engine.goal.y], [expected.x, expected.y]):
            self._fail("goal_adjusted")
        if not self._segments:
            self._fail("empty_path")
        if (not self._close([self._segments[0].start.x, self._segments[0].start.y],
                            [engine.position.x, engine.position.y])
                or not self._close([self._segments[-1].end.x, self._segments[-1].end.y],
                                   [expected.x, expected.y])):
            self._fail("path_goal_not_accepted")
        self.phase = "moving"
        self._started_at = self.execution.clock.elapsed()
        self._record("start")
        self._witness_sample()

    def _witness_sample(self):
        if len(self.witness) == 2:
            return
        sample = self._sample()
        if (not sample["engine_busy"]
                or sample["audio"]["state"] != QMediaPlayer.PlaybackState.PlayingState.name
                or sample["audio"]["position_ms"] <= 0):
            return
        if self.witness:
            before = self.witness[0]
            if (sample["time"] - before["time"] < .1
                    or self._close(sample["position"], before["position"])
                    or sample["audio"]["position_ms"] <= before["audio"]["position_ms"]):
                return
        self.witness.append(sample)
        self._record("sample")

    def _progress(self):
        actor = self.actor
        if (self.execution.cancel_requested or self.execution.done or not isValid(actor)
                or not actor.isVisible() or not actor.power.powered):
            self._fail("stopped", cancelled=True)
        self._check_audio()
        engine = actor.motion
        expected = actor._feet(self.GOAL)
        if engine.goal is None:
            self._fail("stopped", cancelled=True)
        if not self._close([engine.goal.x, engine.goal.y], [expected.x, expected.y]):
            self._fail("goal_superseded", cancelled=True)
        if engine.blocked:
            self._fail("blocked")
        remaining = tuple(engine.segments)
        if remaining and not any(
                len(remaining) == len(self._segments[index:])
                and all(a is b for a, b in zip(remaining, self._segments[index:]))
                for index in range(len(self._segments))):
            self._fail("path_superseded", cancelled=True)
        self._witness_sample()
        if not engine.busy:
            if not engine.reached or not self._close(self._position(), [640., 200.]):
                self._fail("goal_not_reached")
            if len(self.witness) != 2:
                self._fail("motion_speech_unproven")
            self._finish("reached")
            return True
        if self.execution.clock.elapsed() - self._started_at > self.MOVE_TIMEOUT:
            self._fail("movement_timeout")
        self._publish(self._receipt("progress"))
        return False

    def run(self, wait_type):
        try:
            self._record("request")
            yield wait_type(self._audio_ready, monotonic() + self.AUDIO_TIMEOUT + 1)
            if not self._audio_ready():
                self._fail("narration_not_playing")
            self._start()
            yield wait_type(self._progress, monotonic() + self.MOVE_TIMEOUT + 1)
            if not self._progress():
                self._fail("goal_not_reached")
            return self.command_id
        finally:
            primary = sys.exception()
            try:
                if self.active:
                    self._finish("cancelled", "flow_closed")
            except Exception as diagnostic:
                message = "Presenter movement evidence: " + str(diagnostic)
                self.execution._pointing_errors.append(message)
                if primary is None:
                    raise
                primary.add_note(message)
            finally:
                if self.phase != "reached" and isValid(self.actor):
                    self.actor.motion.stop()
                    self.actor.motion_frame = self.actor.motion.frame
