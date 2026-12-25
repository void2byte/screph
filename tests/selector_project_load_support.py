"""Headless storage-test host using the production Canvas load transaction.

The real widget lifecycle is exercised in test_selector_project_load_gui.
These hosts omit only projections and interaction owners, not the graph swap,
checkpoint, origin check, or rollback used by persistence round trips.
"""
from types import SimpleNamespace

from screen_selector.selector.application.geometry_edit_session import GeometryEditSessionManager
from screen_selector.selector.application.selection_state import SelectorSelectionState
from screen_selector.selector.domain.canvas_layers import default_canvas_layer_stack
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.canvas.adapters import project_load_state


class _Signal:
    def emit(self, *_args):
        pass


class _Layers:
    def __init__(self):
        self.stack = default_canvas_layer_stack()

    def replace_stack_silently(self, stack):
        self.stack = stack

    def publish_stack(self):
        pass


class _IdleAuthoring:
    """Finite absent-UI ports; canonical load phases remain production code."""
    is_creating_element = False
    is_creating_feature = False
    is_creating_polygon = False
    is_creating_lasso = False
    is_dragging_edge = False
    relation_pending = None

    def reset_state(self):
        pass


class _IdlePolicy:
    pending = None
    gesture_mode = None

    def reset(self):
        pass


class ProjectLoadTestHost:
    @property
    def source_revision(self):
        return self._source_revision

    @property
    def context_revision(self):
        return self._context_revision

    def initialize_project_load_host(self):
        graph = self.graph_manager
        if not isinstance(graph, GraphManager):
            graph = self.graph_manager = GraphManager()
        graph.elements = self.elements_map
        self.elements_cache = self.elements_map
        for stem in ("features", "feature_matches", "markup_groups"):
            mapping = getattr(self, f"{stem}_map", {})
            setattr(self, f"{stem}_map", mapping)
            setattr(self, f"{stem}_cache", mapping)
        self.edges_map = graph.edge_objects
        defaults = {
            "base_pixmap": None, "image_source": None,
            "image_context": CanvasImageContext.from_capture_context({}),
            "_project_generation": 0, "_source_revision": 0, "_context_revision": 0,
            "current_project_file_path": None, "current_project_name": None,
            "tree_modules_registry": [], "feature_operation_history": [],
            "hidden_element_ids": set(), "hidden_feature_ids": set(),
            "hidden_edge_ids": set(), "locked_canvas_objects": set(),
            "last_roi_element_id": None, "_selection_state": SelectorSelectionState(),
            "selected_feature_id": None, "selected_feature_match_id": None,
            "selected_edge_id": None, "hover_element_id": None, "hover_feature_id": None,
            "_subject_pick_cycle": None, "_geometry_edit_manager": GeometryEditSessionManager(),
            "_geometry_project_history_before": None,
            "frame_action_state": SimpleNamespace(isolated=frozenset(), clipboard=None),
        }
        for name, value in defaults.items():
            if not hasattr(self, name):
                setattr(self, name, value)
        self.canvas_layer_controller = _Layers()
        # Raw apply deliberately repeats the real admission check. Model each
        # idle interaction owner explicitly rather than bypassing that check.
        if getattr(self, "element_controller", None) is None:
            self.element_controller = _IdleAuthoring()
        if getattr(self, "feature_controller", None) is None:
            self.feature_controller = _IdleAuthoring()
            self.feature_controller.creation = _IdleAuthoring()
        if getattr(self, "edge_controller", None) is None:
            self.edge_controller = _IdleAuthoring()
        self.interaction_policy = _IdlePolicy()
        self.interaction_session = None
        self.input_binding = SimpleNamespace(gesture_active=False)
        self._selection_translation = None
        self._selection_drag = None
        self.object_marquee_active = False
        for name in ("elements_changed_signal", "features_changed_signal", "edges_changed_signal",
                     "markup_groups_changed_signal", "selection_subject_changed",
                     "selection_set_changed", "project_data_loaded"):
            if not hasattr(self, name):
                setattr(self, name, _Signal())

    def require_project_load_admission(self, _filepath):
        # Storage hosts have no recording, input gestures, or live Qt windows.
        if getattr(self, "_project_load_quarantined", False):
            raise RuntimeError("project_load_quarantined")

    def capture_project_load_checkpoint(self):
        return project_load_state.capture_project_load_checkpoint(self)

    def apply_prepared_project_load(self, prepared):
        project_load_state.apply_prepared_project_load(self, prepared)

    def verify_prepared_project_load(self, prepared):
        project_load_state.verify_prepared_project_load(self, prepared)

    def restore_project_load_checkpoint(self, checkpoint):
        project_load_state.restore_project_load_checkpoint(self, checkpoint)

    def accept_project_load(self, prepared):
        project_load_state.accept_project_load(self, prepared)

    def publish_project_load(self, prepared):
        return project_load_state.publish_project_load(self, prepared)

    def quarantine_project_load(self, reason):
        project_load_state.quarantine_project_load(self, reason)

    def _publish_current_image_source(self):
        self.canvas_view.base_pixmap = self.base_pixmap

    def selection_set_payload(self):
        return {kind.value: self._selection_state.ids(kind)
                for kind in (SelectionSubjectKind.ELEMENT, SelectionSubjectKind.FEATURE)}
