"""Finite workflow dispatch with cancellation before personal-owner restoration."""
from time import monotonic

from PySide6.QtCore import QTimer
from shiboken6 import isValid

from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import DEFINITIONS


def workflow_type(scenario_id):
    from .canvas_workflow import CoinsWorkflow
    from .color_workflow import ColorWorkflow
    from .document_workflow import DocumentWorkflow
    return {"demo.applied-coins": CoinsWorkflow,
            "demo.applied-color": ColorWorkflow,
            "demo.applied-document": DocumentWorkflow}[scenario_id]


def applied_cv_demonstration(ex):
    definition = DEFINITIONS[ex.scenario_id]
    yield from present_scenes(ex, definition.scenes, workflow_type(ex.scenario_id), definition.title)


class AppliedCVExecution(ProgramOverviewExecution):
    def __init__(self, context, *, scenario_id, parameters, parent=None):
        if scenario_id not in DEFINITIONS:
            raise ValueError("Неизвестная прикладная демонстрация CV")
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         parent=parent, journey=applied_cv_demonstration)
        self._personal_finish = None
        self._personal_deadline = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        comparison = getattr(getattr(self, "navigation", None), "comparison", None)
        panel = comparison.panel if comparison is not None else None
        if panel is not None and isValid(panel) and panel.context_ports.jobs.is_running:
            self.timer.stop()
            voice = getattr(self, "demo_narration", None)
            if voice is not None:
                voice.stop()
            if self._personal_finish is None:
                self._personal_finish = error, details, blocked
                self._personal_deadline = monotonic() + 8
                panel.context_ports.jobs.cancel("Applied document workflow finished")
            if monotonic() < self._personal_deadline:
                QTimer.singleShot(50, lambda: self._finish(*self._personal_finish[:2],
                                                         blocked=self._personal_finish[2]))
                return
            self.context.session_tainted = True
            error, details, _blocked = self._personal_finish
            error = (error + "; personal CV worker did not stop before restoration").lstrip("; ")
            blocked = False
        elif self._personal_finish is not None:
            error, details, blocked = self._personal_finish
        from .capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        error, details, blocked = outcome
        super()._finish(error, details, blocked=blocked)
