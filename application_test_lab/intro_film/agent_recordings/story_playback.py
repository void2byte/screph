"""Native offline film scenes over the verified annotation publication."""
from pathlib import Path
import shutil
from types import SimpleNamespace
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QToolTip

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.program_overview.navigation import OverviewNavigation
from application_test_lab.recorded_agent_demo.presentation import show_verified_reply
from .annotation_contract import load_annotation, relative_file
from .learning_story import LearningStory, verify_detection_copy
from .playback import reopen_annotation
from ..story import present_story


class _DocumentationNavigation(OverviewNavigation):
    """Restore before CanvasScene, with an inert deferred second close."""
    def __init__(self, ex):
        self._closed = False
        super().__init__(ex)
        # Prepare the saved help before showing the page, so this offline film
        # does not briefly start a remote page during navigation.
        page = self.main_window._page_widget_for_attr("documentation_tab")
        self._remember_tabs(page)
        self._select_saved_help(page)
        page.content_tabs.setCurrentWidget(page.help_page)

    def close(self):
        if self._closed:
            return
        # Hide the demonstrated help before restoring its original online mode.
        # Restoring the mode first would start a remote load during cleanup.
        if 0 <= self._main_nav_row < self.main_window.nav_list.count():
            self.main_window.nav_list.setCurrentRow(self._main_nav_row)
        super().close()
        self._closed = True


