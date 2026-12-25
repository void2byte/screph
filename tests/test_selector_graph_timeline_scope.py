"""Graph scope and sparse timeline share one presentation owner."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QTabWidget, QVBoxLayout, QWidget

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from screen_selector.selector.ui.shell.timeline_presentations import SelectorTimelinePresentations
from tests.test_selector_timeline_presentations import Canvas, Capture, FrameManager


def _mapping(*, revision=1, reordered=False, asset_revision="rev"):
    clips = (("repeat", 0, 3, 0), ("full", 4, 15, 0)) if reordered else (
        ("full", 0, 11, 0), ("repeat", 12, 15, 0))
    return TimelineMappingService(timeline_id="timeline", timeline_revision=revision, clips=tuple(
        {"clip_id": clip, "asset_id": "asset", "asset_revision_id": asset_revision,
         "start_frame": first, "end_frame": last, "source_start_frame": source,
         "frame_count": last - first + 1}
        for clip, first, last, source in clips))


@pytest.fixture
def surface(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    timeline = CVAdvancedTimelineWidget(parent=window)
    layout.addWidget(timeline)
    tabs = window.capture_tabs = QTabWidget(window)
    layout.addWidget(tabs)
    pages = [QWidget(tabs) for _ in range(3)]
    for page, label in zip(pages, ("Capture", "Processing", "Dataset")):
        tabs.addTab(page, label)
    window.cv_panel_scroll, window.learning_workspace_tab = pages[1:]
    graph = ElementGraphWidget(window)
    layout.addWidget(graph)
    window.info_panel_controller = SimpleNamespace(view=SimpleNamespace(element_graph=graph))
    canvas = window.canvas_controller = Canvas(window)
    elements = {key: ScreenElement(id=key, name=key.title(), parent_id=parent,
                                  x1=0, y1=0, x2=10, y2=10,
                                  properties={"geometry_source_frame_ref": ref})
                for key, parent, ref in (
                    ("root", None, "asset@rev:0"), ("branch", "root", "asset@rev:1"),
                    ("child", "branch", "asset@rev:3"), ("sibling", "root", "asset@rev:8"),
                    ("obsolete", "branch", "asset@old:4"), ("unbound", "root", ""),
                    ("invalid", "branch", "7"))}
    features = {key: ImagePrimitiveFeature(kind=FeatureKind.REGION, id=key, name=key,
                                          owner_element_id=owner,
                                          properties={"geometry_source_frame_ref": f"asset@rev:{frame}"})
                for key, owner, frame in (("owned", "child", 6), ("other", "sibling", 9),
                                          ("standalone", "", 10))}
    canvas.graph_manager = SimpleNamespace(elements=elements)
    canvas.features_cache = features
    graph.update_graph(elements, "child", features_data=features)
    graph._flush_graph(force=True)
    manager = FrameManager(_mapping(), window)
    capture = window.screen_capture_widget = Capture(window)
    capture.host = timeline
    capture.controller = SimpleNamespace(model=SimpleNamespace(frame_manager=manager))
    timeline.set_frame_count(16)
    timeline.set_current_frame(11)
    selected = TimelineIntervalSelection(TimelineInterval(2, 8), selection_id="keep")
    snapshot = TimelineSelectionSnapshot((selected,), selected)
    timeline.apply_interval_selection_snapshot(snapshot)
    effects = []
    timeline.go_to_frame_requested.connect(lambda *args: effects.append(("seek", args)))
    timeline.current_frame_changed.connect(lambda *args: effects.append(("frame", args)))
    graph.element_selected.connect(lambda *args: effects.append(("selection", args)))
    binder = SelectorTimelinePresentations(window)
    assert graph.graph_view.show_all
    graph.set_show_all(False)  # These tests are about the filter; a document opens on all frames.
    window.resize(760, 760)
    window.show()
    value = SimpleNamespace(window=window, timeline=timeline, graph=graph, canvas=canvas,
                            elements=elements, features=features, manager=manager,
                            capture=capture, binder=binder, snapshot=snapshot, effects=effects)
    try:
        yield value
    finally:
        binder.cleanup()
        timeline.cleanup()
        if capture.host is not timeline:
            capture.host.cleanup()


def test_filter_and_both_toggle_controls_preserve_canonical_state(surface, qtbot):
    s = surface
    all_bound = (0, 1, 3, 6, 8, 9, 10, 12, 13, 15)
    assert s.timeline.frame_projection.frames == all_bound
    original = deepcopy((s.elements, s.features))
    full = s.timeline.header_bar.presentation_toolbar.full_timeline_button
    assert not s.graph.graph_view.show_all and not full.isChecked()
    s.graph.select_element("branch")
    qtbot.mouseClick(s.graph.branch_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 3, 6, 13, 15))
    assert s.graph.graph_view.branch_root_id == "branch"
    assert "Branch" in full.toolTip()
    # Graph filters affect edge drawing, never the authored feature membership.
    s.graph.ownership_filter.setChecked(False)
    qtbot.waitUntil(lambda: not s.graph._graph_dirty)
    assert s.timeline.frame_projection.frames == (1, 3, 6, 13, 15)
    qtbot.mouseClick(s.graph.full_graph_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames is None)
    assert full.isChecked() and s.graph.graph_view.remembered_branch_root_id == "branch"
    qtbot.mouseClick(full, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 3, 6, 13, 15))
    assert s.graph.graph_view.branch_root_id == "branch"
    assert not s.graph.full_graph_button.isChecked()
    qtbot.mouseClick(full, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.graph.full_graph_button.isChecked())
    qtbot.mouseClick(s.graph.full_graph_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not full.isChecked())
    assert s.timeline.frame_projection.frames == (1, 3, 6, 13, 15)
    assert s.timeline._state.current_frame == 11
    assert s.timeline._state.frame_count == 16
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot
    assert s.graph.graph_view._selected_node_id == "branch"
    assert (s.elements, s.features) == original
    assert s.effects == []


def test_scope_refreshes_in_place_edits_reordered_mapping_and_exact_revision(surface, qtbot):
    s = surface
    assert s.graph.set_branch_root("branch")
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 3, 6, 13, 15))
    generation = s.timeline.frame_projection.generation
    s.features["owned"].properties["geometry_source_frame_ref"] = "asset@rev:7"
    s.canvas.features_changed_signal.emit()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 3, 7, 13, 15))
    assert s.timeline.frame_projection.generation > generation
    assert s.binder._annotation_source.frame_annotation_summary(7) == "owned"
    s.elements["child"].properties["geometry_source_frame_ref"] = "asset@rev:2"
    s.canvas.elements_changed_signal.emit()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 2, 7, 13, 14))
    s.manager.mapping = _mapping(revision=2, reordered=True)
    s.manager.timeline_revision_changed.emit({"timeline_revision": 2})
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (1, 2, 5, 6, 11))
    assert s.binder._annotation_source.frame_annotation_summary(11) == "owned"
    s.manager.mapping = _mapping(revision=3, reordered=True, asset_revision="next")
    s.manager.timeline_revision_changed.emit({"timeline_revision": 3})
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == ())
    assert s.timeline.frame_projection.display_count == 0
    assert not s.graph.graph_view.show_all
    assert s.timeline._state.current_frame == 11
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot
    assert s.effects == []


def test_unmarked_document_opens_its_first_frames_on_the_whole_project(surface, qtbot):
    """An imported source in a project without frame markup is shown and navigable."""
    s = surface
    s.elements.clear()
    s.features.clear()
    s.graph.clear()
    s.canvas.elements_changed_signal.emit()
    s.canvas.features_changed_signal.emit()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == () and not s.graph._graph_dirty)
    # A new source replaces the timeline: it is cleared, then its frames arrive.
    s.manager.frames_cleared.emit()
    s.timeline.set_frame_count(0)
    s.manager.timeline_revision_changed.emit(None)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frame_count == 0)
    s.timeline.set_frame_count(16)
    s.manager.timeline_revision_changed.emit(None)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames is None)
    assert s.graph.graph_view.show_all
    assert s.timeline.frame_projection.display_count == 16
    assert s.timeline.header_bar.presentation_toolbar.full_timeline_button.isChecked()
    assert s.timeline.frame_badge.frame_spin.isEnabled()
    # The choice stays the user's: the markup filter can be turned back on.
    qtbot.mouseClick(s.timeline.header_bar.presentation_toolbar.full_timeline_button,
                     Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == ())
    s.manager.timeline_revision_changed.emit(None)
    qtbot.wait(50)
    assert s.timeline.frame_projection.frames == ()


def test_empty_markup_keeps_shared_full_timeline_toggle_available(surface, qtbot):
    s = surface
    s.elements.clear()
    s.features.clear()
    s.graph.clear()
    s.canvas.elements_changed_signal.emit()
    s.canvas.features_changed_signal.emit()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == () and not s.graph._graph_dirty)
    assert s.graph.graph_view._graph is None
    assert s.graph.full_graph_button.isEnabled()
    assert not s.graph.fit_button.isEnabled()
    assert not s.graph.zoom_in_button.isEnabled()
    full_timeline = s.timeline.header_bar.presentation_toolbar.full_timeline_button
    qtbot.mouseClick(s.graph.full_graph_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames is None)
    assert s.timeline.frame_projection.display_count == 16
    assert full_timeline.isChecked()
    qtbot.mouseClick(full_timeline, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == ())
    assert not s.graph.full_graph_button.isChecked()
    assert s.graph.full_graph_button.isEnabled()
    assert s.timeline._state.current_frame == 11
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot
    assert s.effects == []


def test_scope_rebind_empty_feature_branch_and_project_reset(surface, qtbot):
    s = surface
    s.graph.set_branch_root("owned")
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == (6,))
    replacement = CVAdvancedTimelineWidget(parent=s.window)
    s.window.layout().addWidget(replacement)
    replacement.set_frame_count(16)
    replacement.set_current_frame(11)
    replacement.apply_interval_selection_snapshot(s.snapshot)
    s.capture.host = replacement
    s.capture.timeline_presentation_host_changed.emit(replacement)
    assert replacement.frame_projection.frames == (6,)
    assert s.timeline.frame_projection.frames is None
    s.timeline.show_all_frames_requested.emit(True)
    assert not s.graph.graph_view.show_all  # Old host has no live scope control.
    s.graph.set_branch_root("unbound")
    qtbot.waitUntil(lambda: replacement.frame_projection.frames == ())
    assert replacement.frame_projection.display_count == 0
    s.graph.full_graph_button.click()
    qtbot.waitUntil(lambda: replacement.frame_projection.frames is None)
    s.canvas.project_data_loaded.emit()
    qtbot.waitUntil(lambda: s.graph.graph_view.remembered_branch_root_id is None)
    assert replacement.frame_projection.frames is None and s.graph.graph_view.show_all
    assert s.graph.graph_view.remembered_branch_root_id is None
    assert not s.graph.graph_view.can_go_back
    assert replacement._state.current_frame == 11
    assert replacement.get_interval_selection_snapshot() == s.snapshot
    assert s.effects == []


def test_same_identity_reimport_republishes_scope_and_cancels_stale_hover(surface, qtbot):
    s = surface
    frames = (1, 3, 6, 13, 15)
    s.graph.set_branch_root("branch")
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == frames)
    preview = s.timeline._hover_preview
    s.timeline.set_hover_expansion_enabled(False)
    s.timeline.set_compact_mode(False)
    s.timeline.set_hover_expanded(True)
    QApplication.processEvents()
    frame = next(frame for frame in frames
                 if not s.timeline.timeline_canvas.frame_marker_rect(frame).isEmpty())
    point = s.timeline.timeline_canvas.frame_marker_rect(frame).center().toPoint()
    strip = s.timeline.timeline_canvas
    assert strip.isVisible() and strip.frame_at_position(point) is not None
    # Dispatch the event synchronously: offscreen native cursor changes can
    # synthesize Leave while the composed window is still settling its layout.
    QApplication.sendEvent(strip, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(point), QPointF(strip.mapToGlobal(point)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert preview._frame is not None
    frame = preview._frame
    previous_generation = s.timeline.frame_projection.generation
    filters = []
    s.timeline.playback_frame_filter_changed.connect(filters.append)
    old_identity = (s.manager.mapping.timeline_id, s.manager.mapping.timeline_revision)
    s.manager.external_source_generation += 1
    s.manager.frames_cleared.emit()
    # Reset takes effect synchronously, before the coalesced new-source refresh.
    assert s.timeline.frame_projection.frames == ()
    assert filters == [()]
    assert preview._frame is None and preview._pointer is None
    assert not preview._delay.isActive() and not preview.popup.isVisible()
    stale_image = QImage(4, 4, QImage.Format.Format_ARGB32)
    stale_image.fill(Qt.GlobalColor.red)
    preview.source.ready.emit(frame, stale_image)
    assert preview._image is None and not preview.popup.isVisible()
    s.manager.mapping = _mapping()  # Reimport retained the same durable identity.
    assert (s.manager.mapping.timeline_id, s.manager.mapping.timeline_revision) == old_identity
    s.manager.timeline_revision_changed.emit({"timeline_revision": 1})
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == frames)
    assert s.timeline.frame_projection.generation > previous_generation
    assert filters[-1] == tuple((frame, frame) for frame in frames)
    assert len(filters) == 2
    # A lifecycle reset still invalidates demand when the source counter is unchanged.
    previous_generation = s.timeline.frame_projection.generation
    s.manager.frames_cleared.emit()
    assert s.timeline.frame_projection.frames == ()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames == frames)
    assert s.timeline.frame_projection.generation > previous_generation
    assert filters[-2:] == [(), tuple((frame, frame) for frame in frames)]
    assert s.graph.graph_view.branch_root_id == "branch"
    assert s.timeline._state.current_frame == 11
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot
    assert s.effects == []


def test_hidden_playhead_notice_uses_shared_scope_and_explicit_navigation(surface, qtbot):
    s = surface
    toolbar = s.timeline.header_bar.presentation_toolbar
    notice = toolbar.hidden_playhead_button
    # Frame 11 has no markup. Canvas keeps it; the strip has no cell for it
    # and says so instead of silently showing no playhead.
    assert s.timeline._state.current_frame == 11
    assert not notice.isHidden() and "12" in notice.text()
    toolbar.show_hidden_frame_action.trigger()
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames is None)
    qtbot.waitUntil(lambda: s.graph.full_graph_button.isChecked())
    assert notice.isHidden()
    assert s.timeline._state.current_frame == 11
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot
    assert s.effects == []

    qtbot.mouseClick(s.graph.full_graph_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: s.timeline.frame_projection.frames is not None)
    assert not notice.isHidden()
    assert s.effects == []
    # Only the explicit command moves the playhead, through the owner's seek.
    toolbar.nearest_visible_frame_action.trigger()
    assert s.timeline._state.current_frame == 10
    assert ("seek", (10,)) in s.effects
    assert notice.isHidden()
    assert s.timeline.get_interval_selection_snapshot() == s.snapshot

