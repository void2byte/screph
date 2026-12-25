"""The ordinary managed overview lifecycle owns presentation and recording."""
from time import monotonic
from PySide6.QtCore import QTimer
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENES, TITLE


def applied_code(ex):
    from .navigation import AppliedCodeNavigation
    yield from present_scenes(ex, SCENES, AppliedCodeNavigation, TITLE)


class AppliedCodeExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="demo.applied-code", parameters=parameters,
                         parent=parent, journey=applied_code)
        self._code_finish = None
        self._code_finish_deadline = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        navigation = getattr(self, "navigation", None)
        if navigation is not None:
            self.timer.stop()
            if self._code_finish is None:
                self._code_finish = error, details, blocked
                self._code_finish_deadline = monotonic() + 45
                self.set_host(self.selector)
            if not navigation.window_cleanup.poll():
                if monotonic() < self._code_finish_deadline:
                    QTimer.singleShot(50, lambda: self._finish(*self._code_finish[:2],
                                                             blocked=self._code_finish[2]))
                    return
                self.context.session_tainted = True
                error, details, _ = self._code_finish
                error = (error + "; Screph Code owner did not finish shutdown").lstrip("; ")
                blocked = False
            else:
                error, details, blocked = self._code_finish
        from ..applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        error, details, blocked = outcome
        super()._finish(error, details, blocked=blocked)
