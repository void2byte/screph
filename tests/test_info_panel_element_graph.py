from __future__ import annotations

import json
import re
from types import SimpleNamespace

from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog, QTextEdit, QWidget

from screen_selector.cv.markup_types import UAV_MARKUP_CATALOG
from screen_selector.selector.application.feature_status import FeatureStatus
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ElementType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.project_io.project_graph import ProjectGraph
from screen_selector.selector.project_io.project_graph import render_project_graph_html
from screen_selector.selector.project_io.graph_view import ProjectGraphView
from screen_selector.selector.ui.canvas.relations.controller import (EdgeController)
from screen_selector.selector.ui.info_panel.element_graph import build_element_graph
from screen_selector.selector.application.authoring.subtree import element_subtree_ids
from screen_selector.selector.ui.info_panel.views.element_properties_widget import (
    AnnotationEditorDialog,
    ElementPropertiesWidget,
)
from screen_selector.selector.ui.info_panel.views import element_properties_widget
from screen_selector.selector.ui.info_panel.views.element_graph_widget import (
    ElementGraphWidget,
)
from screen_selector.selector.ui.info_panel.views.element_tree_widget import (
    ElementTreeWidget,
)
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import (
    MainInfoPanelView,
)
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)
from screen_selector.shared.enums import InteractionMode


_APP = QApplication.instance() or QApplication([])


def test_build_element_graph_uses_project_graph_model():
    root = ScreenElement(
        id="1",
        name="Main window",
        element_type=ElementType.CONTAINER,
        x1=0,
        y1=0,
        x2=800,
        y2=600,
    )
    child = ScreenElement(
        id="2",
        name="Login button",
        element_type=ElementType.GENERIC,
        parent_id="1",
        x1=24,
        y1=48,
        x2=144,
        y2=82,
    )
    relation = Edge(
        source=EdgeEndpoint.element("2"),
        target=EdgeEndpoint.element("1"),
        edge_type=EdgeType.ASSOCIATION,
        description="returns focus",
    )

    graph = build_element_graph(
        {"1": root, "2": child},
        {"edge-1": relation},
        hidden_element_ids={"2"},
        tree_module_statuses={"1": {"freshness": "fresh"}},
    )

    assert isinstance(graph, ProjectGraph)
    nodes = {node.node_id: node for node in graph.nodes}
    assert nodes["1"].kind == "tree_module"
    assert nodes["1"].status == "ready"
    assert nodes["2"].kind == "element"
    assert nodes["2"].status == "hidden"
    assert nodes["2"].depth == 1
    assert nodes["2"].path == "Main window / Login button"
    assert {"type=generic", "hidden"} <= set(nodes["2"].tags)
    assert any(
        edge.source == "1" and edge.target == "2" and edge.kind == "hierarchy"
        for edge in graph.edges
    )
    assert any(
        edge.source == "2"
        and edge.target == "1"
        and edge.kind == "association"
        and edge.edge_id == relation.id
        for edge in graph.edges
    )


def test_build_element_graph_ignores_edges_with_missing_endpoints():
    element = ScreenElement(id="1", name="Only node", x1=0, y1=0, x2=10, y2=10)
    graph = build_element_graph(
        {"1": element},
        [
            {
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "missing"},
                "edge_type": "flow",
            }
        ],
    )

    assert [node.node_id for node in graph.nodes] == ["1"]
    assert graph.edges == ()


def test_build_element_graph_includes_owned_unowned_and_feature_relations():
    element = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    owned = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_owned",
        name="Pixel",
        owner_element_id="1",
    )
    unowned = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="feat_unowned",
        name="Region",
    )
    relation = Edge(
        source=EdgeEndpoint.feature("feat_owned"),
        target=EdgeEndpoint.feature("feat_unowned"),
        edge_type=EdgeType.ASSOCIATION,
    )

    graph = build_element_graph(
        {"1": element},
        {relation.id: relation},
        features_data={owned.id: owned, unowned.id: unowned},
    )

    nodes = {node.node_id: node for node in graph.nodes}
    assert nodes["feat_owned"].kind == "feature_pixel"
    assert nodes["feat_unowned"].kind == "feature_region"
    assert any(
        edge.source == "1"
        and edge.target == "feat_owned"
        and edge.kind == "owns_feature"
        for edge in graph.edges
    )
    assert any(
        edge.source == "feat_owned"
        and edge.target == "feat_unowned"
        and edge.kind == "association"
        for edge in graph.edges
    )
    html = render_project_graph_html(graph, compact=True)
    assert '"kind": "feature_pixel"' in html
    assert '"kind": "feature_region"' in html
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    default_node_rules = [
        declaration
        for selector, declaration in re.findall(r"([^{}]+)\{([^{}]+)\}", style)
        if selector.strip() == ".node rect"
    ]
    assert len(default_node_rules) == 1
    default_fill = re.search(r"\bfill:\s*(#[0-9a-fA-F]{6})", default_node_rules[0])
    assert default_fill and QColor(default_fill.group(1)).value() > 0