class AnnotationStoryPlayback:
    def __init__(self, ex):
        self.ex = ex
        self.reply = self.document = self.root = None
        self.preview_capture = None

    def prepare_annotation(self):
        directory = self.ex.parameters["recording_directory"].strip()
        if not directory:
            raise PrerequisiteUnavailable("A published annotation recording directory is required")
        self.root = Path(directory).resolve(strict=True)
        self.reply, self.document = load_annotation(self.root)

    def prepare_source_photo(self):
        from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
        from application_test_lab.guided_tour.panel_focus import FullSourceFraming
        from application_test_lab.guided_tour.recording import image_digest
        from PySide6.QtGui import QImage
        ex = self.ex
        images = [row for row in self.document["reply"]["inputs"] if row["kind"] == "image"]
        if len(images) != 1:
            raise ValueError("Annotation introduction requires exactly one reviewed photograph")
        source = relative_file(self.root, images[0]["file"])
        target = ex.output / ("annotation-source" + source.suffix)
        shutil.copyfile(source, target)
        image = QImage(str(target))
        if image.isNull():
            raise ValueError("The reviewed annotation photograph could not be decoded")
        scope = self.preview_capture = OwnedPhotoCaptureScope(ex, audit_name="film_annotation_source")
        ex.navigation = SimpleNamespace(capture_scope=scope)
        scope.replace_photo(target)
        ex.selector.screen_capture_widget.go_to_frame(0)
        expected = image_digest(image)
        yield ex.wait(lambda: image_digest(ex.canvas.image_source.image) == expected,
                      "Исходная фотография человека и бананов показана", 15)
        self.original_info_visible = ex.selector.info_dock.isVisible()
        ex.defer(ex.selector.info_dock.setVisible, self.original_info_visible)
        ex.selector.info_dock.hide()
        yield from ex.presentation.panel_focus.present_canvas(lambda: None)
        ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
        framing = FullSourceFraming(ex, (image.width(), image.height()))
        framing.fit()
        framing.install()
        scope.set_framing(framing)
        yield ex.wait(framing.visible, "Фотография целиком видна до объяснения датасета", 10)
        ex.final_evidence["annotation_source_before_narration"] = dict(
            pixel_sha256=expected, screenshot=ex.screenshot("annotation-source-before-narration"),
            import_owner="Capture.source_controller.replace_media_sources", regions_shown=False)

    def require_source_photo(self):
        if self.preview_capture is None or self.preview_capture.closed:
            raise PrerequisiteUnavailable("Исходная фотография не была показана перед задачей агенту")

    def model_context(self):
        self.require_source_photo()
        yield self.ex.settle(self.ex.presentation.timing.result_hold)
        return self.ex.final_evidence["annotation_source_before_narration"]

    def require_story(self):
        story = getattr(self.ex, "learning_story", None)
        if story is None or story.closed:
            raise PrerequisiteUnavailable("The recorded annotation has not been reopened on Canvas")
        if story.busy():
            raise PrerequisiteUnavailable("The native Learning owner has not returned")
        return story

    def require_correction(self):
        story = self.require_story()
        if story.expected is None:
            raise PrerequisiteUnavailable("The reopened Canvas correction has not completed")
        return story

    def require_dataset(self):
        story = self.require_correction()
        if not hasattr(story, "sample"):
            raise PrerequisiteUnavailable("The corrected annotation has not reached the owned dataset")
        return story

    def annotation(self):
        ex = self.ex
        from application_test_lab.narration import finish_speaking
        if self.preview_capture is not None:
            # Keep the unannotated image through the complete request, then
            # release its native Capture owner before reopening the project.
            yield from finish_speaking(ex)
            ex.presentation.panel_focus.close()
            self.preview_capture.close()
            ex.selector.info_dock.setVisible(self.original_info_visible)
        from ..localized_replies import translated_reply
        display = translated_reply(ex, self.reply)
        reply = yield from show_verified_reply(ex, self.reply, narrate=False, show_origin=False,
            **({"display": display} if display is not None else {}))
        reopened = yield from reopen_annotation(ex, self.root, self.document)
        ex.final_evidence["annotation_reopen"] = reopened
        ex.learning_story = LearningStory(ex, self.document)
        return dict(reply=reply, reopened=reopened)

    def correction(self):
        return (yield from self.require_story().correct())

    def dataset(self):
        return (yield from self.require_correction().dataset())

    def training(self):
        return (yield from self.require_dataset().training())

    def conclusion(self):
        """Hold the actual sample and its accepted Canvas geometry."""
        ex, story = self.ex, self.require_dataset()
        co, panel = story.co, story.co.detection_panel
        ex.set_host(ex.selector)
        yield from ex.presentation.panel_focus.restore()
        co.activate(open_canvas_sample=False)
        index = panel.model.ensure_sample_loaded(story.sample.sample_id)
        if not index.isValid():
            raise RuntimeError("The film sample is absent in the native dataset view")
        panel.sample_view.scrollTo(index)
        yield from ex.presentation.click(panel.sample_view.viewport(),
            position=lambda: panel.sample_view.visualRect(index).center())
        yield from ex.presentation.click(panel.open_on_canvas_button)
        yield ex.wait(lambda: co.detection_canvas.current_sample_id == story.sample.sample_id,
                      "Изображение датасета открыто на Canvas", 15)
        sample, boxes, source = verify_detection_copy(story.store, co._artifacts, story.source, story.expected)
        from application_test_lab.guided_tour.recording import image_digest
        if (ex.canvas.image_source.source_ref != sample.artifact_ref
                or co.canvas_adapter.current_sample_id != sample.sample_id
                or image_digest(ex.canvas.image_source.image) != image_digest(story.source.image)):
            raise RuntimeError("Canvas is not displaying the owned film dataset sample")
        yield from ex.presentation.panel_focus.present_canvas(lambda: None)
        ex.selector.view_transform.focus_canvas_bounds(
            (0, 0, story.source.image.width(), story.source.image.height()))
        yield ex.settle(ex.presentation.timing.feedback)
        for bounds in boxes.values():
            yield from story._point_canvas((bounds["x"] + bounds["w"] / 2,
                                           bounds["y"] + bounds["h"] / 2))
        viewport = ex.selector.active_scroll_area.viewport()
        yield from ex.presentation.point(viewport,
            position=lambda: viewport.rect().bottomRight() - QPoint(18, 18))
        QToolTip.hideText()
        yield ex.settle(ex.presentation.timing.result_hold)
        receipt = dict(owner="Learning detection Canvas", sample_id=sample.sample_id,
                       geometry_readback=boxes, source_readback=source,
                       screenshot=ex.screenshot("annotation-conclusion"), training_started=False)
        ex.final_evidence["annotation_conclusion"] = receipt
        return receipt

    def hold_conclusion(self):
        # The saved sample must be visible before its retrospective narration.
        yield self.ex.settle(self.ex.presentation.timing.result_hold)
        return self.ex.final_evidence["annotation_conclusion"]

    def documentation(self):
        ex = self.ex
        ex.presentation.panel_focus.close()
        story = getattr(ex, "learning_story", None)
        if story is not None and not story.closed:
            story.request_stop()
            yield ex.wait(lambda: not story.busy(), "Learning вернул владельца перед документацией", 45)
            try:
                story.close()
            except Exception as failure:
                ex.learning_story_cleanup_error = str(failure)
                raise
        # Capture keeps its own restoration owner in ex.navigation. Take the
        # documentation snapshot after the temporary Learning scope is gone.
        navigation = ex.help_navigation = _DocumentationNavigation(ex)
        yield from navigation.show("help")
        docs = navigation.main_window._page_widget_for_attr("documentation_tab")
        yield from ex.presentation.point(docs.nav_tree)
        yield ex.settle(ex.presentation.timing.result_hold)
        return dict(owner="MainWindow.documentation_tab", native_documentation=True)

    def recover(self, _surface, _error):
        story = getattr(self.ex, "learning_story", None)
        if story is not None and not story.closed:
            story.request_stop()


def playback_story(ex):
    playback = AnnotationStoryPlayback(ex)
    handlers = {"film-story-16a": playback.model_context, "film-story-16b": playback.annotation, "film-story-17a": playback.correction,
                "film-story-17b": playback.dataset, "film-story-18": playback.training,
                "film-story-19": playback.hold_conclusion, "film-story-20": playback.documentation}
    prerequisites = {"film-story-16a": playback.prepare_annotation,
                     "film-story-16b": playback.require_source_photo,
                     "film-story-17a": playback.require_story,
                     "film-story-17b": playback.require_correction,
                     "film-story-18": playback.require_dataset,
                     "film-story-19": playback.require_dataset}
    yield from present_story(ex, handlers, recover=playback.recover, prerequisites=prerequisites,
        preparations={"film-story-16a": playback.prepare_source_photo,
                      "film-story-19": playback.conclusion})
    ex.final_evidence.update(qualification="partial" if ex.final_evidence.get("demo_scene_errors") else "offline_shown",
                             model_requests=0, training_started=False, model_downloads=0)
