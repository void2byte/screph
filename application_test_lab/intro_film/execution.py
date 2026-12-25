"""Experimental film route on the shared managed execution and cleanup owners."""
from PySide6.QtCore import QCoreApplication

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.introduction import DemoIntroduction
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from application_test_lab.program_overview.execution import ProgramOverviewExecution
from . import SCENARIO_ID
from .content import PARTS_SCENES as SCENES, CV_ADVICE, PREPARATION_SCENES


def selected_scenes(parameters):
    scenes = list(SCENES if parameters.get("include_batch", True) else SCENES[:-1])
    if parameters.get("cv_recording_directory"):
        scenes.insert(4, CV_ADVICE)
    if parameters.get("include_preparation"):
        scenes[2:2] = PREPARATION_SCENES
    return tuple(scenes)


class IntroFilmPartsExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         parent=parent, journey=parts_journey)

    def start(self):
        super().start()
        # The experimental ID is outside the public DEMONSTRATIONS catalog.
        # Capture the original owner state before the first timer tick prepares
        # the temporary Canvas, just as LiveJourney's public-demo branch does.
        if not getattr(self, "_owns_demonstration_magnifier", False):
            manager = self.selector.ui_manager
            self._owns_demonstration_magnifier = True
            self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
            self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        preparation = getattr(self, "image_preparation", None)
        if preparation is not None:
            from time import monotonic
            from PySide6.QtCore import QTimer
            jobs = self.panel.context_ports.jobs
            if jobs.is_running:
                self.timer.stop()
                if not hasattr(self, "_preparation_finish"):
                    self._preparation_finish = (error, details, blocked)
                    self._preparation_deadline = monotonic() + 8
                    jobs.cancel("Finish native film preparation")
                if monotonic() < self._preparation_deadline:
                    QTimer.singleShot(50, lambda: self._finish(*self._preparation_finish[:2],
                        blocked=self._preparation_finish[2]))
                    return
                self.context.session_tainted = True
                error = (error + "; CV worker did not stop before image preparation cleanup").lstrip("; ")
                blocked = False
            try:
                preparation.close()
            except Exception as failure:
                self.context.session_tainted = True
                error = (error + "; image preparation cleanup: " + str(failure)).lstrip("; ")
                blocked = False
            self.image_preparation = None
        qualification = self.final_evidence.get("qualification")
        if qualification is not None:
            if self.cancel_requested:
                qualification["native_canvas_capture_cv_save_batch"] = "cancelled"
            elif self.final_evidence.get("demo_scene_errors"):
                qualification["native_canvas_capture_cv_save_batch"] = "partial"
            elif error:
                qualification["native_canvas_capture_cv_save_batch"] = "failed"
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is None:
            return
        super()._finish(outcome[0], outcome[1], blocked=outcome[2])


def parts_journey(ex):
    from .navigation import PartsNavigation
    from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    old_geometry = ex.selector.saveGeometry()
    ex.defer(ex.selector.restoreGeometry, old_geometry)
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для фильма", 10)
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"], fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.final_evidence.update(overview_scenes=[], movie_manifest=str(ex.output / "movie.json"),
        qualification={"native_canvas_capture_cv_save_batch": "pending",
                       "embedded_agent_generated_program": False, "temporal_replay": False})
    ex.navigation = PartsNavigation(ex)
    yield from prepare_cv_runtime(ex)
    yield from ex.navigation.prepare()
    if ex.parameters.get("article_media_only"):
        from .article_media import capture_article_media
        yield from capture_article_media(ex)
        ex.recording.close()
        return
    if ex.parameters.get("story_mode"):
        from .story_parts import PartsStory
        yield from PartsStory(ex).run()
        ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] = (
            "partial" if ex.final_evidence.get("demo_scene_errors") else "verified_by_steps")
        ex.recording.close()
        return
    tr = lambda text: QCoreApplication.translate("ApplicationTestLabCatalog", text)
    intro = DemoIntroduction(QCoreApplication.translate("ApplicationTestLabCatalog", "Круглые детали: от списка файлов к программе"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Импортируем кадры, выделяем область, сохраняем обработку и проверяем её на трёх изображениях."),
        ex.selector, show_description=ex.parameters.get("show_hints", False))
    ex.defer(intro.close)
    intro.cancel_button.clicked.connect(ex.cancel)
    intro.show()
    ex.set_host(intro)
    ex.recording.start_step({"id": "parts-introduction"}, "", record=True)
    yield ex.settle(ex.presentation.timing.result_hold)
    intro.close()
    ex.set_host(ex.selector)
    ex.recording.end_step()
    handlers = {"parts-source": ex.navigation.source, "parts-region": ex.navigation.region,
                "parts-configure": ex.navigation.configure, "parts-before": ex.navigation.first,
                "parts-filter": ex.navigation.adjust, "parts-save": ex.navigation.save,
                "parts-batch": ex.navigation.batch, "parts-agent": ex.navigation.agent_advice}
    scenes = selected_scenes(ex.parameters)
    ex.final_evidence["qualification"]["batch_included"] = ex.parameters.get("include_batch", True)
    yield from present_parts_scenes(ex, scenes, tuple(handlers[item.surface] for item in scenes))
    ex.recording.close()


def present_parts_scenes(ex, scenes, handlers):
    """The same scene error owner as ordinary demonstrations, with honest outputs."""
    from application_test_lab.demo_script_runtime import run_scene
    from application_test_lab.demo_errors import SceneFailure, attempt_scene
    tr = lambda text: QCoreApplication.translate("ApplicationTestLabCatalog", text)
    for index, (item, action) in enumerate(zip(scenes, handlers, strict=True), 1):
        values = {"title": tr(item.title), "visual_text": tr(item.narration), "speech_text": tr(item.speech_text)}
        ex.recording.start_step({"id": item.surface}, values["speech_text"], record=True)
        def perform():
            evidence = yield from run_scene(ex, item.surface, action, defaults=values,
                present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
            screenshot = ex.screenshot(f"{index:02}-{item.surface}") if ex.parameters["screenshots"] else ""
            return {"actions": evidence, "screenshot": screenshot}
        try:
            outcome = yield from attempt_scene(ex, item.surface, values["title"], perform,
                recover=lambda error: ex.navigation.recover_scene(item.surface, error))
        finally:
            # Cancellation also closes the current recording segment.
            ex.recording.end_step()
        row = ({"status": "failed", "error": outcome.error} if isinstance(outcome, SceneFailure)
               else {"status": "passed", **outcome})
        ex.final_evidence["overview_scenes"].append({"surface": item.surface, "title": values["title"],
                                                  **row})
        if isinstance(outcome, SceneFailure):
            ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] = "partial"
        ex.progress.emit(round(index/len(scenes)*95), values["title"])
    if ex.final_evidence.get("demo_scene_errors"):
        ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] = "partial"
    else:
        ex.final_evidence["qualification"]["native_canvas_capture_cv_save_batch"] = "verified_by_steps"
