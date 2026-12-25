"""The narrated source must be visible and timeline changes must be real clicks."""
from types import SimpleNamespace

from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage
import pytest

from application_test_lab.intro_film import story, story_windows


def drain(flow):
    try:
        while True:
            next(flow)
    except StopIteration as done:
        return done.value


def test_current_speech_beats_are_lossless_and_separate_each_lighting_frame():
    document, _ = story.screenplay()
    parts = story.beats("experimental.intro-film-parts")
    for scene in document["scenes"][3:13]:
        assert " ".join(beat.speech_text for beat in parts if beat.source_id == scene["id"]) == scene["speech"]
    lighting = [beat for beat in parts if beat.source_id == "06"]
    assert [beat.surface for beat in lighting] == ["film-story-06" + key for key in "abcd"]
    assert [beat.speech_text.split()[0] for beat in lighting[1:]] == ["Первый", "Второй", "На"]


def test_prepare_image_completes_before_narration(monkeypatch):
    from application_test_lab import demo_errors, demo_script_runtime
    from application_test_lab.intro_film import presentation_scope
    monkeypatch.setattr(presentation_scope, "FilmPresentationScope", lambda ex: None)
    events = []
    beat = story.StoryBeat("04", "film-story-04", "Title", "Visual", "Speech", 0)
    monkeypatch.setattr(story, "beats", lambda _: (beat,))
    def attempt(_ex, _key, _title, perform, **_kwargs):
        return (yield from perform())
    monkeypatch.setattr(demo_errors, "attempt_scene", attempt)
    def run(*args, **kwargs):
        events.append("narration")
        return (yield from args[2]())
    monkeypatch.setattr(demo_script_runtime, "run_scene", run)
    def prepare():
        events.append("import-start")
        yield None
        events.append("pixels-ready")
    def action():
        events.append("point")
        yield None
        return []
    ex = SimpleNamespace(scenario_id="experimental.intro-film-parts", final_evidence={},
        parameters={}, clock=SimpleNamespace(elapsed=lambda: 0),
        recording=SimpleNamespace(start_step=lambda *a, **k: None, end_step=lambda: None),
        presentation=SimpleNamespace(present=lambda *a: None), progress=SimpleNamespace(emit=lambda *a: None))
    drain(story.present_story(ex, {beat.surface: action}, preparations={beat.surface: prepare}))
    assert events == ["import-start", "pixels-ready", "narration", "point"]


def test_timeline_changes_only_after_native_marker_click(tmp_path, monkeypatch):
    from application_test_lab.applied_capture_demo import navigation
    from application_test_lab.journeys import timeline_layout
    monkeypatch.setattr(timeline_layout, "_move_desktop_pointer", lambda *args: None)
    monkeypatch.setattr(navigation, "compact_marker_point", lambda strip, index, count: QPoint(index, count))
    images, inputs, clicks = [], [], []
    for index in range(3):
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(0xff000000 | (index + 1) * 0x334455)
        path = tmp_path / f"frame{index}.png"
        assert image.save(str(path))
        images.append(image)
        inputs.append(SimpleNamespace(path=path, sha256=str(index)))
    strip = SimpleNamespace(compact_navigation_snapshot=lambda: dict(collapsed=True, visible_start=0, visible_end=2))
    source = SimpleNamespace(image=images[0])
    def click(widget, *, position):
        assert widget is strip
        point = position()
        clicks.append(point.x())
        source.image = images[point.x()]
        yield None
    def restore():
        yield None
    def wait(predicate, _label, _timeout):
        assert predicate()
    viewport = SimpleNamespace(rect=lambda: SimpleNamespace(center=lambda: QPoint()))
    capture = SimpleNamespace(get_frame_count=lambda: 3,
        get_timeline_presentation_host=lambda: SimpleNamespace(timeline_canvas=strip))
    ex = SimpleNamespace(selector=SimpleNamespace(screen_capture_widget=capture,
        active_scroll_area=SimpleNamespace(viewport=lambda: viewport)),
        canvas=SimpleNamespace(image_source=source),
        navigation=SimpleNamespace(inputs=inputs, framing=SimpleNamespace(fit=lambda: None)),
        presentation=SimpleNamespace(click=click, panel_focus=SimpleNamespace(restore=restore),
                                     timing=SimpleNamespace(result_hold=0)),
        final_evidence={}, wait=wait, settle=lambda _: None)
    for index in (0, 1, 2, 0):
        drain(story_windows.select_photo(ex, index))
    assert clicks == [0, 1, 2, 0]
    assert [row["index"] for row in ex.final_evidence["lighting_frame_selections"]] == clicks
    capture.get_frame_count = lambda: 2
    with pytest.raises(RuntimeError, match="трёх"):
        drain(story_windows.select_photo(ex, 0))
    assert clicks == [0, 1, 2, 0]


def test_film_scope_hides_refreshed_canvas_labels_and_restores_ui(qtbot):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QWidget
    from application_test_lab.intro_film.presentation_scope import FilmPresentationScope
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    class Probe(QWidget):
        tooltip_events = 0

        def event(self, event):
            if event.type() == QEvent.Type.ToolTip:
                self.tooltip_events += 1
                return True
            return super().event(event)

    selector = QWidget()
    qtbot.addWidget(selector)
    selector.active_canvas_view = view = CanvasWidgetView(selector)
    view.resize(200, 200)
    selector.show()
    view.show()
    hint = view.frame_action_hint
    hint.setText("Object dimensions")
    hint.show()
    assert hint.isVisible()
    inside, outside = Probe(selector), Probe()
    qtbot.addWidget(outside)
    callbacks = []
    ex = SimpleNamespace(selector=selector, host=selector, final_evidence={},
        audit=SimpleNamespace(watch=lambda *_: None), defer=lambda fn: callbacks.append(fn))
    scope = FilmPresentationScope(ex)
    assert not view.cursor_hints_enabled and not hint.isVisible()
    hint.show()  # Canvas refreshes its label after every selection update.
    QApplication.processEvents()
    assert not hint.isVisible()
    QApplication.sendEvent(inside, QEvent(QEvent.Type.ToolTip))
    QApplication.sendEvent(outside, QEvent(QEvent.Type.ToolTip))
    assert inside.tooltip_events == 0 and outside.tooltip_events == 1
    callbacks[0]()
    assert view.cursor_hints_enabled and hint.isVisible()
    QApplication.sendEvent(inside, QEvent(QEvent.Type.ToolTip))
    assert inside.tooltip_events == 1
    scope.close()  # Deferred owner cleanup is idempotent.
