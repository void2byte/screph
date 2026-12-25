"""Small finite playback over one isolated CV owner; no synthetic input events."""
from __future__ import annotations
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.utils.roi import numpy_mask_to_qimage
from ui_common.demo_timing import DemoTiming


class DemoPlayback(QObject):
    changed = Signal()
    result_captured = Signal(object, object)

    def __init__(self, panel, exercise, cursor, reveal, parent):
        super().__init__(parent)
        self.panel, self.exercise = panel, exercise
        self.cursor, self.reveal = cursor, reveal
        self.steps = (("mode", None), ("method", None), ("defaults", None),
                      *(("parameter", pair) for pair in exercise.initial_params), ("calculate", "first"),
                      *(("parameter", pair) for pair in exercise.changed_params), ("calculate", "repeat"))
        self.state = "idle"
        self.index = 0
        self.speed = 1.0
        self.action_pause_percent = 100
        self.timing_overrides = {}
        self.timing_override_reason = ""
        self.reduced_motion = True
        self.pending = None
        self.results = []
        self.narration = None
        self.narration_texts = None
        self.presentation_text = ""
        self.trace = None
        self._step_started = 0.0
        self._narration_generation = 0
        self._narration_slot = None
        self._resume_narration = False
        self._paused_narration_state = "narrating"
        self._paused_narration_continuation = None
        self._phase = None
        self._phase_remaining_ms = 0
        self._step_action_done = False
        self._step_narration_done = False
        self._narration_deadline = QTimer(self)
        self._narration_deadline.setSingleShot(True)
        self._narration_deadline.setInterval(240_000)
        self._narration_deadline.timeout.connect(self._narration_timed_out)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance_phase)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.setInterval(30_000)
        self.deadline.timeout.connect(self._failed)
        panel.context_ports.jobs.completed.connect(self._completed)

    def set_narration(self, narration, texts) -> None:
        self._stop_narration()
        self.narration, self.narration_texts = narration, texts

    def play(self):
        if self.state in {"running", "narrating", "finishing"}:
            return
        if self.state == "paused":
            resume_narration = self._resume_narration
            self._resume_narration = False
            self.state = self._paused_narration_state
            self.cursor.resume()
            if resume_narration:
                self.narration.resume()
                self._narration_deadline.start()
            if self._paused_narration_continuation is not None:
                continuation, self._paused_narration_continuation = self._paused_narration_continuation, None
                self.state = "running"
                continuation()
            self._resume_phase()
            self.changed.emit()
            self._continue_step()
            return
        if self.panel.context_ports.jobs.is_running:
            return
        self.index = 0
        self.results.clear()
        self.state = "running"
        self._narrate(self.narration_texts["introduction"] if self.narration_texts else "", self._present)

    def pause(self):
        if self.state not in {"running", "narrating", "finishing"}:
            return
        if self.timer.isActive():
            self._phase_remaining_ms = max(1, self.timer.remainingTime())
        self.timer.stop()
        self.cursor.pause()
        self._paused_narration_state = self.state
        self._resume_narration = self.narration is not None and self.narration.busy
        if self._resume_narration:
            self.narration.pause()
            self._narration_deadline.stop()
        self.state = "paused"
        self.changed.emit()

    def stop(self, state="stopped"):
        self.timer.stop()
        self.deadline.stop()
        self._narration_deadline.stop()
        self.cursor.stop()
        self._stop_narration()
        self.pending = None
        self._phase = None
        self._phase_remaining_ms = 0
        self.panel.context_ports.jobs.cancel("CV demonstration stopped")
        self.state = state
        self.changed.emit()

    def takeover(self):
        if self.state in {"running", "narrating", "finishing", "paused"}:
            self.stop("manual")

    def _failed(self):
        self.stop("error")

    def _stop_narration(self):
        self._narration_generation += 1
        self._resume_narration = False
        self._paused_narration_continuation = None
        self._narration_deadline.stop()
        if self.narration is None:
            return
        if self._narration_slot is not None:
            try:
                self.narration.finished.disconnect(self._narration_slot)
            except (RuntimeError, TypeError):
                pass
            self._narration_slot = None
        if self.narration.busy:
            self.narration.stop()

    def _narrate(self, text, continuation, *, state="narrating"):
        if self.narration is None or not text:
            continuation()
            return
        self._narration_generation += 1
        generation = self._narration_generation
        self.presentation_text = text
        self.state = state
        def finished():
            if generation != self._narration_generation or self.state not in {"narrating", "finishing", "paused"}:
                return
            try:
                self.narration.finished.disconnect(finished)
            except (RuntimeError, TypeError):
                pass
            self._narration_slot = None
            self._narration_deadline.stop()
            if self.narration.error:
                self._failed()
                return
            if self.state == "paused":
                self._resume_narration = False
                self._paused_narration_continuation = continuation
                return
            self.state = "running"
            continuation()
        self._narration_slot = finished
        self.narration.finished.connect(finished)
        try:
            self.narration.play(text)
        except Exception:
            self._failed()
            return
        self._narration_deadline.start()
        self.changed.emit()

    def _narration_timed_out(self):
        if self._narration_slot is not None:
            self._failed()

    def target(self):
        if self.index >= len(self.steps):
            return self.panel.preview
        action, value = self.steps[self.index]
        if action == "mode":
            return self.panel.mode_box
        if action == "method":
            return self.panel.single_method_box
        if action == "defaults":
            return self.panel.reset_btn
        if action == "parameter":
            return self.panel.method_params_editor.parameter_widget(value[0])
        return self.panel.apply_now_btn

    def _present(self):
        if self.index >= len(self.steps):
            self.cursor.stop()
            self._narrate(self.narration_texts["complete"] if self.narration_texts else "", self._complete,
                          state="finishing")
            return
        target = self.target()
        if target is None:
            self._failed()
            return
        self._step_started = monotonic()
        action, value = self.steps[self.index]
        if self.trace is not None:
            self.trace("practice_action_start", action=action, value=value, action_index=self.index + 1)
        self.reveal(target)
        self._step_action_done = False
        self._step_narration_done = False
        # Begin the explanation and the visible action together.  The next
        # step is gated below until both have completed, so clips never overlap.
        self._narrate_step(self.narration_texts["step"](self.steps[self.index]) if self.narration_texts else "")
        if self.state == "running":
            self._start_step_presentation()

    def _narrate_step(self, text):
        if self.narration is None or not text:
            self._step_narration_done = True
            return
        self._narration_generation += 1
        generation = self._narration_generation
        self.presentation_text = text

        def finished():
            if generation != self._narration_generation or self.state not in {"running", "paused"}:
                return
            try:
                self.narration.finished.disconnect(finished)
            except (RuntimeError, TypeError):
                pass
            self._narration_slot = None
            self._narration_deadline.stop()
            if self.narration.error:
                self._failed()
                return
            self._step_narration_done = True
            if self.state == "running":
                self._continue_step()

        self._narration_slot = finished
        self.narration.finished.connect(finished)
        try:
            self.narration.play(text)
        except Exception:
            self._failed()
            return
        self._narration_deadline.start()
        self.changed.emit()

    def _finish_step(self):
        self._step_action_done = True
        if self.trace is not None:
            self.trace("practice_action_end", action_index=self.index + 1,
                       duration_s=round(monotonic() - self._step_started, 3))
        self._continue_step()

    def _continue_step(self):
        if self.state == "running" and self._step_action_done and self._step_narration_done:
            self.index += 1
            self._present()

    def _start_step_presentation(self):
        if self.state != "running":
            return
        target = self.target()
        if target is None:
            self._failed()
            return
        timing = self._timing()
        self.cursor.timing = timing
        with self.cursor.intent("click", identity=("practice", self.index),
                lead_seconds=timing.before_click, action_seconds=timing.click_hold+timing.feedback):
            travel_ms = self.cursor.point(self.target, self._ms(timing.pointer_move),
                                          reduced_motion=self.reduced_motion)
        if self.trace is not None:
            self.trace("practice_pointer_start", action_index=self.index + 1,
                       target=target.objectName() or type(target).__name__, planned_s=round(travel_ms / 1000, 3))
        self._start_phase("travel", round(travel_ms))
        self.changed.emit()

    @staticmethod
    def _ms(seconds):
        return max(1, round(seconds * 1000))

    def _timing(self):
        timing = DemoTiming.for_pace(
            "natural", speed_percent=round(self.speed * 100),
            action_pause_percent=self.action_pause_percent)
        if self.timing_overrides:
            timing = timing.with_overrides(reason=self.timing_override_reason, **self.timing_overrides)
        return timing

    def set_timing_overrides(self, durations, *, reason):
        """Absolute authored presentation seconds after native speed scaling."""
        allowed = {"pointer_move", "before_click", "click_hold", "feedback", "drag", "scroll"}
        if set(durations) - allowed:
            raise ValueError("Unknown practice presentation duration")
        if durations:
            self._timing().with_overrides(reason=reason, **durations)
        self.timing_overrides = dict(durations)
        self.timing_override_reason = reason if durations else ""
        self.cursor.timing = self._timing()

    def _start_phase(self, phase, duration_ms):
        self._phase = phase
        self._phase_remaining_ms = max(1, round(duration_ms))
        if self.state == "running":
            self.timer.start(self._phase_remaining_ms)

    def _resume_phase(self):
        if self.state != "running" or self._phase is None or self.timer.isActive():
            return
        target = self.target()
        if target is None:
            self._failed()
            return
        if self._phase == "travel":
            timing = self._timing()
            with self.cursor.intent("click", identity=("practice", self.index),
                    lead_seconds=timing.before_click, action_seconds=timing.click_hold+timing.feedback):
                self.cursor.point(self.target, self._phase_remaining_ms,
                                  reduced_motion=self.reduced_motion, adaptive=False)
        self.timer.start(max(1, self._phase_remaining_ms))

    def _advance_phase(self):
        if self.state != "running":
            return
        phase = self._phase
        self._phase = None
        self._phase_remaining_ms = 0
        if phase == "travel":
            if self.trace is not None:
                self.trace("practice_pointer_end", action_index=self.index + 1)
            self._start_phase("before_action", self._ms(self._timing().before_click))
        elif phase == "before_action":
            self._execute()
        elif phase == "feedback":
            self._finish_step()

    def _complete(self):
        if self.state == "running":
            self.state = "complete"
            self.changed.emit()

    def _execute(self):
        if self.state != "running":
            return
        action, value = self.steps[self.index]
        target = self.target()
        if target is None or not target.isVisible():
            self._failed()
            return
        self.cursor.click_pulse()
        if action in {"mode", "method"}:
            desired = "single_method" if action == "mode" else self.exercise.method_id
            index = target.findData(desired, MODE_KEY_ROLE)
            if index < 0:
                self._failed()
                return
            target.setCurrentIndex(index)
        elif action == "defaults":
            self.panel.method_params_editor.reset_to_defaults()
        elif action == "parameter":
            # The same parameter owner used by the editor; the cursor is decorative.
            self.cursor.key_pulse(str(value[1]))
            self.panel.method_params_editor.update_params(dict([value]))
        else:
            if self.panel.context_ports.jobs.is_running:
                self._failed()
                return
            self.panel.apply()
            self.pending = self.panel.context_ports.jobs.active_request
            if self.pending is None:
                self._failed()
            else:
                if self.trace is not None:
                    self.trace("practice_compute_start", action_index=self.index + 1)
                self.deadline.start()
            return
        self._schedule_feedback(action)

    def _schedule_feedback(self, action):
        if self.state not in {"running", "paused"}:
            return
        timing = self._timing()
        if action == "parameter":
            duration = max(timing.click_pulse, timing.key_hold + timing.key_feedback)
        else:
            duration = max(timing.click_pulse, timing.click_hold + timing.feedback)
        self._start_phase("feedback", self._ms(duration))

    def _completed(self, request, result, publication):
        del result
        if request is not self.pending or self.pending is None:
            return
        self.pending = None
        self.deadline.stop()
        receipt = self.panel.current_result_receipt()
        if (not publication or not publication.accepted or receipt is None
                or receipt.method_id != self.exercise.method_id):
            self._failed()
            return
        self.results.append(receipt)
        if self.trace is not None:
            self.trace("practice_compute_end", action_index=self.index + 1)
        self.result_captured.emit(receipt, numpy_mask_to_qimage(self.panel.last_mask))
        self._schedule_feedback("calculate")
        self.changed.emit()

    def close(self):
        self.stop("closed")
        self.panel.context_ports.jobs.completed.disconnect(self._completed)
