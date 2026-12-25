"""Offline recorded answers; no import of production authoring or model dispatch."""
from pathlib import Path
import shutil
from types import SimpleNamespace
from time import monotonic

from PySide6.QtCore import QTimer
from application_test_lab.program_overview.execution import ProgramOverviewExecution
from application_test_lab.recorded_agent_demo.contracts import load_recording
from application_test_lab.recorded_agent_demo.presentation import show_verified_reply
from . import REPLAY_ID
from .inputs import IDS
from .annotation_contract import load_annotation, relative_file, verify_inputs, inert_regions
from ..content import REPLAY_SCENES, ANNOTATION_RESULT


def reopen_annotation(ex, root, document):
    """Load an owned working copy using the current canonical project owner."""
    from .replay_capture import OwnedReplayCaptureScope, relocate_photo_timeline
    from screen_selector.selector.persistence.serialization.elements import screen_element_to_dict
    from application_test_lab.guided_tour.recording import image_digest
    project = document["project"]
    destination = ex.output / "replay-project"
    destination.mkdir(exist_ok=False)
    for row in project["files"]:
        original = relative_file(root, row["file"])
        target = destination / row["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
    images = [row for row in document["reply"]["inputs"] if row["kind"] == "image"]
    if len(images) != 1: raise ValueError("Annotation recording must have one source image")
    original = relative_file(root, images[0]["file"])
    owned_image = destination / "replay-source" / original.name
    owned_image.parent.mkdir()
    shutil.copyfile(original, owned_image)
    canonical = destination / project["canonical_file"]
    from ..localized_replies import localize_annotation_copy
    display_regions, translation_receipt = localize_annotation_copy(ex, canonical, document)
    state = relocate_photo_timeline(canonical, owned_image)
    scope = OwnedReplayCaptureScope(ex, audit_name="film_recording_replay_capture")
    ex.navigation = SimpleNamespace(capture_scope=scope)
    # The result descriptor resolves geometry, but Capture's project lifecycle
    # reads the sidecar beside the loaded path. Open the genuine canonical
    # entry so its recorded timeline is restored by that same owner.
    entry = canonical
    scope.load_project(entry, state)
    yield ex.wait(lambda: ex.selector.screen_capture_widget.get_frame_count() == 1,
                  "Capture открыл сохранённое исходное изображение", 15)
    ex.selector.screen_capture_widget.go_to_frame(0)
    ids = document["owner_receipt"]["created_ids"]
    actual = inert_regions([screen_element_to_dict(ex.canvas.elements_map[identity]) for identity in ids])
    if actual != display_regions or image_digest(ex.canvas.image_source.image) != project["pixel_sha256"]:
        raise ValueError("Reopened owner geometry or source differs from the recorded publication")
    if translation_receipt is not None:
        ex.final_evidence["annotation_label_translation"] = translation_receipt
    ex.selector.fit_image_action.trigger()
    yield from ex.presentation.point(ex.selector.active_scroll_area.viewport())
    yield ex.settle(ex.presentation.timing.result_hold)
    screenshot = ex.screenshot("reopened-annotation")
    from hashlib import sha256
    return {"owner": "Canvas.load_project", "working_copy": str(entry), "created_ids": ids,
            "source_canonical_sha256": project["canonical_sha256"],
            "canonical_sha256": sha256(canonical.read_bytes()).hexdigest(), "geometry_readback": True,
            "pixel_readback": True, "screenshot": screenshot,
            "timeline_id": state.timeline_id, "source_binding_verified": True,
            "historical_authority_restored": False, "model_requests": 0}


def playback_journey(ex):
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.journeys.save_context import preserve_save_context
    from application_test_lab.demo_errors import attempt_scene, SceneFailure
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.defer(ex.selector.restoreGeometry, ex.selector.saveGeometry())
    ex.selector.showMaximized()
    yield ex.wait(ex.selector.isMaximized, "Selector развёрнут для фильма", 10)
    preserve_save_context(ex)
    from application_test_lab.guided_tour.recording import TourRecording
    ex.recording = TourRecording(ex, video=ex.parameters.get("record_video", False),
                                 fps=int(ex.parameters.get("video_fps", "24")))
    ex.defer(ex.recording.close)
    ex.final_evidence["movie_manifest"] = str(ex.output / "movie.json")
    ex.final_evidence["tour_report"] = str(ex.output / "tour-report.json")
    if ex.parameters.get("story_mode"):
        from .story_playback import playback_story
        yield from playback_story(ex)
        ex.recording.close()
        return
    scene_id = ex.parameters["scene_id"]
    from application_test_lab.narration import start_speaking, finish_speaking
    from PySide6.QtCore import QCoreApplication
    item = REPLAY_SCENES[scene_id]
    def show():
        if not ex.parameters["recording_directory"].strip():
            raise ValueError("A published recording directory is required; no model fallback")
        root = Path(ex.parameters["recording_directory"]).resolve(strict=True)
        ex.recording.start_step({"id": item.surface}, item.speech_text, record=True)
        start_speaking(ex, QCoreApplication.translate("ApplicationTestLabCatalog", item.speech_text))
        if scene_id == "16":
            reply, document = load_annotation(root)
        else:
            reply = load_recording(IDS[scene_id], root=root)
            verify_inputs(list(reply.inputs), root)
            if scene_id == "14":
                from .code import verify_code_review
                ex.final_evidence["code_review"] = verify_code_review(reply.answer, root)
        # The screenplay owns its one spoken disclosure in scene 13. Origin
        # stays inspectable in JSON/evidence, without repeated film badges.
        from ..localized_replies import translated_reply
        display = translated_reply(ex, reply)
        result = yield from show_verified_reply(ex, reply, narrate=False, show_origin=False,
            **({"display": display} if display is not None else {}))
        yield from finish_speaking(ex)
        ex.recording.end_step()
        if scene_id == "16":
            ex.recording.start_step({"id": ANNOTATION_RESULT.surface}, ANNOTATION_RESULT.speech_text, record=True)
            start_speaking(ex, QCoreApplication.translate("ApplicationTestLabCatalog", ANNOTATION_RESULT.speech_text))
            ex.final_evidence["annotation_reopen"] = yield from reopen_annotation(ex, root, document)
            yield from finish_speaking(ex)
            ex.recording.end_step()
        return result
    outcome = yield from attempt_scene(ex, "film-agent-" + scene_id, "Сохранённый ответ агента", show)
    ex.final_evidence.update(qualification="failed" if isinstance(outcome, SceneFailure) else "offline_shown",
                             model_requests=0)
    ex.recording.close()


class FilmRecordingReplayExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=REPLAY_ID, parameters=parameters,
                         journey=playback_journey, parent=parent)
        self._story_finish = None
        self._story_finish_deadline = None
        self._story_restoring = False

    def screenshot(self, name):
        if self.read_only:
            return ""
        path = self.output / f"{name}.png"
        host = getattr(self, "host", None) or self.selector
        from application_test_lab.guided_tour.window_capture import capture_window
        with self.cursor.without_drawing():
            if not capture_window(host).image.save(str(path)):
                raise RuntimeError("Could not save the visible recorded reply")
        return str(path)

    def start(self):
        super().start()
        manager = self.selector.ui_manager
        self._owns_demonstration_magnifier = True
        self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
        self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done or getattr(self, "_story_restoring", False): return
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            voice.stop()
        recording = getattr(self, "recording", None)
        if recording is not None:
            try:
                recording.close()
            except Exception as failure:
                error = (error + "; recording cleanup failed: " + str(failure)).lstrip("; ")
                blocked = False
        if self.cancel_requested:
            self.final_evidence["qualification"] = "cancelled"
        story = getattr(self, "learning_story", None)
        if story is not None:
            self.timer.stop()
            if self._story_finish is None:
                self._story_finish = error, details, blocked
                self._story_finish_deadline = monotonic() + 45
                try:
                    if not story.closed:
                        story.request_stop()
                except Exception as failure:
                    self.context.session_tainted = True
                    self._story_finish = (error + "; Learning stop failed: " + str(failure)).lstrip("; "), details, False
            error, details, blocked = self._story_finish
            cleanup_error = getattr(self, "learning_story_cleanup_error", "")
            if cleanup_error:
                self.context.session_tainted = True
                self._abort_story_cleanup((error + "; Learning story cleanup failed: " + cleanup_error).lstrip("; "), details)
                return
            if not story.closed and story.busy() and monotonic() < self._story_finish_deadline:
                QTimer.singleShot(50, lambda: self._finish(*self._story_finish[:2], blocked=self._story_finish[2]))
                return
            try:
                self._story_restoring = True
                navigation = getattr(self, "help_navigation", None)
                if navigation is not None:
                    navigation.close()
                    self.help_navigation = None
                story.close()
            except Exception as failure:
                self.context.session_tainted = True
                error = (error + "; Learning story cleanup failed: " + str(failure)).lstrip("; ")
                self._abort_story_cleanup(error, details)
                return
            finally:
                self._story_restoring = False
        from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
        outcome = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if outcome is not None:
            super()._finish(outcome[0], outcome[1], blocked=outcome[2])

    def _abort_story_cleanup(self, error, details):
        """Fail without restoring Capture/Canvas under a live native owner."""
        self.done = True
        self.final_evidence.update(qualification="cancelled" if self.cancel_requested else "failed",
                                   learning_cleanup_failed=True, restoration_deferred=True)
        try:
            for call in getattr(self.learning_story, "calls", ()):
                call.close()
            if self.flow is not None and not getattr(self.flow, "gi_running", False):
                self.flow.close()
            self.cursor.stop()
            from ui_common.presentation_input import release_presented_input
            release_presented_input(self.learning_story.mouse_receipt)
            self.learning_story.mouse_receipt = None
        except Exception as failure:
            error += "; input cleanup failed: " + str(failure)
        try:
            self.final_evidence.update(steps=self.journal.steps, steps_path=self.journal.save())
        except Exception as failure:
            error += "; evidence failed: " + str(failure)
        self.failed.emit(error, details)