def test_build_element_graph_projects_feature_status():
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_warning",
        name="Pixel",
    )

    graph = build_element_graph(
        {},
        {},
        features_data={feature.id: feature},
        feature_statuses={
            feature.id: FeatureStatus(
                status="warning",
                issue_count=1,
                warning_count=1,
                top_issue_code="missing_owner",
            )
        },
    )

    node = {node.node_id: node for node in graph.nodes}[feature.id]
    assert node.status == "warning"
    assert "status=warning" in node.tags
    assert "issue=missing_owner" in node.tags
    assert "top=missing_owner" in node.detail


def test_build_element_graph_filters_ownership_and_user_relations():
    element = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="feat_filtered",
        owner_element_id="1",
    )
    relation = Edge(
        id="edge_filtered",
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.feature(feature.id),
        edge_type=EdgeType.ASSOCIATION,
    )

    graph = build_element_graph(
        {"1": element},
        {relation.id: relation},
        features_data={feature.id: feature},
        include_ownership_edges=False,
        include_user_relations=False,
    )

    assert {node.node_id for node in graph.nodes} == {"1", feature.id}
    assert not any(
        edge.kind in {"owns_feature", "association"}
        for edge in graph.edges
    )


def test_element_graph_displays_mode_specific_markup_type():
    element = ScreenElement(
        id="uav_1",
        name="Detected vehicle",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.uav",
        type_catalog_id="uav",
        type_id="VEHICLE",
    )

    graph = build_element_graph({"uav_1": element}, {})

    node = graph.nodes[0]
    assert "type=uav:VEHICLE" in node.tags
    assert node.detail.startswith("uav:VEHICLE")


def test_element_subtree_ids_uses_element_model_parent_links():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    child = ScreenElement(
        id="2",
        name="Child",
        parent_id="1",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
    )
    leaf = {
        "id": "3",
        "name": "Leaf",
        "parent_id": "2",
    }

    assert element_subtree_ids({"1": root, "2": child, "3": leaf}, ["1"]) == [
        "1",
        "2",
        "3",
    ]


def test_element_graph_node_visibility_control_emits_branch_root():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    child = ScreenElement(
        id="2",
        name="Child",
        parent_id="1",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
    )
    widget = ElementGraphWidget()
    emitted = []
    widget.element_visibility_toggled.connect(
        lambda element_id, visible: emitted.append((element_id, visible))
    )
    try:
        widget.update_graph({"1": root, "2": child}, "1", hidden_element_ids=set())

        widget._toggle_visibility_for_element_id("1")

        assert emitted == [("1", False)]

        widget.update_graph({"1": root, "2": child}, "1", hidden_element_ids={"1"})
    finally:
        widget.close()
        widget.deleteLater()


def test_element_graph_select_element_updates_selection_without_rebuild(monkeypatch):
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    widget = ElementGraphWidget()
    selected = []
    try:
        widget.update_graph({"1": root}, None)
        monkeypatch.setattr(
            widget,
            "_rebuild_graph",
            lambda: (_ for _ in ()).throw(AssertionError("graph was rebuilt")),
        )
        monkeypatch.setattr(widget.graph_view, "select_node", selected.append)

        widget.select_element("1")

        assert selected == ["1"]
        assert widget.selection_label.text() == "Выбран: Root"
    finally:
        widget.close()
        widget.deleteLater()


