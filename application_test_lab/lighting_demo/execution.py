"""Standalone entry uses the same navigation and scenes as the main guide."""
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from ..program_overview.navigation import OverviewNavigation
from .content import SCENARIO_ID, SCENES, TITLE


def lighting_demonstration(ex):
    yield from present_scenes(ex, SCENES, OverviewNavigation, TITLE)


class LightingDemoExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=lighting_demonstration)
