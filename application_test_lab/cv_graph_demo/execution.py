"""Presentation layer over the already qualified functional graph route."""
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENARIO_ID, SCENES, TITLE
from .workflow import FUNCTIONAL_ID, STEP_IDS, GraphNavigation


class GraphDemoNavigation(GraphNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        from .speech_cues import GraphSpeechCues
        self.speech_cues = GraphSpeechCues(ex)

    def checkpoint(self, name):
        yield from self.speech_cues.checkpoint(name)

    def point(self, widget):
        yield from super().point(widget)
        # An explanatory pause belongs to presentation, never the UI test.
        timing = self.ex.presentation.timing
        explanation = timing.with_overrides(
            reason="Read a compact graph or its interface before the next action",
            region_dwell=4 * timing.region_dwell)
        yield self.ex.settle(explanation.region_dwell)


def graph_demonstration(ex):
    ex.final_evidence.update(functional_scenario=FUNCTIONAL_ID, shared_steps=list(STEP_IDS))
    yield from present_scenes(ex, SCENES, GraphDemoNavigation, TITLE)


class GraphDemoExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=graph_demonstration)
