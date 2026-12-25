"""The end-user story performed on Capture, Canvas and the native CV controls."""
from PySide6.QtCore import QPointF
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.narration import finish_speaking
from .image_preparation import PartsImagePreparation
from .story import present_story
from .story_windows import WindowStory, select_photo


class PartsStory:
    def __init__(self, ex):
        self.ex, self.nav = ex, ex.navigation
        self.preparation = ex.image_preparation = PartsImagePreparation(self.nav)
        self.windows = WindowStory(ex)

    def canvas(self):
        yield from self.ex.presentation.panel_focus.restore()
        yield from self.ex.presentation.point(self.ex.selector.active_scroll_area.viewport())

    def context(self):
        return (yield from self.windows.canvas())

    def prepare_photos(self):
        yield from self.windows.finish()
        yield from self.nav.source(preview_frames=False)
        yield from self.canvas()

    def timeline(self):
        capture = self.ex.selector.screen_capture_widget
        if capture.get_frame_count() != 3:
            raise RuntimeError("На таймлайне нет трёх исходных фотографий")
        yield from self.ex.presentation.point(capture.get_timeline_presentation_host(), allow_disabled=True)
        return [{"timeline_frames": 3}]

    def first_photo(self):
        return (yield from select_photo(self.ex, 0))

    def second_photo(self):
        return (yield from select_photo(self.ex, 1))

    def third_photo(self):
        return (yield from select_photo(self.ex, 2))

    def region(self):
        result = yield from self.nav.region()
        x, y, width, height = self.nav.contract.roi
        yield from self.nav.point_canvas(x + width / 3, y + height / 3)
        anchor = QPointF(self.ex.scene.point(x + width / 3, y + height / 3))
        before = self.ex.scene.view.scale_factor
        self.ex.selector.zoom_in_at(anchor)
        yield self.ex.settle(self.ex.presentation.timing.result_hold)
        if self.ex.scene.view.scale_factor <= before:
            raise AssertionError("Масштаб Canvas не увеличился")
        self.nav.framing.fit()
        return result

    def workspace(self):
        yield from self.canvas()
        yield from self.ex.presentation.processing_method(self.ex.panel, "Edges")
        yield self.ex.settle(self.ex.presentation.timing.feedback)
        return [{"source_and_controls": "native Selector"}]

    def lighting(self):
        result = yield from self.preparation.lighting_open()
        result += yield from self.preparation.lighting_tone()
        return result

    def comparison(self):
        result = yield from self.preparation.lighting_compare()
        result += yield from self.preparation.lighting_apply_restore()
        return result

    def segmentation(self):
        result = yield from self.preparation.segmentation_configure()
        result += yield from self.preparation.segmentation_run()
        return result

    def contours(self):
        result = yield from self.nav.configure()
        result += yield from self.nav.first()
        return result

    def mask(self):
        if "before_filter" not in self.nav.runs:
            raise PrerequisiteUnavailable("Результат поиска контуров ещё не получен")
        yield from self.ex.presentation.point(self.ex.panel.preview)
        return [self.nav.runs["before_filter"]]

    def save(self):
        if "round_parts" not in self.nav.runs:
            raise PrerequisiteUnavailable("Отфильтрованный результат ещё не получен")
        yield from self.ex.presentation.point(self.ex.panel.preview)
        yield from finish_speaking(self.ex)
        return (yield from self.nav.save())

    def recover(self, key, error):
        self.nav.recover_scene("parts-save" if key == "film-story-13b" else key, error)
        self.preparation.recover()

    def run(self):
        handlers = dict(zip(("04", "05a", "05b", "05c", "06a", "06b", "06c", "06d", "07", "08", "09a", "09b", "10a", "10b", "11a", "11b", "12", "13a", "13b"),
            (self.context, self.windows.mode, self.windows.settings, self.windows.context,
             self.timeline, self.first_photo, self.second_photo, self.third_photo,
             self.region, self.workspace, self.lighting,
             self.comparison, self.segmentation, self.preparation.segmentation_result_restore,
             self.contours, self.mask, self.nav.agent_advice, self.nav.adjust, self.save), strict=True))
        yield from present_story(self.ex, {"film-story-" + key: action for key, action in handlers.items()},
            recover=self.recover, preparations={"film-story-04": self.windows.prepare,
                "film-story-06a": self.prepare_photos, "film-story-07": self.first_photo})
