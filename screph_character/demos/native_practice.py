"""Character lifecycle for CV practice opened directly in the application."""
from contextlib import ExitStack

from PySide6.QtCore import QObject, Slot

from application_test_lab.demonstration_preferences import DemonstrationPreferences
from application_test_lab.execution import ScenarioExecution
from application_test_lab.guided_tour.clock import ActiveClock
from .companion import attach_character


class _PracticeExecution(ScenarioExecution):
    def __init__(self, dialog, parent):
        super().__init__(parent)
        names = {"Edges": "edges", "Color": "color", "AdaptiveThreshold": "threshold"}
        self.scenario_id = "demo.cv-practice-" + names[dialog.exercise.method_id]
        self.host = self.cv_demo = dialog
        self.cursor = dialog.cursor
        self.clock = ActiveClock()
        self.parameters = {"reduced_motion": dialog.playback.reduced_motion}
        self.final_evidence = {}
        self.cleanup = ExitStack()
        self.done = False

    def defer(self, callback):
        self.cleanup.callback(callback)

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.cleanup.close()
        if error:
            self.host.playback.stop("error")


class NativePracticeCharacter(QObject):
    """Snapshot the common preference at Play, including repeats after Stop."""
    ACTIVE = frozenset({"running", "narrating", "finishing", "paused"})

    def __init__(self, dialog, *, settings_manager):
        super().__init__(dialog)
        self.dialog = dialog
        self.preferences = DemonstrationPreferences(settings_manager)
        self.execution = None
        self.last_evidence = None
        self._in_run = False
        self._closed = False
        self._previous_trace = dialog.playback.trace
        self._trace_slot = self._trace
        dialog.playback.trace = self._trace_slot
        dialog.playback.changed.connect(self._changed)
        dialog.finished.connect(self.close)

    def _ensure_run(self):
        if self._closed or self._in_run or self.dialog.playback.state not in self.ACTIVE:
            return
        self._in_run = True
        self.last_evidence = None
        if self.preferences.character_enabled():
            self.execution = _PracticeExecution(self.dialog, self)
            attach_character(self.execution)

    def _trace(self, event, **details):
        if self._previous_trace is not None:
            self._previous_trace(event, **details)
        self._ensure_run()
        if self.execution is not None:
            self.execution.presentation_event.emit({"event": event, **details})

    def _changed(self):
        state = self.dialog.playback.state
        if state in self.ACTIVE:
            self._ensure_run()
            if self.execution is not None:
                self.execution.parameters["reduced_motion"] = self.dialog.playback.reduced_motion
                if state == "paused":
                    self.execution.clock.pause()
                else:
                    self.execution.clock.resume()
        else:
            self._finish_run()

    def _finish_run(self):
        self._in_run = False
        execution, self.execution = self.execution, None
        if execution is not None:
            execution._finish()
            self.last_evidence = execution.final_evidence
            execution.deleteLater()

    @Slot()
    def close(self, *_):
        if self._closed:
            return
        self._closed = True
        self._finish_run()
        if self.dialog.playback.trace is self._trace_slot:
            self.dialog.playback.trace = self._previous_trace
        self.dialog.playback.changed.disconnect(self._changed)
