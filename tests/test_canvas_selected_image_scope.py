"""Selected image display follows Capture multiselection, never the playhead."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from test_canvas_object_display_mode import canvas, _source, _element
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.temporal_identity import SourceFrameRange, TimelineMappingService
from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode as Mode
from screen_selector.selector.domain.features import FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, EdgeEndpoint
from screen_selector.selector.ui.canvas.workspace.object_display_button import CanvasObjectDisplayButton


class _CapturePort(QObject):
    timeline_selection_changed = Signal()
    _selected_timeline_frame_ranges = ScreenCaptureController._selected_timeline_frame_ranges
    get_selected_timeline_frame_ranges = ScreenCaptureController.get_selected_timeline_frame_ranges
    get_selected_timeline_source_ranges = ScreenCaptureController.get_selected_timeline_source_ranges
    _on_timeline_selection_source_changed = ScreenCaptureController._on_timeline_selection_source_changed


def test_source_ranges_intersect_and_merge_without_frame_enumeration():
    def clip(asset, revision, start, end, offset):
        return dict(asset_id=asset, asset_revision_id=revision, clip_id=str(start),
                    start_frame=start, end_frame=end, source_start_frame=offset)
    mapping = TimelineMappingService(timeline_id="timeline", timeline_revision=1, clips=[
        clip("a", "r1", 10, 19, 50), clip("a", "r1", 30, 39, 50),
        clip("a", "r2", 40, 49, 50), clip("b", "r1", 100, 10**9, 0),
    ])
    assert mapping.resolve_source_ranges([]) == ()
    assert mapping.resolve_source_ranges([(11, 15), (14, 17), (32, 38), (41, 42), (100, 10**9)]) == (
        SourceFrameRange("a", "r1", 51, 58), SourceFrameRange("a", "r2", 51, 52),
        SourceFrameRange("b", "r1", 0, 10**9 - 100),
    )


def test_selected_scope_tracks_timeline_owner_undo_clear_restore_and_source(canvas, qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "timeline-selection.json")
    c = canvas.controller
    frames = FrameManager(canvas.window)
    for _ in range(4):
        frames.add_frame(_source().to_pixmap())  # Identical pixels, distinct source ordinals.
    timeline = CVAdvancedTimelineWidget(frame_source=frames)
    qtbot.addWidget(timeline)
    timeline.set_frame_count(4)
    port = _CapturePort(canvas.window)
    port.model = SimpleNamespace(frame_manager=frames)
    port.view = SimpleNamespace(get_timeline_selection_snapshot=timeline.get_interval_selection_snapshot)
    ui = SimpleNamespace(timeline_selection_changed=port.timeline_selection_changed)
    timeline.interval_selection_changed.connect(
        lambda snapshot: UIComponentsManager._on_timeline_selection_changed(ui, snapshot))
    frames.timeline_revision_changed.connect(port._on_timeline_selection_source_changed)
    canvas.owner.screen_capture_widget = port
    bridge = CaptureBridge(canvas.owner)
    port.timeline_selection_changed.connect(bridge.on_timeline_selection_changed)
    bridge.on_timeline_selection_changed()
    c.set_image_source(_source())
    refs = frames.timeline_mapping_service().resolve_source_ranges([(0, 3)])
    for ordinal in range(4):
        item = _element(str(ordinal + 10), "a" * 64, ordinal * 25)
        item.properties["geometry_source_frame_ref"] = f"{refs[0].source_ref}:{ordinal}"
        c.graph_manager.add_element(item)
    # A feature has its own exact frame identity; a digest alone is insufficient.
    for name, ordinal in (("point-selected", 1), ("point-other", 0)):
        c.features_cache[name] = ImagePrimitiveFeature(FeatureKind.PIXEL, id=name,
            point=FeaturePoint(10, 40), properties={"geometry_source_revision": "a" * 64,
            "geometry_source_frame_ref": f"{refs[0].source_ref}:{ordinal}"})
    c.graph_manager.add_element(_element("unbound", "a" * 64))
    for name, frame_ref in (
        ("other-asset", "different@revision:1"),
        ("other-revision", f"{refs[0].asset_id}@different:1"),
    ):
        item = _element(name, "a" * 64)
        item.properties["geometry_source_frame_ref"] = frame_ref
        c.graph_manager.add_element(item)
    c.edges_map["selected-edge"] = Edge(EdgeEndpoint.element("11"), EdgeEndpoint.element("13"), id="selected-edge")
    c.edges_map["other-edge"] = Edge(EdgeEndpoint.element("10"), EdgeEndpoint.element("11"), id="other-edge")
    c.set_object_display_mode(Mode.SELECTED_IMAGES)
    assert not c.visible_elements_map()
    try:
        timeline.set_current_frame(1)
        timeline.frame_selection.add_current_frame()
        assert set(c.visible_elements_map()) == {"11"}
        timeline.set_current_frame(3)
        timeline.frame_selection.add_current_frame()
        saved = timeline.get_interval_selection_snapshot()
        assert set(c.visible_elements_map()) == {"11", "13"}
        assert set(c.visible_features_map()) == {"point-selected"}
        assert {edge.id for edge in c.visible_edges_list()} == {"selected-edge"}
        timeline.set_current_frame(0)
        assert set(c.visible_elements_map()) == {"11", "13"}
        timeline.undo_interval_selection_change()
        assert set(c.visible_elements_map()) == {"11"}
        timeline.redo_interval_selection_change()
        assert set(c.visible_elements_map()) == {"11", "13"}
        timeline.clear_interval_selection()
        assert not c.visible_elements_map()
        timeline.apply_interval_selection_snapshot(saved)
        assert set(c.visible_elements_map()) == {"11", "13"}
        timeline._selection_coordinator.handle_interval_selection_started(0, True)
        assert set(c.visible_elements_map()) == {"11", "13"}
        timeline.apply_interval_selection_snapshot(saved)
        c.hidden_element_ids.add("13")
        c.update_view()
        assert set(c.visible_elements_map()) == {"11"}
        assert not c.visible_edges_list()
        frames.clear_frames()
        assert not c.selected_image_ranges_by_source
        assert not c.visible_elements_map()
        c.data_manager.trigger_auto_save.assert_not_called()
        canvas.owner.mark_dirty.assert_not_called()
    finally:
        timeline.cleanup()


def test_project_generation_invalidates_selected_ranges_and_clear_notifies(canvas):
    c = canvas.controller
    span = SourceFrameRange("asset", "rev", 1, 2)
    c.set_selected_image_ranges((span,))
    assert c.selected_image_ranges_by_source
    c._project_generation += 1  # Accepted project swap uses this same generation boundary.
    assert not c.selected_image_ranges_by_source
    events = []
    c.selected_images_changed.connect(lambda: events.append(1))
    c.project_data_loaded.emit()
    assert events == [1]
    c.set_selected_image_ranges((span,))
    c.clear_all_data()
    assert not c.selected_image_ranges_by_source
    assert len(events) == 3


@pytest.mark.parametrize("stored", [None, "all", "current_image", "selected_images"])
def test_scope_default_and_restored_choice_with_menu_cycle(canvas, tmp_path, stored):
    c = canvas.controller
    assert c.object_display_mode == Mode.CURRENT_IMAGE
    state = SelectorLocalStateService(str(tmp_path / "local.json"))
    if stored is not None:
        state.save_canvas_object_display_mode(stored)
    expected = Mode(stored) if stored else Mode.CURRENT_IMAGE
    assert state.load_canvas_object_display_mode() == expected
    button = CanvasObjectDisplayButton(c, shortcut_host=canvas.window,
                                     parent=canvas.controls, local_state=state)
    assert c.object_display_mode == expected
    assert button.scope_actions[expected].isChecked()
    button.scope_actions[Mode.SELECTED_IMAGES].trigger()
    assert state.load_canvas_object_display_mode() == Mode.SELECTED_IMAGES
    assert "не выбраны" in button.toolTip()
    c.set_selected_image_ranges((SourceFrameRange("asset", "rev", 0, 0),))
    assert "не выбраны" not in button.toolTip()
    c._project_generation += 1
    c.project_data_loaded.emit()
    assert "не выбраны" in button.toolTip()
    button.display_action.trigger()
    assert c.object_display_mode == Mode.ALL
    button.display_action.trigger()
    assert c.object_display_mode == Mode.CURRENT_IMAGE
    button.display_action.trigger()
    assert c.object_display_mode == Mode.SELECTED_IMAGES
    assert c.dataset_object_display_mode == Mode.CURRENT_IMAGE
    with pytest.raises(ValueError):
        c.set_dataset_object_display_mode(Mode.SELECTED_IMAGES)
    with pytest.raises(ValueError):
        state.save_canvas_dataset_object_display_mode(Mode.SELECTED_IMAGES)
    canvas.owner.mark_dirty.assert_not_called()
    c.data_manager.trigger_auto_save.assert_not_called()
