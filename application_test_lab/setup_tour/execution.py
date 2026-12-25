"""Setup tour shares overview playback, cancellation and recording owners."""
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENES
from .navigation import SetupNavigation


class SetupTourExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id="demo.setup-models-accounts", journey=setup_tour)


def setup_tour(ex):
    yield from present_scenes(ex, SCENES, SetupNavigation, "Подключения, модели и голосовой ввод")
