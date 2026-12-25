import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.selector.application.selection_area_service import (
    SelectionAreaService as _SelectionAreaService,
)
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)


def SelectionAreaService(**kwargs):
    kwargs.setdefault("mutation_guard", lambda *_args, **_kwargs: True)
    return _SelectionAreaService(**kwargs)


_APP = QApplication.instance() or QApplication([])


class _Signal:
    def __init__(self):
        self.count = 0

    def emit(self):
        self.count += 1


class _Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = (
            SelectorMode.GUI_AUTOMATION.value
            if key == SELECTOR_APP_MODE_KEY
            else default
        )
        return expected_type(value) if expected_type is not None else value


class _Canvas:
    def __init__(self, graph: GraphManager, features: dict, settings_manager):
        self.elements_map = graph.elements
        self.features_map = features
        self.edges_map = graph.edge_objects
        self.hidden_feature_ids = set()
        self.elements_changed_signal = _Signal()
        self.features_changed_signal = _Signal()
        self.selection_area_service = SelectionAreaService(
            graph_manager=graph,
            elements_map=graph.elements,
            features_map=features,
            feature_profile_owner=SimpleNamespace(
                settings_manager=settings_manager,
            ),
        )
        self.selection_subject = SelectionSubject.none()
        self.selection_set_anchor = SelectionSubject.none()
        self.update_count = 0
        self.multi_subjects = {"element_ids": [], "feature_ids": []}

    def set_selection_subject(self, subject):
        self.selection_subject = subject

    def select_element_on_canvas(self, element_id):
        self.selection_subject = SelectionSubject.element(element_id)

    def select_feature_on_canvas(self, feature_id):
        self.selection_subject = SelectionSubject.feature(feature_id)

    def update_view(self):
        self.update_count += 1

    def set_selection_set(
        self,
        *,
        element_ids=None,
        feature_ids=None,
        anchor=None,
        subjects=None,
        reason="",
    ):
        _ = reason, subjects
        self.multi_subjects = {
            "element_ids": list(element_ids or []),
            "feature_ids": list(feature_ids or []),
        }
        self.selection_set_anchor = anchor or SelectionSubject.none()
        return True

    def clear_selection_set(self, *, reason=""):
        _ = reason
        self.multi_subjects = {"element_ids": [], "feature_ids": []}
        return True


class _MainWindow(QWidget):
    def __init__(self, graph: GraphManager, features: dict):
        super().__init__()
        self.settings_manager = _Settings()
        self.canvas_controller = _Canvas(graph, features, self.settings_manager)
        self.dirty_count = 0

    def mark_dirty(self):
        self.dirty_count += 1


def _drain_events() -> None:
    for _ in range(5):
        _APP.processEvents()


def test_explicit_element_refresh_shows_new_cv_mask_after_feature_focus(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    graph = GraphManager()
    element = ScreenElement(0, 0, 20, 20, id="1", uuid_val="u1")
    graph.add_element(element)
    feature = ImagePrimitiveFeature(id="feat_previous", kind=FeatureKind.REGION)
    main_window = _MainWindow(graph, {feature.id: feature})
    main_window.active_markup_catalog_id = "gui_automation"
    controller = InfoPanelController(main_window, graph)

    controller.update_for_new_feature_selection(feature.id)
    assert controller.current_selected_feature_id == feature.id
    assert feature.id in controller._features_for_subject_views()
    element.image_series.append(ImageAnnotationEntry(
        image_path=str(tmp_path / "mask.png"),
        cv_run_id="run_python_code",
        output_kind="mask",
        cv_metadata={
            "run_id": "run_python_code",
            "declared_output_kinds": ["mask", "text"],
            "primary_output_kind": "mask",
            "assets": [{
                "kind": "mask", "role": "standard_output",
                "path": str(tmp_path / "mask.png"),
                "artifact_ref": "outputs/mask.png",
            }],
        },
    ))
    main_window.canvas_controller.selection_subject = SelectionSubject.element(element.id)

    controller.refresh_element_tree(element.id)
    _drain_events()

    tiles = controller.view.image_series.findChildren(QWidget, "InfoPanelOutputTile")
    assert any(
        tile._output_data["cv_run_id"] == "run_python_code"
        and tile._output_data["kind"] == "mask"
        for tile in tiles
    )
    assert controller.current_selected_feature_id is None
    assert controller.current_selected_element_id == element.id
    controller.view.close()
    main_window.close()


def test_info_panel_selection_area_basket_creates_area_from_elements_and_features(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    graph = GraphManager()
    element = ScreenElement(
        10,
        12,
        40,
        44,
        id="1",
        uuid_val="u1",
        properties={"geometry_source_revision": "test-source@presentation:1"},
    )
    graph.add_element(element)
    feature = ImagePrimitiveFeature(
        id="feat_subject",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 50, "y": 55, "w": 12, "h": 10},
            source_revision="test-source@presentation:1",
        ),
    )
    features = {feature.id: feature}
    main_window = _MainWindow(graph, features)
    controller = InfoPanelController(main_window, graph)

    controller.current_selected_element_id = element.id
    controller.on_selection_area_basket_add_requested()
    controller.current_selected_feature_id = feature.id
    controller.on_selection_area_basket_add_requested()
    _drain_events()

    assert controller._selection_area_basket_element_ids == [element.id]
    assert controller._selection_area_basket_feature_ids == [feature.id]
    assert main_window.canvas_controller.multi_subjects == {
        "element_ids": [element.id],
        "feature_ids": [feature.id],
    }
    assert controller.view.element_basket.summary_label.text() == (
        "Набор области: элементов=1, признаков=1"
    )

    controller.on_selection_area_basket_create_requested()
    _drain_events()

    areas = [
        candidate
        for candidate in graph.elements.values()
        if is_selection_area(candidate)
    ]
    assert len(areas) == 1
    area = areas[0]
    assert (area.x1, area.y1, area.x2, area.y2) == (2, 4, 70, 73)
    assert element.parent_id == area.id
    assert element.id in area.children_ids
    assert feature.owner_element_id == area.id
    assert controller._selection_area_basket_element_ids == []
    assert controller._selection_area_basket_feature_ids == []
    assert main_window.canvas_controller.multi_subjects == {
        "element_ids": [],
        "feature_ids": [],
    }
    assert main_window.canvas_controller.selection_subject == SelectionSubject.element(area.id)
    assert main_window.dirty_count == 1
    assert main_window.canvas_controller.elements_changed_signal.count == 1
    assert main_window.canvas_controller.features_changed_signal.count == 1
    assert main_window.canvas_controller.update_count == 1
    assert not controller.view.element_basket.create_button.isEnabled()

    controller.view.close()
    main_window.close()


