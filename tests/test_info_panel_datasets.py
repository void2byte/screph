import os
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTranslator
from PySide6.QtWidgets import QApplication, QMainWindow

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.domain.dataset_relations import dataset_model_properties
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.project_io.project_graph import render_project_graph_html
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)
from screen_selector.selector.ui.info_panel.controllers.inspector_actions import selection
from screen_selector.selector.ui.info_panel.dataset_projection import inspector_objects
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import (
    MainInfoPanelView,
)

_APP = QApplication.instance() or QApplication([])


def _binding(key="ds1", name="Кнопки"):
    return {
        "format": "screph.canvas-dataset-binding.v1",
        "dataset_id": key,
        "name": name,
        "task_ref": "classification.single_label.v1",
    }


def _area(identity="crop", binding=True):
    area = ScreenElement(10, 10, 30, 35, id=identity, name=identity)
    area.properties["learning_handoff"] = {
        "format": "screph.learning-canvas-handoff.v1",
        "route": "dataset_direct",
    }
    if binding:
        area.properties["learning_dataset"] = _binding()
        area.properties["learning_annotation"] = {
            "format": "screph.canvas-dataset-annotation.v1",
            "dataset_id": "ds1",
            "class_id": "positive",
            "class_name": "Активная кнопка",
        }
    return area


def _objects():
    ordinary = ScreenElement(0, 0, 100, 100, id="window", name="Окно")
    crop = _area()
    source, target = EdgeEndpoint.element(ordinary.id), EdgeEndpoint.element(crop.id)
    elements = {ordinary.id: ordinary, crop.id: crop}
    edge = Edge(
        source=source,
        target=target,
        edge_type=EdgeType.DATASET_MODEL,
        properties=dataset_model_properties(source, target, elements),
    )
    return ordinary, crop, elements, {edge.id: edge}


