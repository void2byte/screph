from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.application.selection_area_service import (
    SelectionAreaService as _SelectionAreaService,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.persistence.data_manager import DataManager


def SelectionAreaService(**kwargs):
    kwargs.setdefault("mutation_guard", lambda *_args, **_kwargs: True)
    return _SelectionAreaService(**kwargs)


class _Signal:
    def emit(self, *_args, **_kwargs):
        return None


class _CanvasView:
    base_pixmap = None

    def screen(self):
        return None


class _Settings:
    def __init__(self):
        self.values = {SELECTOR_APP_MODE_KEY: SelectorMode.GUI_AUTOMATION.value}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)


from tests.selector_project_load_support import ProjectLoadTestHost


class _CanvasController(ProjectLoadTestHost):
    def __init__(self):
        self.graph_manager = GraphManager()
        self.elements_map = self.graph_manager.elements
        self.features_map = {}
        self.feature_matches_map = {}
        self.canvas_view = _CanvasView()
        self.view = self.canvas_view
        self.main_window_logic = SimpleNamespace(settings_manager=_Settings())
        self.current_project_file_path = None
        self.current_project_name = None
        self.elements_changed_signal = _Signal()
        self.features_changed_signal = _Signal()
        self.initialize_project_load_host()
        self.selection_area_service = SelectionAreaService(
            graph_manager=self.graph_manager,
            elements_map=self.elements_map,
            features_map=self.features_map,
        )

    def clear_all_data(self):
        self.graph_manager.clear_all_data()
        self.features_map.clear()
        self.feature_matches_map.clear()

    def set_base_image(self, _pixmap):
        return None

    def refresh_elements_from_graph_manager(self):
        self.elements_map = self.graph_manager.elements

    def has_source_image(self):
        return False

    def update_view(self):
        return None

    def project_canvas_object_state(self):
        return {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        }

    def restore_project_canvas_object_state(self, _payload):
        return None

    def project_canvas_layer_state(self):
        return {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base", "cv", "annotations", "features", "agent", "measurements"
                )
            ]
        }

    def restore_project_canvas_layer_state(self, _payload):
        return None


def test_project_load_does_not_author_selection_area_membership(tmp_path: Path):
    save_canvas = _CanvasController()
    area = mark_as_selection_area(
        ScreenElement(0, 0, 100, 100, id="1", uuid_val="uuid_area")
    )
    area.properties["geometry_source_revision"] = "test-source@1"
    child = ScreenElement(
        10,
        10,
        20,
        20,
        id="2",
        uuid_val="uuid_child",
        properties={"geometry_source_revision": "test-source@1"},
    )
    save_canvas.graph_manager.add_element(area)
    save_canvas.graph_manager.add_element(child)
    feature = ImagePrimitiveFeature(
        id="feat_inside",
        kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 30, "y": 30, "w": 10, "h": 10},
                source_revision="test-source@1",
            ),
    )
    save_canvas.features_map[feature.id] = feature
    save_manager = DataManager(save_canvas)
    save_canvas.data_manager = save_manager
    project_path = tmp_path / "selection_area_project.json"

    assert save_manager.save_annotations(
        str(project_path),
        project_name="Selection Area Project",
    )

    load_canvas = _CanvasController()
    load_manager = DataManager(load_canvas)
    load_canvas.data_manager = load_manager
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert elements_loaded is True
    loaded_area = load_canvas.graph_manager.elements["1"]
    loaded_child = load_canvas.graph_manager.elements["2"]
    loaded_feature = load_canvas.features_map["feat_inside"]
    assert loaded_child.parent_id is None
    assert loaded_child.id not in loaded_area.children_ids
    assert loaded_feature.owner_element_id == ""
    assert loaded_area.properties["semantic_role"] == "structural_container"

    report = load_manager.current_load_report
    assert report["status"] == "ok"
