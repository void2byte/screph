"""Presentation layer over the functional route of the map lesson."""
from ..demonstrations import DemoDefinition
from ..guided_tour.clock import ActiveClock
from ..narration_locales import narration_locale_for_parameters
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import CARDS, INTRO, INTRO_SPEECH, SCENARIO_ID, SCENES, TITLE
from .route import FlowerNavigation
from .workflow import FUNCTIONAL_ID


def map_demonstration(ex):
    ex.final_evidence.update(functional_scenario=FUNCTIONAL_ID, shared_steps=list(FlowerNavigation.STEPS))
    # The project is built before the introduction, so neither the viewer nor the film waits for it.
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.navigation = lesson = FlowerNavigation(ex)
    yield from lesson.setup()
    title, description = CARDS.get(narration_locale_for_parameters(ex.parameters), (TITLE, INTRO))
    opening = DemoDefinition(SCENARIO_ID, title, description, speech_text=INTRO_SPEECH)
    yield from present_scenes(ex, SCENES, lambda _ex: lesson.show_to_viewers(), title, introduction=opening)


class MapDemoExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None, scenario_id=SCENARIO_ID, journey=map_demonstration):
        super().__init__(context, parameters=parameters, parent=parent, scenario_id=scenario_id, journey=journey)

    def screenshot(self, name):
        """The look of the map is set in a popup: keep it in the evidence too."""
        from ..guided_tour.window_capture import capture_window
        path = self.output / f"{name}.png"
        if not capture_window(self.selector).image.save(str(path)):
            raise RuntimeError("Could not save the map lesson screenshot")
        return str(path)
