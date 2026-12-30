"""Managed native ROS story with cooperative DDS, CV and Capture cleanup."""
from application_test_lab.program_overview.execution import ProgramOverviewExecution
from . import SCENARIO_ID
from .lifecycle import RosWorkflowCleanup

ROS_FILM_RECORDING_MAX_BYTES = 4_000_000_000


class RosFilmExecution(RosWorkflowCleanup, ProgramOverviewExecution):
    qualification_key = "native_ros_film"

    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         parent=parent, journey=ros_film)

    def start(self):
        super().start()
        manager = self.selector.ui_manager
        self._owns_demonstration_magnifier = True
        self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
        self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)



def ros_film(ex):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
    from application_test_lab.intro_film.navigation import PartsNavigation
    from application_test_lab.intro_film.presentation_scope import FilmPresentationScope
    from .navigation import RosFilmNavigation
    from .story import present_story
    from i18n.translation_manager import get_translation_manager
    manager = get_translation_manager()
    original = manager.get_current_language()
    locale = ex.parameters.get("narration_locale", "ru-RU")
    ex.defer(manager.change_language, original, persist=False)
    if not manager.change_language(locale.replace("-", "_"), persist=False):
        raise RuntimeError("ROS film interface language could not be loaded")
    ex.final_evidence["interface_language"] = manager.get_current_language()
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    old_geometry = ex.selector.saveGeometry()
    ex.defer(ex.selector.restoreGeometry, old_geometry)
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для фильма ROS", 10)
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1920, 1080),
                                fps=int(ex.parameters["video_fps"]),
                                max_bytes=ROS_FILM_RECORDING_MAX_BYTES)
    ex.defer(ex.recording.close)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                            qualification={"native_ros_film": "pending", "hardware_control": False})
    ex.navigation = PartsNavigation(ex)
    ex.film_presentation_scope = FilmPresentationScope(ex)
    from .automatic_region_scope import AutomaticRegionScope
    ex.automatic_region_scope = AutomaticRegionScope(ex).install()
    yield from prepare_cv_runtime(ex)
    yield from ex.navigation.prepare()
    ex.ros_navigation = RosFilmNavigation(ex)
    yield from ex.ros_navigation.prepare()
    from .code_inspection import prepare_code_runtime
    yield from prepare_code_runtime(ex)
    yield from present_story(ex, ex.ros_navigation)
    ex.final_evidence["qualification"]["native_ros_film"] = "verified_by_steps"
    ex.recording.close()
