"""Presentation lifecycle shared by the code and AI method demonstrations."""

from PySide6.QtCore import QCoreApplication

from ..demonstration_speech import description_speech
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.io_utils import write_json
from ..guided_tour.recording import TourRecording
from ..narration import finish_speaking, start_speaking
from ..demo_script_runtime import SceneCommands, scene_values
from ..demo_errors import attempt_scene
from .agent_demo_presentation import DemoPresentation
from .base import LiveJourneyExecution


class CustomMethodDemoExecution(LiveJourneyExecution):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completed.connect(lambda _: self._outcome("passed"))
        self.failed.connect(lambda error, _: self._outcome("failed", error))
        self.blocked.connect(lambda error, _: self._outcome("blocked", error))

    def _outcome(self, status, error=""):
        write_json(self.output / "tour-report.json", {
            "status": status, "error": error, "scenario_id": self.scenario_id,
            "record_video": self.parameters["record_video"],
            "demo_script_scenes": self.final_evidence.get("demo_script_scenes", []),
            "scene_errors": self.final_evidence.get("demo_scene_errors", []),
        })

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            voice.stop()
        recording = getattr(self, "recording", None)
        if recording is not None:
            try:
                recording.close()
            except Exception as exc:
                error = f"{error}; recording cleanup failed: {exc}".lstrip("; ")
                blocked = False
        super()._finish(error, details, blocked=blocked)

    def begin_description(self, key):
        """Start on an already visible surface, including a ready code editor."""
        if self.done or self.cancel_requested:
            raise RuntimeError("Demonstration was cancelled before its description")
        title, text = self.descriptions[key]
        values = scene_values(self, key, {"title": title, "visual_text": text,
                             "speech_text": description_speech(text)})
        self.presentation.present(values["title"], values["visual_text"])
        self.recording.start_step({"id": key}, values["speech_text"], record=True)
        start_speaking(self, values["speech_text"])
        self._inline_description = values
        from ..demo_authoring import scene_edit
        if scene_edit(self, key) is not None:
            self.final_evidence.setdefault("demo_script_scenes", []).append(
                {"scene": key, "edited": True, "commands_supported": False,
                 "title": values["title"], "visual_text": values["visual_text"],
                 "speech_text": values["speech_text"]})

    def finish_description(self):
        scene = getattr(self, "_description_scene", None)
        self._description_scene = None
        if scene is not None:
            yield from scene.after_action()
        else:
            yield from finish_speaking(self)
            values = getattr(self, "_inline_description", None)
            self._inline_description = None
            if values and values.get("result_text"):
                self.presentation.present(values["title"], values["result_text"])
                start_speaking(self, values["result_speech"])
                yield from finish_speaking(self)
        # The caller may still hold the finished result on screen. Recording
        # ends at its existing scene boundary (or the next start_step/close).

    def describe(self, key):
        yield from self.finish_description()
        title, text = self.descriptions[key]
        values = scene_values(self, key, {"title": title, "visual_text": text,
                              "speech_text": description_speech(text)})
        self.recording.start_step({"id": key}, values["speech_text"], record=True)
        self._description_scene = SceneCommands(
            self, key, defaults=values,
            present=lambda current: self.presentation.present(current["title"], current["visual_text"]),
            completed=self.overlay.description_finished.emit)
        yield from self._description_scene.before_action()
        yield self.settle(0.3)

    def present_scene(self, key, action):
        def perform():
            try:
                yield from self.describe(key)
                if action is not None:
                    yield from action()
                yield from self.finish_description()
            finally:
                scene, self._description_scene = getattr(self, "_description_scene", None), None
                if scene is not None:
                    scene.close()
                self._inline_description = None
        return (yield from attempt_scene(self, key, self.descriptions[key][0], perform))


def custom_method_demonstration(ex):
    if ex.scenario_id == "demo.cv-code-method":
        from .custom_code_demo import CODE_DESCRIPTIONS, code_method_steps
        descriptions, steps = CODE_DESCRIPTIONS, code_method_steps
    else:
        from .custom_ai_demo import AI_DESCRIPTIONS, ai_method_steps
        descriptions, steps = AI_DESCRIPTIONS, ai_method_steps
    ex.descriptions = {key: (QCoreApplication.translate("ApplicationTestLabCatalog", title),
                             QCoreApplication.translate("ApplicationTestLabCatalog", text))
                       for key, title, text in descriptions}
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.presentation.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", "Демонстрация CV"))
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.final_evidence["movie_manifest"] = str(ex.output / "movie.json")
    ex.final_evidence["tour_report"] = str(ex.output / "tour-report.json")
    ex.defer(ex.recording.close)
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)
    yield from steps(ex)
    yield from ex.finish_description()
    if ex.presentation.timing.result_hold:
        yield ex.settle(ex.presentation.timing.result_hold)
    ex.screenshot("custom-method-result")
    ex.recording.close()
