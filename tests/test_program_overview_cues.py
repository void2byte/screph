from types import SimpleNamespace

import pytest

from application_test_lab.program_overview.cues import CUES, wait_for_cue
from ui_common.demo_timing import DemoTiming


def test_every_overview_scene_has_a_narrated_cursor_script():
    from application_test_lab.program_overview.content import SCENES
    from application_test_lab.lighting_demo.content import SCENES as LIGHTING

    assert set(CUES) | {scene.surface for scene in LIGHTING} == {scene.surface for scene in SCENES}
    for surface, cues in CUES.items():
        assert len(cues) >= 3, surface
        positions = [fraction for fraction, _ in cues]
        assert positions[0] == 0
        assert positions == sorted(positions)
        assert all(0 <= fraction < 1 for fraction in positions)
    assert [key for _, key in CUES["canvas"]][:2] == ["search_region", "sample_region"]
    assert CUES["voice"][1][1] == "voice_task"


def test_cues_wait_on_audio_position_including_loading_and_pauses():
    state = {"duration": 0, "position": 0}
    voice = SimpleNamespace(busy=True, error="", audio=SimpleNamespace(player=SimpleNamespace(
        duration=lambda: state["duration"], position=lambda: state["position"])))
    ex = SimpleNamespace(demo_narration=voice, wait=lambda predicate, *_: predicate,
                         presentation=SimpleNamespace(timing=DemoTiming(pointer_move=1)))
    predicate = next(wait_for_cue(ex, .5))
    assert not predicate()  # Media is not loaded yet.
    state["duration"] = 20000
    state["position"] = 5000
    assert not predicate()
    assert not predicate()  # Wall time / a user pause must not advance the cue.
    state["position"] = 9000
    assert predicate()  # Arrive around the midpoint after pointer travel.
    voice.error = "Audio unavailable"
    with pytest.raises(RuntimeError, match="Audio unavailable"):
        predicate()


def test_cue_wait_finishes_when_clip_finishes_early():
    voice = SimpleNamespace(busy=True, error="", audio=SimpleNamespace(player=SimpleNamespace(
        duration=lambda: 20000, position=lambda: 3000)))
    ex = SimpleNamespace(demo_narration=voice, wait=lambda predicate, *_: predicate,
                         presentation=SimpleNamespace(timing=DemoTiming()))
    predicate = next(wait_for_cue(ex, .8))
    assert not predicate()
    voice.busy = False
    assert predicate()


def test_canvas_region_highlight_tracks_zoom_and_clips_to_viewport(qtbot):
    from PySide6.QtWidgets import QScrollArea, QWidget
    from application_test_lab.program_overview.targets import CanvasRegion
    from application_test_lab.guided_tour.visibility import clipped_rect

    # Production Canvas is a QWidget in a QScrollArea, not a QGraphicsView.
    class CanvasView(QWidget):
        scale_factor = 1

        def map_canvas_to_widget(self, point):
            return point * self.scale_factor

    area = QScrollArea()
    qtbot.addWidget(area)
    view = CanvasView()
    view.resize(768, 512)
    area.setWidget(view)
    area.resize(480, 320)
    area.show()
    element = SimpleNamespace(x1=150, y1=100, x2=250, y2=180)
    target = CanvasRegion(view, element, "sample_region")
    initial = target.rect()
    view.scale_factor = 1.5
    changed = target.rect()
    assert changed.width() > initial.width()
    area.horizontalScrollBar().setValue(250)
    visible = clipped_rect(target, area)
    from PySide6.QtCore import QPoint
    origin = view.mapFromGlobal(area.viewport().mapToGlobal(QPoint()))
    assert area.viewport().rect().translated(origin).contains(visible)
    assert visible.width() <= changed.width()


def test_code_cue_resolves_the_monaco_widget_not_its_editor_port(qtbot):
    from PySide6.QtWidgets import QWidget
    from application_test_lab.program_overview.targets import resolve_target

    editor = QWidget()
    qtbot.addWidget(editor)
    code = SimpleNamespace(result_text=SimpleNamespace(widget=lambda: editor))
    nav = SimpleNamespace(selector=object(), ex=SimpleNamespace(host=SimpleNamespace(codegen_widget=code)))
    generator = resolve_target(nav, "code_editor")
    with pytest.raises(StopIteration) as result:
        next(generator)
    assert result.value.value is editor