@pytest.fixture
def panel(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    view = MainInfoPanelView(controller=None)
    yield view
    view.close()
    view.deleteLater()
    _APP.processEvents()


def test_pending_area_refreshes_on_data_change_without_reselection(panel):
    from PySide6.QtCore import QObject, Signal
    from screen_selector.selector.ui.info_panel.controllers.inspector_actions.tree import refresh_dataset_areas

    class Canvas(QObject):
        elements_changed_signal = Signal()
        hidden_feature_ids = set()

        def visible_features_map(self):
            return {}

    canvas = Canvas()
    pending = _area(binding=False)
    current = {pending.id: pending}
    panel.update_element_tree_display(current, pending.id)
    assert panel.dataset_areas.model.subject_index('dataset', 'pending:').isValid()
    controller = SimpleNamespace(
        view=panel, selection_manager=SimpleNamespace(elements=current),
        main_window=SimpleNamespace(canvas_controller=canvas),
        _edges_map=lambda: {}, _hidden_element_ids_for_tree=lambda: set(),
    )
    canvas.elements_changed_signal.connect(lambda: refresh_dataset_areas(controller))
    # Data publication keeps identity/selection; no selection signal is emitted.
    current[pending.id] = _area()
    canvas.elements_changed_signal.emit()
    model = panel.dataset_areas.model
    assert not model.subject_index('dataset', 'pending:').isValid()
    dataset = model.subject_index('dataset', 'ds1')
    assert dataset.isValid() and 'Кнопки' in dataset.data()
    assert 'Активная кнопка' in model.index(0, 0, dataset).data()


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_dataset_checkbox_waits_for_native_model_change_before_rebuild(panel, qtbot, kind):
    ordinary, crop, elements, edges = _objects()
    feature = ImagePrimitiveFeature(
        id="feature", kind=FeatureKind.PIXEL, owner_element_id=crop.id
    )
    features = {feature.id: feature}
    identity = crop.id if kind == "element" else feature.id
    changes = []
    changing_item = False

    def rebuild(visible=True):
        hidden = set() if visible else {identity}
        panel.update_element_tree_display(
            elements, None, edges_data=edges, features_data=features,
            hidden_element_ids=hidden if kind == "element" else set(),
            hidden_feature_ids=hidden if kind == "feature" else set(),
        )

    def apply_visibility(received_id, visible, *_args):
        # In the real controller this refresh clears/deletes the sending item.
        assert not changing_item
        assert received_id == identity
        changes.append(visible)
        rebuild(visible)

    widget = panel.dataset_areas
    signal = (widget.element_visibility_toggled if kind == "element"
              else widget.feature_visibility_toggled)
    signal.connect(apply_visibility)
    rebuild()
    index = widget.model.subject_index(kind, identity)
    changing_item = True
    for state in (Qt.CheckState.Unchecked, Qt.CheckState.Checked, Qt.CheckState.Unchecked):
        widget.model.setData(index, state, Qt.ItemDataRole.CheckStateRole)
    changing_item = False
    assert changes == []
    qtbot.waitUntil(lambda: len(changes) == 3)
    assert changes == [False, True, False]
    assert widget.model.subject_index(kind, identity).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked.value


@pytest.mark.parametrize("kind", ["element", "feature"])
@pytest.mark.parametrize("replacement", ["removed", "same_id_new_object"])
def test_dataset_checkbox_discards_request_for_replaced_subject(panel, kind, replacement):
    ordinary, crop, elements, edges = _objects()
    feature = ImagePrimitiveFeature(
        id="feature", kind=FeatureKind.PIXEL, owner_element_id=crop.id
    )
    features = {feature.id: feature}
    panel.update_element_tree_display(elements, None, edges_data=edges, features_data=features)
    widget = panel.dataset_areas
    identity = crop.id if kind == "element" else feature.id
    changes = []
    signal = (widget.element_visibility_toggled if kind == "element"
              else widget.feature_visibility_toggled)
    signal.connect(lambda *args: changes.append(args))
    widget.model.setData(widget.model.subject_index(kind, identity), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    if replacement == "removed":
        elements, features, edges = {ordinary.id: ordinary}, {}, {}
    else:
        elements, features = deepcopy(elements), deepcopy(features)
    panel.update_element_tree_display(elements, None, edges_data=edges, features_data=features)
    QCoreApplication.sendPostedEvents(widget, QEvent.Type.MetaCall)
    assert changes == []
    if replacement != "removed":
        assert widget.model.subject_index(kind, identity).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value


def test_dataset_projection_preserves_relation_snapshot_and_canonical_objects():
    ordinary, crop, elements, edges = _objects()
    crop.properties["learning_dataset"] = _binding("ds2", "Другой датасет")
    crop.properties.pop("learning_annotation")
    crop.parent_id = ordinary.id
    ordinary.children_ids = [crop.id]
    feature = ImagePrimitiveFeature(
        id="feature", kind=FeatureKind.PIXEL, owner_element_id=crop.id
    )
    before = deepcopy((elements, edges))

    result = inspector_objects(elements, {feature.id: feature}, edges)

    assert set(result.elements) == {ordinary.id}
    assert set(result.dataset_areas) == {crop.id}
    assert not result.features and result.dataset_features == {feature.id: feature}
    assert set(result.datasets) == {"ds1", "ds2"}
    assert result.connections[0].dataset_key == "ds1"
    assert result.connections[0].target == "dataset:ds1"
    assert result.edges == {}
    assert (elements, edges) == before


def test_normal_views_show_linked_datasets_and_dataset_tab_owns_image_areas(panel):
    panel.tabs.setCurrentWidget(panel.elements_tab)
    panel.element_tree_tabs.setCurrentWidget(panel.graph_block)
    panel.show()
    ordinary, crop, elements, edges = _objects()
    unrelated = _area("unrelated")
    unrelated.properties["learning_dataset"] = _binding("ds2", "Иконки")
    unrelated.properties.pop("learning_annotation")
    elements[unrelated.id] = unrelated
    feature = ImagePrimitiveFeature(
        id="feature", kind=FeatureKind.PIXEL, owner_element_id=crop.id
    )
    panel.update_element_tree_display(
        elements, ordinary.id, edges_data=edges, features_data={feature.id: feature}
    )

    assert set(panel.element_tree.element_item_map) == {ordinary.id}
    graph = panel.element_graph.graph_view._graph
    assert {node.node_id for node in graph.nodes} == {ordinary.id, "dataset:ds1"}
    assert graph.edges[0].edge_id in edges
    assert graph.edges[0].kind == "dataset_model"
    reference_row = panel.element_tree.element_item_map[ordinary.id].child(0)
    assert reference_row.text(0) == "Датасет: Кнопки"
    assert "модель" in reference_row.text(1)
    assert not reference_row.icon(0).isNull()
    visibility = []
    panel.element_tree.element_visibility_toggled.connect(lambda *args: visibility.append(args))
    panel.element_tree._toggle_visibility_for_element_id(ordinary.id)
    assert visibility == [(ordinary.id, False)]
    assert panel.dataset_areas.contains_element(unrelated.id)
    assert panel.dataset_areas.contains_feature(feature.id)
    panel.element_graph.relations_filter.setChecked(False)
    assert {node.node_id for node in panel.element_graph.graph_view._graph.nodes} == {
        ordinary.id
    }
    panel.clear_all_ui()
    panel.retranslate_ui()
    assert not panel.element_tree._dataset_rows
    assert panel.dataset_areas.model.rowCount() == 0


@pytest.mark.parametrize("surface", ["tree", "graph"])
def test_dataset_reference_opens_dataset_without_selecting_synthetic_canvas_id(
    panel, surface
):
    ordinary, crop, elements, edges = _objects()
    crop.properties["learning_dataset"] = _binding("ds2", "Другой датасет")
    crop.properties.pop("learning_annotation")
    panel.update_element_tree_display(elements, ordinary.id, edges_data=edges)
    emitted = []
    panel.tree_element_selected.connect(emitted.append)
    if surface == "graph":
        panel.element_graph._on_graph_node_selected("dataset:ds1")
    else:
        row = panel.element_tree.element_item_map[ordinary.id].child(0)
        panel.element_tree._on_item_clicked(row, 0)
    assert not emitted
    assert panel.element_tree_tabs.currentWidget() is panel.dataset_areas
    assert panel.dataset_areas.tree.currentIndex().data(Qt.ItemDataRole.UserRole) == (
        "dataset",
        "ds1",
    )
    assert "Кнопки" in panel.dataset_areas.summary_label.text()
    assert "Областей на Canvas: 0" in panel.dataset_areas.summary_label.text()
    assert panel.dataset_areas.relations.count() == 1
    assert panel.details_group.isHidden()
    assert panel.persisted_focused_element_id() == ordinary.id


def test_image_specific_relation_is_explicit_and_keeps_its_edge_identity(panel):
    panel.tabs.setCurrentWidget(panel.elements_tab)
    panel.element_tree_tabs.setCurrentWidget(panel.graph_block)
    panel.show()
    ordinary, crop, elements, _ = _objects()
    edge = Edge(
        source=EdgeEndpoint.element(crop.id),
        target=EdgeEndpoint.element(ordinary.id),
        edge_type=EdgeType.ASSOCIATION,
    )
    panel.update_element_tree_display(elements, None, edges_data={edge.id: edge})
    row = panel.element_tree.element_item_map[ordinary.id].child(0)
    assert "изображение" in row.text(1)
    projected = panel.element_graph.graph_view._graph.edges[0]
    assert (projected.source, projected.target, projected.edge_id) == (
        "dataset:ds1",
        ordinary.id,
        edge.id,
    )
    panel.show_dataset_area(crop.id)
    emitted = []
    panel.graph_edge_selected.connect(emitted.append)
    panel.dataset_areas.relations.itemClicked.emit(
        panel.dataset_areas.relations.item(0)
    )
    assert emitted == [edge.id]


def test_canvas_dataset_selection_refreshes_once_and_reselection_updates_summary(
    panel, monkeypatch
):
    ordinary, crop, elements, edges = _objects()
    panel.update_element_tree_display(elements, ordinary.id, edges_data=edges)
    selected = []
    original_select = panel.dataset_areas.select_element

    def select_dataset_area(identity):
        selected.append(identity)
        original_select(identity)

    monkeypatch.setattr(panel.dataset_areas, "select_element", select_dataset_area)
    controller = SimpleNamespace(
        view=panel,
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(selected_feature_match_id=None)
        ),
        current_selected_element_id=None,
        current_selected_match_id=None,
        _update_selection_area_basket_ui=lambda: None,
        _update_view_for_selected_element=lambda _identity: pytest.fail(
            "warm dataset selection must not repeat the details selection"
        ),
    )

    selection.update_for_new_selection(controller, crop.id)

    assert selected == [crop.id]
    assert controller.current_selected_element_id == crop.id
    assert panel.dataset_areas.current_subject() == ("element", crop.id)
    assert panel.persisted_focused_subject() == ("element", crop.id)
    assert panel.element_tree_tabs.currentWidget() is panel.dataset_areas
    assert panel.dataset_areas.relations.count() == 1
    assert "Кнопки" in panel.dataset_areas.summary_label.text()
    assert panel.details_group.isHidden()

    crop.properties["learning_dataset"]["name"] = "Новые кнопки"
    selection.update_for_new_selection(controller, crop.id)

    assert selected == [crop.id, crop.id]
    assert "Новые кнопки" in panel.dataset_areas.summary_label.text()
    assert panel.dataset_areas.relations.count() == 1


@pytest.mark.parametrize("ordinary_tab", ["graph", "tree"])
def test_canvas_creation_selection_import_and_normal_return(
    monkeypatch, tmp_path, ordinary_tab, qtbot
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    graph = GraphManager()
    ordinary = ScreenElement(0, 0, 100, 100, id="window", name="Окно")
    graph.add_element(ordinary)
    settings = SimpleNamespace(
        get_setting=lambda key, default=None, expected_type=None: (
            "general" if key == "selector.app_mode" else default
        )
    )
    logic = SimpleNamespace(
        settings_manager=settings,
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
        mark_dirty=lambda: None,
    )
    canvas_view = CanvasWidgetView()
    canvas = CanvasController(
        view=canvas_view,
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=logic,
    )
    window = QMainWindow()
    window.canvas_controller, window.settings_manager = canvas, settings
    window.active_markup_catalog_id = "general_image"
    controller = InfoPanelController(window, graph)
    canvas.selection_subject_changed.connect(controller.update_for_selection_subject)
    canvas.elements_changed_signal.connect(controller.refresh_element_tree)
    canvas.selection_set_changed.connect(controller.on_canvas_selection_set_changed)
    controller.element_selected_in_panel.connect(
        lambda identity: canvas.set_selection_subject(
            SelectionSubject.element(identity)
        )
    )
    view = controller.view
    try:
        view.element_tree_tabs.setCurrentWidget(
            view._element_tab_widget_for_key(ordinary_tab)
        )
        controller.refresh_element_tree()
        canvas.set_selection_subject(SelectionSubject.element(ordinary.id))
        pending = _area(binding=False)
        graph.add_element(pending)
        # Selection can arrive before the normal refresh after creation.
        canvas.set_selection_subject(SelectionSubject.element(pending.id))
        assert view.element_tree_tabs.currentWidget() is view.dataset_areas
        assert view.details_group.isHidden()
        assert view.dataset_areas.contains_element(pending.id)
        assert "ожидает импорта" in view.dataset_areas.summary_label.text()

        updated = deepcopy(pending)
        updated.properties = _area().properties
        canvas.update_element(updated)
        assert "Активная кнопка" in view.dataset_areas.summary_label.text()
        assert set(view.element_tree.element_item_map) == {ordinary.id}
        model = view.dataset_areas.model
        model.setData(model.subject_index("element", pending.id), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
        qtbot.waitUntil(lambda: pending.id in canvas.hidden_element_ids)
        assert pending.id in canvas.hidden_element_ids
        assert canvas.selection_subject == SelectionSubject.none()
        assert not view.dataset_areas.tree.currentIndex().isValid()
        model.setData(model.subject_index("element", pending.id), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        qtbot.waitUntil(lambda: pending.id not in canvas.hidden_element_ids)

        canvas.set_selection_subject(SelectionSubject.element(ordinary.id))
        assert (
            view.element_tree_tabs.currentWidget()
            is view._element_tab_widget_for_key(ordinary_tab)
        )
        assert not view.details_group.isHidden()
        view.dataset_areas.select_element(None)
        index = view.dataset_areas.model.subject_index("element", pending.id)
        view.dataset_areas.tree.setCurrentIndex(index)
        assert canvas.selection_subject == SelectionSubject.element(pending.id)
        assert view.element_tree_tabs.currentWidget() is view.dataset_areas

        graph.remove_element(pending.id)
        canvas.set_selection_subject(SelectionSubject.none())
        controller.refresh_element_tree()
        assert not view.dataset_areas.contains_element(pending.id)
        assert view.dataset_areas.model.rowCount() == 0
    finally:
        window.close()
        canvas_view.close()
        window.deleteLater()
        canvas_view.deleteLater()
        _APP.processEvents()


def test_dataset_tab_persists_in_local_layout_state(panel):
    panel.show_dataset_tab()
    state = SelectorLocalStateService().load_info_panel_view_state()
    assert state.active_element_view_tab == "datasets"
    restored = MainInfoPanelView(controller=None)
    try:
        assert restored.element_tree_tabs.currentWidget() is restored.dataset_areas
    finally:
        restored.close()
        restored.deleteLater()


def test_dataset_extended_selection_preserves_other_tab_subjects(panel, qtbot):
    from PySide6.QtTest import QTest

    first, second = _area("first"), _area("second")
    panel.update_element_tree_display({first.id: first, second.id: second}, first.id)
    panel.show_dataset_area(first.id)
    panel.resize(480, 600)
    panel.show()
    panel.set_selection_set_in_tree_display({"element_ids": ["ordinary", first.id]})
    emitted = []
    panel.tree_selection_set_requested.connect(emitted.append)
    _APP.processEvents()
    index = panel.dataset_areas.model.subject_index("element", second.id)
    QTest.mouseClick(
        panel.dataset_areas.tree.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        panel.dataset_areas.tree.visualRect(index).center(),
    )
    assert set(emitted[-1]["element_ids"]) == {"ordinary", first.id, second.id}
    assert emitted[-1]["anchor_kind"] == "element"


def test_dataset_relations_fit_inside_narrow_info_panel(panel):
    ordinary, crop, elements, edges = _objects()
    panel.update_element_tree_display(elements, crop.id, edges_data=edges)
    panel._set_section_heights(tree=320)
    panel.resize(330, 400)
    panel.show_dataset_area(crop.id)
    panel.show()
    _APP.processEvents()
    relations = panel.dataset_areas.relations
    assert relations.isVisible()
    assert relations.height() >= relations.sizeHintForRow(0)
    bottom = relations.mapTo(panel, QPoint(0, relations.height())).y()
    assert bottom <= panel.height()
    assert panel.dataset_areas.tree.columnWidth(
        1
    ) < panel.dataset_areas.tree.columnWidth(0)


@pytest.mark.parametrize(
    "locale, tab_label, prefix",
    [
        ("en_US", "Datasets", "Dataset: "),
        ("zh_CN", "数据集", "数据集："),
    ],
)
def test_dataset_inspector_retranslates_without_changing_selection(
    panel, locale, tab_label, prefix
):
    ordinary, crop, elements, edges = _objects()
    panel.update_element_tree_display(elements, ordinary.id, edges_data=edges)
    panel.show_dataset_reference("ds1")
    translator = QTranslator()
    catalog = Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"
    assert translator.load(str(catalog))
    _APP.installTranslator(translator)
    try:
        panel.retranslate_ui()
        assert (
            panel.element_tree_tabs.tabText(panel.element_tree_tabs.currentIndex())
            == tab_label
        )
        assert panel.dataset_areas.summary_label.text().startswith(prefix + "Кнопки")
        assert panel.dataset_areas.tree.currentIndex().data(
            Qt.ItemDataRole.UserRole
        ) == ("dataset", "ds1")
        assert (
            panel.element_tree.element_item_map[ordinary.id].child(0).text(0)
            == prefix + "Кнопки"
        )
    finally:
        _APP.removeTranslator(translator)
        panel.retranslate_ui()


def test_dataset_graph_has_explicit_dataset_presentation(panel):
    panel.tabs.setCurrentWidget(panel.elements_tab)
    panel.element_tree_tabs.setCurrentWidget(panel.graph_block)
    panel.show()
    ordinary, crop, elements, edges = _objects()
    panel.update_element_tree_display(elements, ordinary.id, edges_data=edges)
    graph = panel.element_graph.graph_view._graph
    dataset = next(node for node in graph.nodes if node.kind == "dataset")
    assert "Кнопки" in dataset.label
    assert dataset.depth > next(
        node.depth for node in graph.nodes if node.node_id == ordinary.id
    )
    html = render_project_graph_html(graph, compact=True, show_visibility_controls=True)
    assert "dataset_color=#" in html
    assert "Источник моделей" in html
    assert '"kind": "dataset_model"' in html
    assert "node.kind !== 'dataset'" in html