def test_info_panel_selection_area_basket_syncs_from_canvas_multi_selection(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    graph = GraphManager()
    element = ScreenElement(10, 12, 40, 44, id="1", uuid_val="u1")
    graph.add_element(element)
    feature = ImagePrimitiveFeature(
        id="feat_subject",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 50, "y": 55, "w": 12, "h": 10},
        ),
    )
    main_window = _MainWindow(graph, {feature.id: feature})
    controller = InfoPanelController(main_window, graph)

    controller.current_selected_element_id = element.id
    controller.on_canvas_selection_set_changed(
        {"element_ids": [element.id], "feature_ids": [feature.id]}
    )
    _drain_events()

    assert controller._selection_area_basket_element_ids == [element.id]
    assert controller._selection_area_basket_feature_ids == [feature.id]
    assert controller.view.element_basket.summary_label.text() == (
        "Набор области: элементов=1, признаков=1"
    )
    assert controller.view.element_basket.create_button.isEnabled()
    controller.refresh_element_tree()
    controller.on_canvas_selection_set_changed(
        {"element_ids": [element.id], "feature_ids": [feature.id]}
    )
    assert controller.view.element_tree.selected_subject_ids("element") == [element.id]
    assert controller.view.element_tree.selected_subject_ids("feature") == [feature.id]

    controller.on_tree_selection_set_requested(
        {
            "element_ids": [element.id],
            "feature_ids": [],
            "anchor_kind": "element",
            "anchor_id": element.id,
        }
    )
    assert main_window.canvas_controller.multi_subjects == {
        "element_ids": [element.id],
        "feature_ids": [],
    }
    assert main_window.canvas_controller.selection_set_anchor == SelectionSubject.element(
        element.id
    )

    controller.on_selection_area_basket_clear_requested()
    _drain_events()

    assert controller._selection_area_basket_element_ids == []
    assert controller._selection_area_basket_feature_ids == []
    assert main_window.canvas_controller.multi_subjects == {
        "element_ids": [],
        "feature_ids": [],
    }

    controller.view.close()
    main_window.close()


def test_info_panel_selects_domain_edge_from_project_graph(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    graph = GraphManager()
    graph.add_element(ScreenElement(0, 0, 10, 10, id="1", uuid_val="u1"))
    graph.add_element(ScreenElement(20, 0, 30, 10, id="2", uuid_val="u2"))
    edge = Edge(
        id="edge-graph-selection",
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
    )
    graph.add_edge_object(edge)
    main_window = _MainWindow(graph, {})
    controller = InfoPanelController(main_window, graph)

    controller.on_edge_selected_from_graph(edge.id)
    _drain_events()

    assert controller.current_selected_edge_id == edge.id
    assert main_window.canvas_controller.selection_subject == SelectionSubject.edge(
        edge.id
    )
    assert main_window.canvas_controller.update_count == 1

    controller.view.close()
    main_window.close()


def test_feature_inspector_receives_feature_relations(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    graph = GraphManager()
    graph.add_element(ScreenElement(0, 0, 10, 10, id="1", uuid_val="u1"))
    feature = ImagePrimitiveFeature(
        id="feat_relations",
        kind=FeatureKind.REGION,
    )
    edge = Edge(
        id="edge_feature_inspector",
        source=EdgeEndpoint.feature(feature.id),
        target=EdgeEndpoint.element("1"),
        edge_type=EdgeType.ASSOCIATION,
    )
    graph.add_edge_object(edge)
    main_window = _MainWindow(graph, {feature.id: feature})
    controller = InfoPanelController(main_window, graph)

    controller.update_for_new_feature_selection(feature.id)
    _drain_events()

    assert controller.view.feature_properties.relations_tree.topLevelItemCount() == 1
    issue_codes = {
        controller.view.feature_properties.issues_tree.topLevelItem(row).text(1)
        for row in range(
            controller.view.feature_properties.issues_tree.topLevelItemCount()
        )
    }
    assert "feature_display_id_missing" in issue_codes
    controller.view.feature_relation_selected.emit(edge.id)
    _drain_events()
    assert controller.current_selected_edge_id == edge.id
    assert main_window.canvas_controller.selection_subject == SelectionSubject.edge(
        edge.id
    )
    controller.view.feature_relation_endpoint_selected.emit(
        SelectionSubject.element("1")
    )
    _drain_events()
    assert controller.current_selected_element_id == "1"
    assert main_window.canvas_controller.selection_subject == SelectionSubject.element(
        "1"
    )

    controller.view.close()
    main_window.close()