def test_hidden_element_graph_builds_only_latest_state_on_show(qtbot, monkeypatch):
    from screen_selector.selector.ui.info_panel.views import element_graph_widget

    widget = ElementGraphWidget()
    qtbot.addWidget(widget)
    calls = []
    build = element_graph_widget.build_element_graph

    def record_build(*args, **kwargs):
        calls.append(set(args[0] or {}))
        return build(*args, **kwargs)

    monkeypatch.setattr(element_graph_widget, "build_element_graph", record_build)
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    child = ScreenElement(id="2", name="Child", x1=0, y1=0, x2=10, y2=10)
    widget.update_graph({"1": root}, "1")
    widget.update_graph({"2": child}, "2")
    widget.relations_filter.setChecked(False)
    assert calls == []
    widget.show()
    assert calls == [{"2"}]
    assert {node.node_id for node in widget.graph_view._graph.nodes} == {"2"}
    widget.hide()
    widget.clear()
    assert calls == [{"2"}]
    widget.show()
    assert calls == [{"2"}, set()]
    assert widget.graph_view._graph is None


def test_info_panel_tree_updates_defer_graph_until_graph_tab(qtbot, monkeypatch, tmp_path):
    from screen_selector.selector.ui.info_panel.views import element_graph_widget

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(controller=None)
    qtbot.addWidget(view)
    view.tabs.setCurrentWidget(view.elements_tab)
    view.element_tree_tabs.setCurrentWidget(view.element_tree_block)
    view.show()
    calls = []
    build = element_graph_widget.build_element_graph

    def record_build(*args, **kwargs):
        calls.append(set(args[0] or {}))
        return build(*args, **kwargs)

    monkeypatch.setattr(element_graph_widget, "build_element_graph", record_build)
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    view.update_element_tree_display({"1": root}, "1")
    assert view.element_tree.topLevelItemCount() == 1
    assert calls == []
    view.element_tree_tabs.setCurrentWidget(view.graph_block)
    assert calls == [{"1"}]
    view.element_tree_tabs.setCurrentWidget(view.dataset_areas)
    view.update_element_tree_display({}, None)
    assert calls == [{"1"}]
    view.element_tree_tabs.setCurrentWidget(view.graph_block)
    assert calls == [{"1"}, set()]
    assert view.element_graph.graph_view._graph is None


def test_element_graph_emits_selection_when_graph_node_is_selected():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    widget = ElementGraphWidget()
    emitted = []
    widget.element_selected.connect(emitted.append)
    try:
        widget.update_graph({"1": root}, None)

        widget._on_graph_node_selected("1")

        assert emitted == ["1"]
        assert widget.selection_label.text() == "Выбран: Root"
    finally:
        widget.close()
        widget.deleteLater()


def test_ctrl_and_shift_in_the_graph_extend_the_shared_set():
    elements = {key: ScreenElement(id=key, name=key, x1=0, y1=0, x2=10, y2=10) for key in ("1", "2", "3")}
    widget = ElementGraphWidget()
    requests, menus = [], []

    def share(payload):   # Canvas answers with the set it has accepted
        requests.append(payload)
        widget.set_selection_set(payload["element_ids"], payload["feature_ids"])

    widget.selection_set_requested.connect(share)
    widget.context_menu_requested.connect(lambda anchor, chosen, _pos: menus.append((anchor, chosen)))
    try:
        widget.update_graph(elements, None)
        view = widget.graph_view
        view._emit_node_selected("1")
        assert requests == []
        view.node_picked.emit("2", True)
        assert requests[-1]["element_ids"] == ["1", "2"]   # with the node of the plain click
        assert widget.selection_label.text() == "Выбрано объектов: 2"
        view.node_picked.emit("2", False)
        assert requests[-1]["element_ids"] == ["1", "2"]   # Shift never takes out
        view.node_picked.emit("1", True)
        assert requests[-1]["element_ids"] == ["2"] and requests[-1]["anchor_id"] == "2"
        view.node_picked.emit("3", False)
        widget._on_graph_menu("3")
        widget._on_graph_menu("1")
        assert menus == [("3", ["2", "3"]), ("1", ["1"])]
        assert widget._chosen == () and view._selected_node_id == "1"
    finally:
        widget.close()
        widget.deleteLater()


def test_project_graph_html_sends_node_selection_navigation():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    graph = build_element_graph({"1": root}, {})

    html = render_project_graph_html(graph, title="test")

    assert "nodeAction('select', node.id)" in html
    assert "screph-node://${action}/${encodeURIComponent(nodeId)}" in html


def test_project_graph_html_sends_relation_selection_navigation():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    child = ScreenElement(id="2", name="Child", x1=20, y1=0, x2=30, y2=10)
    relation = Edge(
        id="relation-1",
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
    )
    graph = build_element_graph(
        {"1": root, "2": child},
        {relation.id: relation},
    )

    html = render_project_graph_html(graph, title="test")

    assert '"id": "relation-1"' in html
    assert "screph-edge://select/" in html
    assert "function selectEdge(edgeId)" in html
    assert ".edge.selectable" in html


