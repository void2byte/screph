"""Shared scene presentation with owner-controlled training shutdown."""
from time import monotonic
from PySide6.QtCore import QTimer
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENES, TITLE


def applied_learning(ex):
    from .navigation import AppliedLearningNavigation
    yield from present_scenes(ex, SCENES, AppliedLearningNavigation, TITLE)


class AppliedLearningExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="demo.applied-learning", parameters=parameters,
                         parent=parent, journey=applied_learning)
        self._learning_finish = None
        self._learning_finish_deadline = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        navigation = getattr(self, "navigation", None)
        if navigation is not None and navigation.busy():
            self.timer.stop()
            if self._learning_finish is None:
                self._learning_finish = error, details, blocked
                self._learning_finish_deadline = monotonic() + 75
                navigation.request_stop()
            if monotonic() < self._learning_finish_deadline:
                QTimer.singleShot(50, lambda: self._finish(*self._learning_finish[:2],
                                                         blocked=self._learning_finish[2]))
                return
            self.context.session_tainted = True
            error = (error + "; Learning worker did not settle before restoration").lstrip("; ")
            blocked = False
        elif self._learning_finish is not None:
            error, details, blocked = self._learning_finish
        if navigation is not None and not navigation.busy():
            navigation.release_canvas()
        super()._finish(error, details, blocked=blocked)
