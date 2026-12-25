"""Overview on the shared managed journey, narration and recording lifecycle."""
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import QToolBar

from ..demonstration_speech import description_speech
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.io_utils import write_json
from ..guided_tour.recording import TourRecording
from ..journeys.agent_demo_presentation import DemoPresentation
from ..journeys.base import LiveJourneyExecution
from .content import SCENES
from .focus import show_focus
from .navigation import OverviewNavigation
from ..demo_script_runtime import run_scene, scene_values
from ..demo_errors import SceneFailure, attempt_scene


def _authoring_toolbar_geometry(selector):
    toolbar = getattr(selector, "canvas_authoring_status", None)
    if toolbar is None:
        return {"available": False}

    def geometry(widget):
        position = widget.mapTo(selector, QPoint(0, 0))
        return {
            "x": position.x(), "y": position.y(),
            "width": widget.width(), "height": widget.height(),
            "visible": widget.isVisible(),
            "minimum_width": widget.minimumWidth(),
            "hint_width": widget.sizeHint().width(),
        }

    label = toolbar.label
    top_toolbars = [
        {"name": bar.objectName(), "title": bar.windowTitle()[:80], **geometry(bar)}
        for bar in selector.findChildren(QToolBar)
        if bar.isVisible() and selector.toolBarArea(bar) == Qt.ToolBarArea.TopToolBarArea
    ][:20]
    return {
        "available": True,
        "toolbar": geometry(toolbar),
        "top_toolbars": top_toolbars,
        "label": geometry(label),
        "cv_button": geometry(toolbar.cv_button),
        "dismiss_issue_button": geometry(toolbar.dismiss_issue_button),
        "label_text": label.text()[:160],
        "label_text_width": label.fontMetrics().horizontalAdvance(label.text()),
        "label_full_text_length": len(getattr(label, "_full_text", "")),
    }


class ProgramOverviewExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None,
                 scenario_id="demo.program-overview", journey=None, read_only=False, manage_canvas=True):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         journey=journey or program_overview, parent=parent, read_only=read_only,
                         manage_canvas=manage_canvas)
        self.completed.connect(lambda _: self._report("passed"))
        self.failed.connect(lambda error, _: self._report("failed", error))
        self.blocked.connect(lambda error, _: self._report("blocked", error))

    def set_host(self, host):
        self.host = host
        self.presentation.set_host(host)

    def screenshot(self, name):
        if self.read_only:
            return ""
        path = self.output / f"{name}.png"
        host = getattr(self, "host", None) or self.selector
        if not host.grab().save(str(path)):
            raise RuntimeError("Could not save overview screenshot")
        return str(path)

    def _report(self, status, error=""):
        write_json(self.output / "tour-report.json", {
            "scenario_id": self.scenario_id, "status": status, "error": error,
            "metadata": {"locale_actual": self.context.application.main_window.translation_manager.current_language},
            "record_video": self.parameters["record_video"],
            "scenes": self.final_evidence.get("overview_scenes", []),
            "demo_script_scenes": self.final_evidence.get("demo_script_scenes", []),
            "scene_errors": self.final_evidence.get("demo_scene_errors", []),
        })

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            voice.stop()
        from .capture_scope import project_capture_cleanup_result
        result = project_capture_cleanup_result(self, error, details, blocked=blocked)
        if result is None:
            return
        error, details, blocked = result
        recording = getattr(self, "recording", None)
        if recording is not None:
            try:
                recording.close()
            except Exception as exc:
                error = f"{error}; recording cleanup: {exc}".lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)


def program_overview(ex):
    yield from present_scenes(ex, SCENES, OverviewNavigation, "Знакомство со Screph")


def present_scenes(ex, scenes, navigation_type, title, *, introduction=None):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate(
        "ApplicationTestLabCatalog", title))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.navigation = navigation_type(ex)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"), overview_scenes=[])
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle, definition=introduction)
    translate = lambda value: QCoreApplication.translate("ApplicationTestLabCatalog", value)
    for index, scene in enumerate(scenes, 1):
        defaults = {"title": translate(scene.title),
                              "visual_text": translate(scene.narration),
                              "speech_text": description_speech(translate(scene.speech_text))}
        adapt = getattr(ex.navigation, "scene_defaults", None)
        if adapt is not None:
            defaults = adapt(scene.surface, defaults)
        values = scene_values(ex, scene.surface, defaults)
        title, narration = values["title"], values["visual_text"]
        text = values["speech_text"]
        ex.recording.start_step({"id": scene.surface}, text, record=True)
        outcome = yield from attempt_scene(ex, scene.surface, title,
                                          lambda: present_overview_scene(ex, scene, values, index),
                                          recover=getattr(ex.navigation, "recover_scene", None))
        row = ({"status": "failed", "error": outcome.error} if isinstance(outcome, SceneFailure)
               else {"status": "passed", **outcome})
        ex.final_evidence["overview_scenes"].append({"surface": scene.surface, "title": title, **row})
        ex.progress.emit(round(index / len(scenes) * 95), title)
        ex.recording.end_step()
    ex.recording.close()


def present_overview_scene(ex, scene, values, index):
    prepare = getattr(ex.navigation, "prepare", None) or ex.navigation.show
    yield from prepare(scene.surface)
    from ..demo_timing import emit_timing
    emit_timing(ex, "scene_ready", surface=scene.surface)
    # Prepare before speech, so a missing page is attributed to this scene too.
    def action():
        focus = yield from show_focus(ex, scene.focus)
        present = getattr(ex.navigation, "present", None)
        evidence = (yield from present(scene.surface)) if present is not None else []
        return focus, evidence
    focus, actions = yield from run_scene(
        ex, scene.surface, action, defaults=values,
        present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
    if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
        yield ex.settle(7 * 100 / ex.parameters["speed_percent"])
    screenshot = ex.screenshot(f"{index:02d}-{scene.surface}") if ex.parameters["screenshots"] else ""
    return {"focus": focus, "actions": actions, "screenshot": screenshot,
            "authoring_toolbar_geometry": _authoring_toolbar_geometry(ex.selector)}
