import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt

from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import (
    MainInfoPanelView,
)


@pytest.mark.parametrize("refresh_method", ["update_tree_display", "refresh_element_tree"])
def test_controller_tree_refresh_preserves_features_and_canvas_visibility(
    refresh_method, qtbot, monkeypatch, tmp_path
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    graph = GraphManager()
    ordinary = ScreenElement(0, 0, 100, 100, id="window")
    dataset_area = ScreenElement(10, 10, 30, 30, id="dataset-area")
    dataset_area.properties["learning_handoff"] = {
        "format": "screph.learning-canvas-handoff.v1",
        "route": "dataset_direct",
    }
    dataset_area.properties["learning_dataset"] = {
        "format": "screph.canvas-dataset-binding.v1",
        "dataset_id": "dataset-1",
        "name": "Buttons",
        "task_ref": "classification.single_label.v1",
    }
    for element in (ordinary, dataset_area):
        graph.add_element(element)
    ordinary_feature = ImagePrimitiveFeature(
        id="ordinary-feature", kind=FeatureKind.PIXEL, owner_element_id=ordinary.id
    )
    dataset_feature = ImagePrimitiveFeature(
        id="dataset-feature", kind=FeatureKind.PIXEL, owner_element_id=dataset_area.id
    )
    features = {feature.id: feature for feature in (ordinary_feature, dataset_feature)}
    statuses = {
        ordinary_feature.id: {
            "status": "warning", "issue_count": 1, "top_issue_code": "missing_source"
        }
    }
    panel = MainInfoPanelView(controller=None)
    qtbot.addWidget(panel)
    controller = SimpleNamespace(
        view=panel,
        selection_manager=graph,
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(hidden_feature_ids=set(features))
        ),
        current_selected_element_id=None,
        current_selected_feature_id=None,
        _canvas_selected_element_id=lambda: None,
        _features_for_subject_views=lambda: features,
        _feature_statuses_for_subject_views=lambda _features: statuses,
        _hidden_element_ids_for_tree=lambda: set(),
        _tree_module_statuses_for_tree=lambda: {},
        _edges_map=lambda: {},
        _restore_persisted_subject_focus=lambda _elements: False,
        _sync_selection_set_to_tree=lambda: None,
    )
    # Start with an existing projection: a mutation refresh must keep its features.
    panel.update_element_tree_display(
        graph.elements, None, features_data=features, hidden_feature_ids=set(features)
    )

    getattr(InfoPanelController, refresh_method)(controller)

    ordinary_row = panel.element_tree.element_item_map[ordinary_feature.id]
    assert ordinary_row.text(panel.element_tree.COL_NAME).endswith("[warning]")
    assert "missing_source" in ordinary_row.toolTip(panel.element_tree.COL_NAME)
    visibility_requests = []
    panel.element_tree.feature_visibility_toggled.connect(
        lambda identity, visible: visibility_requests.append((identity, visible))
    )
    panel.element_tree._toggle_visibility_for_element_id(ordinary_feature.id)
    assert visibility_requests == [(ordinary_feature.id, True)]
    dataset_index = panel.dataset_areas.model.subject_index("feature", dataset_feature.id)
    assert dataset_index.isValid()
    assert (
        dataset_index.data(Qt.ItemDataRole.CheckStateRole)
        == Qt.CheckState.Unchecked.value
    )
