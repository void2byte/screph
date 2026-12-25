"""Skill settings demonstration with shared cursor, timing, speech and cleanup."""
import os
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from ..demo_timing import emit_timing
from ..demo_script_runtime import run_scene, scene_values
from ..demo_errors import SceneFailure, attempt_scene
from ..demonstration_speech import description_speech
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.recording import TourRecording
from ..journeys.agent_demo_presentation import DemoPresentation
from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.execution import ProgramOverviewExecution
from .content import SCENARIO_ID, SCENES, TITLE
from .navigation import SkillDemoNavigation
from .probe import verify_skill_distribution


class AgentSkillsDemoExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=agent_skills_demo, manage_canvas=False)
        self.prepare_scene = False

    def start(self):
        try:
            if not os.environ.get("SCREPH_CONFIG_DIR") or QApplication.instance().property("screph.test_mode") is not True:
                raise PrerequisiteUnavailable("The skill settings demo requires managed Test Lab isolated configuration")
            selector = self.context.ensure_selector()
            geometry, state, visible = selector.saveGeometry(), selector.windowState(), selector.isVisible()
            self.defer(selector.setVisible, visible)
            self.defer(selector.setWindowState, state)
            self.defer(selector.restoreGeometry, geometry)
            super().start()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error))


def agent_skills_demo(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate('ApplicationTestLabCatalog', TITLE))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"),
                             overview_scenes=[], model_called=False)
    yield from show_introduction(ex, SCENARIO_ID, settle=ex.settle)
    navigation = ex.navigation = SkillDemoNavigation(ex)
    yield from navigation.open()
    for index, scene in enumerate(SCENES, 1):
        values = scene_values(ex, scene.surface, {"title": QCoreApplication.translate('ApplicationTestLabCatalog', scene.title), "visual_text": QCoreApplication.translate('ApplicationTestLabCatalog', scene.narration),
                               "speech_text": description_speech(QCoreApplication.translate('ApplicationTestLabCatalog', scene.speech_text))})
        spoken = values["speech_text"]
        ex.recording.start_step({"id": scene.surface}, spoken, record=True)
        def action():
            if scene.surface == "runtime_probe":
                evidence = verify_skill_distribution(navigation.page.settings_manager.get_all_settings(),
                                                    ex.output, should_stop=lambda: ex.cancel_requested)
                ex.final_evidence["skill_distribution"] = evidence
                ex.check("Доставка знаний и отзыв доступа проверены", True, bool(evidence["denials"]),
                         matches=bool(evidence["denials"]))
                yield from ex.presentation.point(navigation.page.apply_note)
            else:
                yield from getattr(navigation, scene.surface)()
        def present_scene():
            yield from navigation.prepare(scene.surface)
            emit_timing(ex, "scene_ready", surface=scene.surface)
            result = yield from run_scene(
                ex, scene.surface, action, defaults=values,
                present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
            if scene.surface == "empty_rule":
                # Show the applied rule before resetting/reflowing its editor.
                yield from navigation.reset_rule()
            return result
        outcome = yield from attempt_scene(ex, scene.surface, values["title"], present_scene)
        if isinstance(outcome, SceneFailure):
            ex.final_evidence["overview_scenes"].append({"surface": scene.surface, "title": values["title"],
                                                       "status": "failed", "error": outcome.error})
            ex.recording.end_step()
            continue
        actual_mode = navigation.program_mode()
        ex.check("Просмотр сохранил режим программы", ex.final_evidence["original_program_mode"], actual_mode,
                 matches=actual_mode == ex.final_evidence["original_program_mode"])
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(7 * 100 / ex.parameters["speed_percent"])
        screenshot = ex.screenshot(f"{index:02d}-{scene.surface}") if ex.parameters["screenshots"] else ""
        ex.final_evidence["overview_scenes"].append({"surface": scene.surface, "title": values["title"],
                                                   "screenshot": screenshot})
        ex.progress.emit(round(index / len(SCENES) * 95), QCoreApplication.translate('ApplicationTestLabCatalog', scene.title))
        ex.recording.end_step()
    ex.recording.close()