def test_project_graph_view_emits_edge_selection():
    view = ProjectGraphView()
    emitted = []
    view.edge_selected.connect(emitted.append)
    try:
        view._emit_edge_selected("relation-1")
        assert emitted == ["relation-1"]
    finally:
        view.close()
        view.deleteLater()


def test_project_graph_page_leaves_the_menu_to_the_program():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)

    html = render_project_graph_html(build_element_graph({"1": root}, {}), title="test")

    assert "nodeAction('menu', item.dataset.id)" in html
    assert "screph-edge://menu/" in html
    assert 'id="contextMenu"' not in html


def test_project_graph_html_compact_mode_adds_visibility_controls():
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    children = {
        str(i): ScreenElement(
            id=str(i), name=f"Child {i}", parent_id="1", x1=0, y1=0, x2=5, y2=5
        )
        for i in range(2, 5)
    }
    graph = build_element_graph({"1": root, **children}, {})

    html = render_project_graph_html(
        graph,
        title="test",
        compact=True,
        show_visibility_controls=True,
    )

    payload, _ = json.JSONDecoder().raw_decode(html.split("let graph = ", 1)[1])
    width, height = payload["nodeWidth"], payload["nodeHeight"]
    assert width > payload["visibilityButtonSize"] > 0
    assert 0 < payload["labelY"] < payload["subtitleY"] < height
    boxes = [
        (pos["x"], pos["y"], pos["x"] + width, pos["y"] + height)
        for pos in payload["positions"].values()
    ]
    assert len(boxes) == 4
    for index, (left, top, right, bottom) in enumerate(boxes):
        assert 0 <= left < right <= payload["width"]
        assert 0 <= top < bottom <= payload["height"]
        for other_left, other_top, other_right, other_bottom in boxes[index + 1:]:
            assert (right < other_left or other_right < left
                    or bottom < other_top or other_bottom < top)
    assert "visibility-control" in html
    assert "nodeAction('visibility', item.dataset.id)" in html
    assert ".hidden rect { fill:" in html
    assert "function selectNode(nodeId)" in html
    assert 'id="toolbar"' not in html
    assert "detailsEl" not in html
    assert "height: 100vh" in html
    assert "graphEl.addEventListener('pointerdown'" in html
    assert (
        "event.target.closest('.node, .edge.selectable, "
        ".edge-hit, .visibility-control')" in html
    )
    assert "graphEl.scrollLeft = panState.left" in html
    assert "graphEl.classList.add('panning')" in html
    assert 'normalized.replace(/["\\\\]/g' not in html
    assert "Array.from(graphEl.querySelectorAll('.node'))" in html


def test_info_panel_reemits_graph_selection_as_tree_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    view = MainInfoPanelView(controller=None)
    emitted = []
    view.tree_element_selected.connect(emitted.append)
    try:
        view.update_element_tree_display({"1": root}, None)

        view.element_graph._on_graph_node_selected("1")

        assert emitted == ["1"]
        assert view.element_tree.currentItem().text(view.element_tree.COL_ID) == "1"
    finally:
        view.close()
        view.deleteLater()


def test_info_panel_tree_and_graph_refresh_after_hierarchy_parent_change(
    monkeypatch, tmp_path, qtbot
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=100, y2=100)
    child = ScreenElement(id="2", name="Child", x1=10, y1=10, x2=20, y2=20)
    edge = Edge(
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.HIERARCHY,
    )
    view = MainInfoPanelView(controller=None)
    try:
        view.tabs.setCurrentWidget(view.elements_tab)
        view.element_tree_tabs.setCurrentWidget(view.graph_block)
        view.show()
        view.update_element_tree_display({"1": root, "2": child}, None, edges_data={})
        qtbot.waitUntil(lambda: not view.element_graph._graph_dirty)

        assert view.element_tree.topLevelItemCount() == 2
        assert view.element_tree.element_item_map["2"].parent() is None
        assert not any(
            graph_edge.source == "1" and graph_edge.target == "2"
            for graph_edge in view.element_graph.graph_view._graph.edges
        )

        child.parent_id = "1"
        root.children_ids = ["2"]
        view.update_element_tree_display(
            {"1": root, "2": child},
            None,
            edges_data={"edge-1": edge},
        )
        qtbot.waitUntil(lambda: not view.element_graph._graph_dirty)

        assert (
            view.element_tree.element_item_map["2"].parent()
            is view.element_tree.element_item_map["1"]
        )
        assert any(
            graph_edge.source == "1"
            and graph_edge.target == "2"
            and graph_edge.kind == EdgeType.HIERARCHY.value
            for graph_edge in view.element_graph.graph_view._graph.edges
        )
    finally:
        view.close()
        view.deleteLater()


