"""Experimental journey; recording, scene errors and cleanup share Lab owners."""
from time import monotonic
from PySide6.QtCore import QCoreApplication, QTimer

from application_test_lab.program_overview.execution import ProgramOverviewExecution
from . import SCENARIO_ID
from ..content import CODE_SCENES as SCENES


def journey(ex):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.save_context import preserve_save_context
    from .navigation import FilmAgentCodeNavigation
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    preserve_save_context(ex)
    geometry = ex.selector.saveGeometry()
    ex.defer(ex.selector.restoreGeometry, geometry)
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для исполнения записи", 10)
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"], fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.final_evidence.update(overview_scenes=[], movie_manifest=str(ex.output / "movie.json"),
        model_requests=0, qualification={"native_canvas_capture_cv_save_batch": "not_run_here",
            "reviewed_recorded_code_monaco_final_code_csv_capture": "pending",
            "fresh_generation": False, "temporal_replay": False})
    ex.navigation = FilmAgentCodeNavigation(ex)
    handlers = (ex.navigation.source, ex.navigation.runtime, ex.navigation.csv, ex.navigation.photo)
    if ex.parameters.get("story_mode"):
        from ..story import present_story
        from application_test_lab.narration import finish_speaking
        def run_reviewed():
            if not ex.navigation.source_shown:
                raise RuntimeError("Программа ещё не открыта в редакторе")
            yield from ex.presentation.point(ex.navigation.window.codegen_widget)
            yield from finish_speaking(ex)
            return (yield from ex.navigation.runtime())
        shown_photo = []
        def prepare_photo():
            shown_photo.extend((yield from handlers[3]()))
        def show_photo():
            yield from ex.presentation.point(ex.selector.active_scroll_area.viewport())
            return shown_photo
        yield from present_story(ex, dict(zip(
            ("film-story-14a", "film-story-14b", "film-story-15a", "film-story-15b"),
            (handlers[0], run_reviewed, handlers[2], show_photo), strict=True)),
            recover=ex.navigation.recover_scene,
            preparations={"film-story-15b": prepare_photo})
    else:
        yield from present_scenes(ex, handlers)
    ex.final_evidence["qualification"]["reviewed_recorded_code_monaco_final_code_csv_capture"] = (
        "partial" if ex.final_evidence.get("demo_scene_errors") else "verified_by_steps")
    ex.recording.close()


def present_scenes(ex, handlers):
    from application_test_lab.demo_script_runtime import run_scene
    from application_test_lab.demo_errors import SceneFailure, attempt_scene
    tr = lambda text: QCoreApplication.translate("ApplicationTestLabCatalog", text)
    for index, (item, action) in enumerate(zip(SCENES, handlers, strict=True), 1):
        values = {"title": tr(item.title), "visual_text": tr(item.narration), "speech_text": tr(item.speech_text)}
        ex.recording.start_step({"id": item.surface}, values["speech_text"], record=True)

        def perform():
            actions = yield from run_scene(ex, item.surface, action, defaults=values,
                present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
            screenshot = ex.screenshot(f"{index:02}-{item.surface}") if ex.parameters["screenshots"] else ""
            return {"actions": actions, "screenshot": screenshot}

        try:
            outcome = yield from attempt_scene(ex, item.surface, values["title"], perform,
                recover=lambda error: ex.navigation.recover_scene(item.surface, error))
        finally:
            ex.recording.end_step()
        row = ({"status": "failed", "error": outcome.error} if isinstance(outcome, SceneFailure)
               else {"status": "passed", **outcome})
        ex.final_evidence["overview_scenes"].append({"surface": item.surface, "title": values["title"], **row})
        if isinstance(outcome, SceneFailure):
            ex.final_evidence["qualification"]["reviewed_recorded_code_monaco_final_code_csv_capture"] = "partial"
        ex.progress.emit(round(index / len(SCENES) * 95), values["title"])


class FilmAgentCodeExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         parent=parent, journey=journey)
        self._code_finish = None
        self._code_finish_deadline = None

    def start(self):
        super().start()
        manager = self.selector.ui_manager
        self._owns_demonstration_magnifier = True
        self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
        self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        qualification = self.final_evidence.get("qualification", {})
        qualification["native_canvas_capture_cv_save_batch"] = "not_run_here"
        key = "reviewed_recorded_code_monaco_final_code_csv_capture"
        if self.cancel_requested:
            qualification[key] = "cancelled"
        elif error or self.final_evidence.get("demo_scene_errors"):
            qualification[key] = "partial" if self.final_evidence.get("demo_scene_errors") else "failed"
        navigation = getattr(self, "navigation", None)
        if navigation is not None:
            self.timer.stop()
            if self._code_finish is None:
                self._code_finish = error, details, blocked
                self._code_finish_deadline = monotonic() + 45
                self.set_host(self.selector)
            if not navigation.window_cleanup.poll():
                if monotonic() < self._code_finish_deadline:
                    QTimer.singleShot(50, lambda: self._finish(*self._code_finish[:2], blocked=self._code_finish[2]))
                    return
                self.context.session_tainted = True
                error, details, _ = self._code_finish
                error = (error + "; Screph Code owner did not finish shutdown").lstrip("; ")
                blocked = False
            else:
                error, details, blocked = self._code_finish
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        if outcome[0] and qualification.get(key) == "verified_by_steps":
            qualification[key] = "failed"
        super()._finish(outcome[0], outcome[1], blocked=outcome[2])
