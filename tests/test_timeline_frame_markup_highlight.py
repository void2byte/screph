"""Markup of the current Timeline frame is a view aid in Canvas, tree and graph."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMenu

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.application.authoring.frame_scope import frame_markup_subjects
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.views.element_tree_widget import ElementTreeWidget


def _mapping():
    return TimelineMappingService(timeline_id="timeline", timeline_revision=1, clips=[
        {"clip_id": "first", "asset_id": "asset", "asset_revision_id": "revision",
         "source_start_frame": 10, "start_frame": 0, "end_frame": 4, "frame_count": 5},
        {"clip_id": "repeat", "asset_id": "asset", "asset_revision_id": "revision",
         "source_start_frame": 12, "start_frame": 8, "end_frame": 9, "frame_count": 2},
    ])


def _element(identifier, ordinal=None, revision="revision", parent=None):
    ref = f"asset@{revision}:{ordinal}" if ordinal is not None else ""
    return ScreenElement(0, 0, 4, 4, id=identifier, parent_id=parent,
                         properties={"geometry_source_frame_ref": ref})


def _feature(identifier, owner, ordinal):
    return SimpleNamespace(id=identifier, owner_element_id=owner,
                           properties={"geometry_source_frame_ref": f"asset@revision:{ordinal}"})


def test_frame_subjects_follow_exact_placements_including_repeated_clips():
    elements = {item.id: item for item in (
        _element("on-2", 12), _element("on-1", 11), _element("old", 12, revision="old"),
        _element("unbound"),
    )}
    features = {"feature": _feature("feature", "on-1", 12)}
    mapping = _mapping()

    # Source ordinal 12 is placed at canonical frame 2 and again at frame 8.
    assert frame_markup_subjects(elements, features, 2, mapping) == (("on-2",), ("feature",))
    assert frame_markup_subjects(elements, features, 8, mapping) == (("on-2",), ("feature",))
    assert frame_markup_subjects(elements, features, 1, mapping) == (("on-1",), ())
    assert frame_markup_subjects(elements, features, 4, mapping) == ((), ())
    assert frame_markup_subjects(elements, features, 2, None) == ((), ())


def test_tree_marks_frame_rows_without_selection_and_keeps_mark_after_rebuild(qtbot):
    tree = ElementTreeWidget()
    qtbot.addWidget(tree)
    elements = {"root": {"id": "root", "name": "Root"},
                "a": {"id": "a", "name": "A", "parent_id": "root"},
                "b": {"id": "b", "name": "B", "parent_id": "root"}}
    tree.update_tree(elements, "b")
    emitted = []
    tree.selection_set_requested.connect(emitted.append)

    tree.set_frame_markup_highlight(("a",))

    marked = tree.FRAME_MARKUP_BACKGROUND
    assert tree.element_item_map["a"].background(0).color() == marked
    assert tree.element_item_map["b"].background(0).style() == Qt.BrushStyle.NoBrush
    assert list(tree.selected_subject_ids("element")) == ["b"]

    tree.update_tree(elements, "b")
    assert tree.element_item_map["a"].background(0).color() == marked

    tree.set_frame_markup_highlight(("b",))
    assert tree.element_item_map["a"].background(0).style() == Qt.BrushStyle.NoBrush
    assert tree.element_item_map["b"].background(0).color() == marked
    tree.set_frame_markup_highlight(())
    assert all(item.background(0).style() == Qt.BrushStyle.NoBrush for item in tree.element_item_map.values())
    assert emitted == []


def test_graph_view_keeps_frame_marks_until_its_page_can_apply_them():
    from screen_selector.selector.project_io.graph_view import ProjectGraphView

    view = SimpleNamespace(_frame_markup_node_ids=(), _web=None, _graph=None, _page_ready=False)
    view._apply_frame_markup = lambda: ProjectGraphView._apply_frame_markup(view)
    ProjectGraphView.set_frame_markup_nodes(view, ["b", "a", "", "a"])
    assert view._frame_markup_node_ids == ("a", "b")


class _Frames(QObject):
    current_frame_changed = Signal(int)
    frame_count_changed = Signal(int)
    frames_cleared = Signal()
    timeline_revision_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.current = 2

    def get_frame_count(self):
        return 10

    def get_current_frame_number(self):
        return self.current

    def timeline_mapping_service(self):
        return _mapping()


class _Canvas(QObject):
    elements_changed_signal = Signal()
    features_changed_signal = Signal()
    project_data_loaded = Signal()

    def __init__(self, elements):
        super().__init__()
        self.graph_manager = SimpleNamespace(elements=elements)
        self.features_cache = {}
        self.view = SimpleNamespace(marked=None)
        self.view.set_frame_markup_highlight = lambda ids: setattr(self.view, "marked", tuple(ids))


def test_highlighter_follows_the_playhead_in_canvas_tree_and_graph(qtbot):
    from screen_selector.selector.ui.shell.frame_markup_highlight import SelectorFrameMarkupHighlight

    tree = ElementTreeWidget()
    qtbot.addWidget(tree)
    elements = {item.id: item for item in (_element("on-2", 12), _element("on-1", 11))}
    tree.update_tree(elements, None)
    graph = SimpleNamespace(nodes=None)
    graph.set_frame_markup_nodes = lambda ids: setattr(graph, "nodes", tuple(ids))
    frames, canvas = _Frames(), _Canvas(elements)
    window = QObject()
    window.canvas_controller = canvas
    window.screen_capture_widget = SimpleNamespace(
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=frames)))
    window.info_panel_controller = SimpleNamespace(view=SimpleNamespace(
        element_tree=tree, element_graph=SimpleNamespace(graph_view=graph)))

    highlight = SelectorFrameMarkupHighlight(window)
    qtbot.waitUntil(lambda: canvas.view.marked == ("on-2",))
    assert graph.nodes == ("on-2",)
    assert tree.frame_markup_ids == {"on-2"}

    frames.current = 1
    frames.current_frame_changed.emit(1)
    qtbot.waitUntil(lambda: canvas.view.marked == ("on-1",))
    assert graph.nodes == ("on-1",) and tree.frame_markup_ids == {"on-1"}

    frames.current = 4
    frames.current_frame_changed.emit(4)
    qtbot.waitUntil(lambda: canvas.view.marked == ())
    assert graph.nodes == () and tree.frame_markup_ids == frozenset()
    highlight.cleanup()


def test_open_in_cv_menu_action_selects_object_and_shows_processing_tab(qtbot):
    from screen_selector.selector.ui.cv_compute_actions import add_open_cv_binding_action

    calls = []
    window = SimpleNamespace(
        deferred_cv_binding=SimpleNamespace(has_binding=lambda element_id: element_id == "bound"),
        canvas_controller=SimpleNamespace(
            selection_subject=SimpleNamespace(id="other"),
            select_element_on_canvas=lambda element_id: calls.append(("select", element_id))),
        capture_bridge=SimpleNamespace(show_cv_panel=lambda: calls.append(("show",))),
    )
    menu = QMenu()
    qtbot.addWidget(menu)

    assert add_open_cv_binding_action(menu, window, "plain") is None
    action = add_open_cv_binding_action(menu, window, "bound")
    assert action.objectName() == "openDeferredCVInPanel"
    action.trigger()
    assert calls == [("select", "bound"), ("show",)]