def test_edge_controller_emits_edges_changed_after_hierarchy_drag():
    graph = GraphManager()
    parent = ScreenElement(0, 0, 100, 100, id="1", name="Parent")
    child = ScreenElement(10, 10, 20, 20, id="2", name="Child")
    graph.add_element(parent)
    graph.add_element(child)

    class _SignalCanvas(QObject):
        edges_changed_signal = Signal()

        def __init__(self):
            super().__init__()
            self.data_manager = type(
                "DataManagerStub",
                (),
                {"trigger_auto_save": lambda _self: None},
            )()
            self.update_calls = 0

        def update_view(self):
            self.update_calls += 1

        @staticmethod
        def require_objects_unlocked(*_args, **_kwargs):
            return True

        @staticmethod
        def is_element_visible(_element_id):
            return True

    class _View:
        # Hit testing reads the view scale for its screen-size tolerance.
        scale_factor = 1.0

        @staticmethod
        def map_widget_to_canvas(position):
            return position

        @staticmethod
        def layer_visible(_layer_id):
            return True

        @staticmethod
        def layer_locked(_layer_id):
            return False

    class _Event:
        @staticmethod
        def position():
            return QPointF(15, 15)

    canvas = _SignalCanvas()
    canvas.view = _View()
    canvas.view.canvas_layer_states = {"annotations": {}}
    canvas.elements_cache = graph.elements
    canvas.features_cache = {}
    canvas.visible_elements_map = lambda: canvas.elements_cache
    canvas.visible_features_map = lambda: canvas.features_cache
    from screen_selector.selector.ui.canvas.adapters.visibility import VisibleFrameMaps
    canvas.visible_frame_maps = lambda *, prune=True, candidate_filter=None: VisibleFrameMaps(
        {key: item for key, item in canvas.elements_cache.items()
         if candidate_filter is None or candidate_filter(item)},
        canvas.features_cache,
    )
    canvas.hover_element_id = canvas.hover_feature_id = None
    canvas.element_controller = type("ElementFinder", (), {
        "_elements_at_point": staticmethod(lambda point: (
            item for item in graph.elements.values()
            if item.geometry_v1.contains_point((point.x(), point.y()))
        )),
    })()
    emitted = []
    canvas.edges_changed_signal.connect(lambda: emitted.append(True))
    dirty = []
    controller = EdgeController(
        _View(),
        graph,
        graph,
        graph.elements,
        type("MainWindowStub", (), {"mark_dirty": lambda _self: dirty.append(True)})(),
        canvas,
    )

    def create_subject_relation(source, target, *, edge_type):
        created = controller.relation_service.create_edge(
            EdgeEndpoint(source.kind, source.id),
            EdgeEndpoint(target.kind, target.id),
            edge_type=edge_type,
        )
        if created is not None:
            canvas.edges_changed_signal.emit()
            dirty.append(True)
        return created

    canvas.create_subject_relation = create_subject_relation
    controller._choose_relation_creation = lambda source, target: type(
        "Choice",
        (),
        {"source": source, "target": target, "edge_type": EdgeType.HIERARCHY},
    )()
    controller.is_dragging_edge = True
    controller.drag_edge_start_subject = SelectionSubject.element("1")
    controller.drag_relation_revision = controller.relation_service.revision

    try:
        assert (
            controller.handle_mouse_release(_Event(), InteractionMode.RELATION)
            is True
        )
    finally:
        controller.deleteLater()
        canvas.deleteLater()

    assert child.parent_id == "1"
    assert "2" in parent.children_ids
    assert emitted == [True]
    assert dirty == [True]


