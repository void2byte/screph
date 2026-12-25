"""Canvas implementation of the shared subject-menu presentation boundary."""

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.relation_labels import format_edge_endpoint


class CanvasAuthoringMenuContext:
    def __init__(self, canvas):
        self.canvas = canvas
        self.main_window = canvas.main_window_logic
        self.selection_manager = canvas.selection_manager

    @property
    def view(self):
        return self.canvas.view

    def _features_map(self):
        return self.canvas.features_cache

    def _edges_map(self):
        return self.canvas.edges_map

    def _format_edge_endpoint(self, endpoint):
        return format_edge_endpoint(
            endpoint,
            elements=self.selection_manager.elements,
            features=self._features_map(),
            edges=self._edges_map(),
        )

    def _relation_service(self):
        return self.canvas._relation_service()

    def _selection_area_service(self):
        return self.canvas.selection_area_service

    def on_element_selected_from_tree(self, element_id):
        self.canvas._on_element_selected_from_controller(element_id)

    def on_feature_selected_from_tree(self, feature_id):
        self.canvas.feature_controller.select_feature(feature_id)

    def update_for_new_edge_selection(self, edge_id):
        self.canvas.set_selection_subject(SelectionSubject.edge(edge_id))

    def on_selection_area_refresh_requested(self):
        self.canvas.area_membership_requested.emit(self.canvas.selection_subject.id)

    def expand_tree_item(self, element_id, expanded):
        self.canvas.tree_expansion_requested.emit(element_id, expanded)

    def refresh_element_tree(self):
        # The mutation presenter has already emitted document change signals.
        self.canvas.update_view()

    def _set_status(self, message):
        from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
            report_block,
        )

        report_block(self.canvas, message)

    def _capture_canvas_project_history_boundary(self):
        gateway = self.canvas._project_mutation_gateway()
        return (
            (gateway, self.canvas, gateway.begin_checkpoint())
            if gateway is not None
            else (None, None, None)
        )

    @staticmethod
    def _record_canvas_project_history_boundary(gateway, canvas, before, *, label):
        if gateway is None or before is None:
            return False
        return gateway.record_checkpoint_applied(before, label=label)
