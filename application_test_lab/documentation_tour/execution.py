"""Documentation route on the common presentation and recording lifecycle."""
from ..program_overview.execution import ProgramOverviewExecution, present_scenes
from .content import SCENES
from .navigation import DocumentationNavigation


class DocumentationTourExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id="demo.documentation-surfaces", journey=documentation_tour)

    def screenshot(self, name):
        navigation = getattr(self, "navigation", None)
        if (navigation is not None
                and getattr(navigation, "_prepared_surface", None) == "processing-graph"):
            geometry = navigation.assert_processing_graph_visible()
            self.final_evidence["processing_graph_capture_geometry"] = geometry
        return super().screenshot(name)


def documentation_tour(ex):
    yield from present_scenes(ex, SCENES, DocumentationNavigation, "Окна и разделы Screph")
