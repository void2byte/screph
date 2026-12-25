"""Managed workspace demonstration using the existing presentation lifecycle."""
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENES, TITLE
from .navigation import WorkspaceNavigation


def applied_workspace(ex):
    yield from present_scenes(ex, SCENES, WorkspaceNavigation, TITLE)


class AppliedWorkspaceExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="demo.applied-workspace", parameters=parameters,
                         parent=parent, journey=applied_workspace)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        from ..applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        error, details, blocked = outcome
        super()._finish(error, details, blocked=blocked)
