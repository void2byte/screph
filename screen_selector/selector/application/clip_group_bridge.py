"""Compose Capture clip groups with Selector's existing graph presentation."""

from PySide6.QtCore import QObject

from .canvas_object_inventory import resolve_object


class ClipGroupBridge(QObject):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.capture = main_window.screen_capture_widget.controller
        self.canvas = main_window.canvas_controller
        self.info_panel = main_window.info_panel_controller.view
        self.graph = self.info_panel.element_graph
        self.capture.set_clip_group_branch_resolver(self._branch_number)
        self.capture.set_timeline_markup_reference_reader(self._markup_on_frames)
        self.capture.clip_group_branch_requested.connect(self._open_branch)

    def _branch_number(self, reference):
        return resolve_object(self.canvas, "element", reference)

    def _markup_on_frames(self, ranges):
        """Markup authored on the given timeline frames; Capture refuses to delete them."""
        from .authoring.frame_scope import markup_subjects_in_frame_ranges
        mapping = self.capture.model.frame_manager.timeline_mapping_service()
        return markup_subjects_in_frame_ranges(
            self.canvas.graph_manager.elements, self.canvas.features_cache, ranges, mapping)

    def _open_branch(self, branch_id):
        # Capture asks for a branch only after it was found.
        if self.graph.set_branch_root(branch_id):
            self.info_panel.show_element_graph()
            # Only an explicit open changes scope; playback never replaces it.
            # Presentation focus is separate from the Canvas SelectionSet.
            self.graph.select_element(branch_id)
            self.graph.graph_view.focus_selection()