def test_info_panel_tree_displays_mode_specific_markup_type(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    element = ScreenElement(
        id="uav_1",
        name="Detected vehicle",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.uav",
        type_catalog_id="uav",
        type_id="VEHICLE",
    )
    tree = ElementTreeWidget()
    try:
        tree.update_tree({"uav_1": element}, None)

        item = tree.element_item_map["uav_1"]
        assert item.text(tree.COL_NAME) == "Detected vehicle · uav:VEHICLE"
    finally:
        tree.close()
        tree.deleteLater()


def test_element_tree_expands_columns_until_horizontal_scroll_is_available(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    element = ScreenElement(
        id="1",
        name="Root element with a very long visible hierarchy label that must scroll",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
    )
    tree = ElementTreeWidget()
    try:
        tree.resize(180, 120)
        tree.show()
        tree.update_tree({"1": element}, None)
        tree.doItemsLayout()
        tree.updateGeometry()

        assert tree.header().stretchLastSection() is False
        assert tree.header().sectionSize(tree.COL_NAME) > tree.viewport().width()
        assert tree.horizontalScrollBar().maximum() > 0
    finally:
        tree.close()
        tree.deleteLater()


def test_element_tree_feature_rows_use_internal_id_for_selection_and_context_menu(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    element = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_internal",
        display_id="7",
        name="Pixel marker",
        owner_element_id="1",
    )
    tree = ElementTreeWidget()
    clicked = []
    menu_requests = []
    tree.feature_clicked.connect(clicked.append)
    tree.context_menu_requested.connect(
        lambda item_id, selected_ids, _pos: menu_requests.append(
            (item_id, tuple(selected_ids or ()))
        )
    )
    try:
        tree.show()
        tree.update_tree({"1": element}, None, features_data={feature.id: feature})
        item = tree.element_item_map["feat_internal"]

        tree._on_item_clicked(item, tree.COL_NAME)
        tree.setCurrentItem(item)
        item.setSelected(True)
        tree._on_context_menu_requested(tree.visualItemRect(item).center())

        assert item.text(tree.COL_ID) == "7"
        assert clicked == ["feat_internal"]
        assert menu_requests == [("feat_internal", ("feat_internal",))]
    finally:
        tree.close()
        tree.deleteLater()


def test_element_tree_feature_rows_have_visibility_and_status_controls(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    element = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_internal",
        display_id="7",
        name="Pixel marker",
        owner_element_id="1",
    )
    tree = ElementTreeWidget()
    emitted = []
    tree.feature_visibility_toggled.connect(
        lambda feature_id, visible: emitted.append((feature_id, visible))
    )
    try:
        tree.update_tree(
            {"1": element},
            None,
            features_data={feature.id: feature},
            hidden_feature_ids={feature.id},
            feature_statuses={
                feature.id: {
                    "status": "warning",
                    "issue_count": 1,
                    "top_issue_code": "missing_source",
                }
            },
        )
        feature_item = tree.element_item_map[feature.id]
        element_item = tree.element_item_map[element.id]
        feature_item.setSelected(True)
        element_item.setSelected(True)

        tree._toggle_visibility_for_element_id(feature.id)

        assert emitted == [(feature.id, True)]
        assert tree.selected_subject_ids("feature") == [feature.id]
        assert tree.selected_subject_ids("element") == [element.id]
        assert feature_item.text(tree.COL_NAME).endswith("[warning]")
        assert "missing_source" in feature_item.toolTip(tree.COL_NAME)
    finally:
        tree.close()
        tree.deleteLater()


def test_element_tree_projects_shared_selection_set_without_emitting_command(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    element = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="feat_internal",
        owner_element_id=element.id,
    )
    tree = ElementTreeWidget()
    requested = []
    tree.selection_set_requested.connect(requested.append)
    try:
        tree.update_tree(
            {element.id: element},
            None,
            features_data={feature.id: feature},
        )

        tree.set_selection_set_display(
            element_ids=[element.id],
            feature_ids=[feature.id],
        )

        assert tree.selected_subject_ids("element") == [element.id]
        assert tree.selected_subject_ids("feature") == [feature.id]
        assert requested == []
    finally:
        tree.close()
        tree.deleteLater()


def test_element_tree_shows_unowned_features_as_top_level_subjects(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="feat_unowned",
        display_id="8",
        name="Detached region",
    )
    tree = ElementTreeWidget()
    try:
        tree.update_tree(
            {},
            "feat_unowned",
            features_data={feature.id: feature},
            hidden_feature_ids={"feat_unowned"},
        )

        item = tree.element_item_map["feat_unowned"]
        assert tree.topLevelItem(0) is item
        assert tree.currentItem() is item
        assert item.text(tree.COL_ID) == "8"
        assert item.toolTip(tree.COL_NAME) == "Признак скрыт на canvas"
    finally:
        tree.close()
        tree.deleteLater()


def test_info_panel_tree_uses_internal_vertical_scroll_at_min_section_height(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    elements = {
        str(index): ScreenElement(
            id=str(index),
            name=f"Element row {index}",
            x1=0,
            y1=index,
            x2=10,
            y2=index + 10,
        )
        for index in range(40)
    }
    view = MainInfoPanelView(controller=None)
    try:
        view.resize(260, 420)
        view.show()
        view.element_tree_tabs.setCurrentWidget(view.element_tree_block)
        view._set_section_heights(tree=view._MIN_HEIGHTS["tree"])
        view.update_element_tree_display(elements, None)
        view.element_tree.doItemsLayout()
        view.element_tree.updateGeometry()

        assert view.element_tree.minimumHeight() == 0
        assert view.element_tree.height() <= view.element_tree_tabs.height()
        assert view.element_tree.verticalScrollBar().maximum() > 0
    finally:
        view.close()
        view.deleteLater()


def test_project_graph_view_preserves_scroll_position_on_graph_rerender():
    assert ProjectGraphView._normalize_scroll_position(
        {"left": 128, "top": "64"}
    ) == {"left": 128, "top": 64}
    assert ProjectGraphView._normalize_scroll_position({"left": -10, "top": -3}) == {
        "left": -10,
        "top": -3,
    }


def test_project_graph_view_defers_selection_until_page_load():
    class _Page:
        def __init__(self):
            self.scripts = []

        def runJavaScript(self, script, *args):
            self.scripts.append((script, args))

    class _Web:
        def __init__(self):
            self._page = _Page()

        def page(self):
            return self._page

    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    view = ProjectGraphView()
    web = _Web()
    view._web = web
    view._graph = build_element_graph({"1": root})
    view._has_graph_page = True
    view._page_ready = False
    try:
        view.select_node("1")

        assert web.page().scripts == []

        view._on_page_load_finished(True)

        [(update_script, (_, update_finished))] = web.page().scripts
        assert "updateGraph(" in update_script
        update_finished(1)

        scripts = [entry[0] for entry in web.page().scripts]
        assert any("selectNode(\"1\")" in script for script in scripts)
        assert all("selectNode is not defined" not in script for script in scripts)
        assert all("throw new Error" not in script for script in scripts)
        assert all("console.error" not in script for script in scripts)
    finally:
        view.close()
        view.deleteLater()


def test_element_properties_type_picker_uses_catalog_and_preserves_foreign_type():
    widget = ElementPropertiesWidget()
    seen = []
    widget.markup_type_changed.connect(
        lambda catalog, type_id: seen.append((catalog, type_id))
    )
    try:
        widget.set_markup_type_catalog(
            UAV_MARKUP_CATALOG.to_dict(),
            current_type_catalog_id="industrial",
            current_type_id="PART",
        )

        foreign_row = widget.markup_type_combo.count() - 1
        assert widget.markup_type_combo.itemText(foreign_row).endswith(
            "industrial:PART"
        )
        assert widget.markup_type_combo.itemData(foreign_row) == {
            "type_catalog_id": "industrial",
            "type_id": "PART",
        }
        vehicle_row = -1
        for row in range(widget.markup_type_combo.count()):
            data = widget.markup_type_combo.itemData(row)
            if isinstance(data, dict) and data.get("type_id") == "VEHICLE":
                vehicle_row = row
                break
        assert vehicle_row >= 0

        widget.markup_type_combo.setCurrentIndex(vehicle_row)

        assert seen[-1] == ("uav", "VEHICLE")
    finally:
        widget.close()
        widget.deleteLater()


def test_annotation_editor_dialog_uses_plain_text_editor():
    dialog = AnnotationEditorDialog("first\nsecond")
    try:
        assert dialog.annotation_text() == "first\nsecond"

        dialog.text_editor.setPlainText("updated")

        assert dialog.annotation_text() == "updated"
    finally:
        dialog.close()
        dialog.deleteLater()


def test_annotation_editor_button_commits_accepted_text(monkeypatch):
    class _AcceptedEditor:
        def __init__(self, text, parent=None):
            assert text == "before"
            assert parent is widget

        def exec(self):
            return QDialog.DialogCode.Accepted

        @staticmethod
        def annotation_text():
            return "after\nline"

    widget = ElementPropertiesWidget()
    widget.set_element_data("before")
    changed = []
    widget.main_annotation_changed.connect(changed.append)
    monkeypatch.setattr(
        element_properties_widget,
        "AnnotationEditorDialog",
        _AcceptedEditor,
    )
    try:
        assert not widget.open_annotation_editor_button.icon().isNull()

        widget.open_annotation_editor_button.click()

        assert widget.main_annotation_edit.toPlainText() == "after\nline"
        assert changed == ["after\nline"]
    finally:
        widget.close()
        widget.deleteLater()


def test_main_annotation_voice_button_requests_canonical_voice_session(qtbot):
    widget = ElementPropertiesWidget()
    qtbot.addWidget(widget)
    requested = []
    widget.main_annotation_voice_requested.connect(lambda: requested.append(True))
    widget.show()

    qtbot.mouseClick(
        widget.main_annotation_voice_button,
        Qt.MouseButton.LeftButton,
    )

    assert requested == [True]
    assert not widget.main_annotation_voice_button.icon().isNull()


def test_main_annotation_voice_request_targets_selected_element():
    calls = []
    owner = SimpleNamespace(
        current_selected_element_id="element:7",
        main_window=SimpleNamespace(
            ui_manager=SimpleNamespace(
                start_voice_annotation=lambda **kwargs: calls.append(kwargs)
            )
        ),
    )

    InfoPanelController.on_main_annotation_voice_requested(owner)

    assert calls == [{"preferred_element_id": "element:7"}]


def test_info_panel_modal_text_row_uses_shared_voice_entrypoint(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    editor = QTextEdit(parent)
    requested = []
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            ui_manager=SimpleNamespace(
                start_text_dictation_for_editor=requested.append
            )
        ),
        tr=lambda text: text,
    )

    row = InfoPanelController._voice_text_input_row(
        owner,
        editor,
        tooltip="Voice note",
        accessible_name="Voice note",
        parent=parent,
    )
    row.voice_button.click()

    assert requested == [editor]


def test_annotation_editor_button_keeps_text_when_cancelled(monkeypatch):
    class _CancelledEditor:
        def __init__(self, text, parent=None):
            assert text == "unchanged"

        @staticmethod
        def exec():
            return QDialog.DialogCode.Rejected

    widget = ElementPropertiesWidget()
    widget.set_element_data("unchanged")
    changed = []
    widget.main_annotation_changed.connect(changed.append)
    monkeypatch.setattr(
        element_properties_widget,
        "AnnotationEditorDialog",
        _CancelledEditor,
    )
    try:
        widget.open_annotation_editor_button.click()

        assert widget.main_annotation_edit.toPlainText() == "unchanged"
        assert changed == []
    finally:
        widget.close()
        widget.deleteLater()


def test_element_annotation_model_echo_keeps_the_caret_position():
    widget = ElementPropertiesWidget()
    widget.set_main_annotation_text("abcd")
    widget.main_annotation_changed.connect(widget.set_main_annotation_text)
    try:
        cursor = widget.main_annotation_edit.textCursor()
        cursor.setPosition(2)
        widget.main_annotation_edit.setTextCursor(cursor)

        widget.main_annotation_edit.insertPlainText("X")

        assert widget.main_annotation_edit.toPlainText() == "abXcd"
        assert widget.main_annotation_edit.textCursor().position() == 3
    finally:
        widget.close()
        widget.deleteLater()


def test_info_panel_graph_selection_keeps_nested_graph_tab_open(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    root = ScreenElement(id="1", name="Root", x1=0, y1=0, x2=10, y2=10)
    view = MainInfoPanelView(controller=None)

    def _controller_like_handler(element_id):
        assert element_id == "1"
        view.select_element_in_graph_display(element_id)
        view.show_elements_tab()

    view.tree_element_selected.connect(_controller_like_handler)
    try:
        view.update_element_tree_display({"1": root}, None)
        view.tabs.setCurrentWidget(view.elements_tab)
        view.element_tree_tabs.setCurrentWidget(view.graph_block)

        view.element_graph._on_graph_node_selected("1")

        assert view.tabs.currentWidget() is view.elements_tab
        assert view.element_tree_tabs.currentWidget() is view.graph_block
        assert view.element_tree.currentItem().text(view.element_tree.COL_ID) == "1"
    finally:
        view.close()
        view.deleteLater()
