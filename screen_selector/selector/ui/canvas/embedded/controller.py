"""The Canvas controller of a small view: the document of the main Canvas with a frame of its own."""

from __future__ import annotations

from PySide6.QtCore import QEvent
from PySide6.QtGui import QKeySequence

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.ui.canvas.controller import CanvasController


class _OfDocument:
    """An attribute of the project: the main Canvas holds the only copy."""

    def __set_name__(self, owner, name):
        self._name = name

    def __get__(self, canvas, owner=None):
        return self if canvas is None else getattr(canvas.primary, self._name)

    def __set__(self, canvas, value):
        if canvas.ready:  # the base class begins with empty values of its own
            setattr(canvas.primary, self._name, value)


class _HereOnly:
    """An object of this frame is chosen here; the main timeline stays where the person left it."""

    @staticmethod
    def request(_kind, _identifier, _on_ready) -> bool:
        return False


class EmbeddedCanvasController(CanvasController):
    """Frame, selection, tool and gestures belong to the small view, everything else to ``primary``."""

    features_cache = _OfDocument()
    feature_matches_cache = _OfDocument()
    markup_groups_cache = _OfDocument()
    hidden_element_ids = _OfDocument()
    hidden_feature_ids = _OfDocument()
    hidden_edge_ids = _OfDocument()
    locked_canvas_objects = _OfDocument()
    tree_modules_registry = _OfDocument()
    feature_operation_history = _OfDocument()
    current_project_file_path = _OfDocument()
    current_project_name = _OfDocument()
    data_manager = _OfDocument()
    selection_area_service = _OfDocument()
    canvas_project_state_participants = _OfDocument()
    camera_calibration_project_service = _OfDocument()
    canvas_layer_controller = _OfDocument()
    _project_generation = _OfDocument()

    ready = False
    only: frozenset[tuple[str, str]] | None = None  # (kind, id) of what is shown; None for all objects of the frame

    def __init__(self, primary: CanvasController, view, host, parent=None) -> None:
        self.primary = primary
        super().__init__(view, primary.graph_manager, primary.selection_manager, primary.elements_cache, host,
                         default_projects_dir=primary.default_projects_dir, parent=parent)
        self._object_source_navigation = _HereOnly
        self.ready = True

    @property
    def _history_replaying(self) -> bool:
        return bool(getattr(self.primary, "_history_replaying", False))

    def _project_mutation_gateway(self):
        """A command of the history outlives this view, so it belongs to the main Canvas."""
        return None if self.mutation_scope.active else self.primary._project_mutation_gateway()

    def _shows(self, item: object) -> bool:
        kind = "feature" if isinstance(item, ImagePrimitiveFeature) else "element"
        return self.only is None or (kind, str(item.id)) in self.only

    def _selector_object_matches_current_source(self, item, *, related=None) -> bool:
        return self._shows(item) and super()._selector_object_matches_current_source(item, related=related)

    def _selector_pass_matcher(self, related):
        matches = super()._selector_pass_matcher(related)
        if self.only is None:
            return matches

        def shown(item: object) -> bool:
            return self._shows(item) and matches(item)

        shown.rejects_other_sources_cheaply = True  # and every other object of the project with them
        return shown

    def show_only(self, objects: frozenset[tuple[str, str]] | None) -> None:
        """What is not shown is not picked, moved or chosen either."""
        hides = objects is not None and (self.only is None or not self.only <= objects)
        if hides:  # an object just drawn only adds to them: its gesture goes on
            self.finalize_interaction_for_view_switch(trigger="embedded_canvas_objects")
        self.only = objects
        if hides:
            self._drop_incompatible_selection_for_source()

    def handle_frame_key_event(self, event) -> None:
        """Undo and Redo go to the project even while another field owns the history of the window."""
        drafting = self.region_draft_state()["cancel_available"]  # it takes back its own points first
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and not drafting:
            for key, step in ((QKeySequence.StandardKey.Undo, self.main_window_logic.undo),
                              (QKeySequence.StandardKey.Redo, self.main_window_logic.redo)):
                if event.matches(key):
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress:
                        step()
                    return
        super().handle_frame_key_event(event)

    def dispose(self) -> None:
        """What was begun and not finished is not an edit yet; a moved frame is one."""
        self.finalize_interaction_for_view_switch(trigger="embedded_canvas_closed")
        self.selection_navigation.stop()
        # Reference cycles of a view wait for the collector; the pictures of the frames must not.
        self.projection_hub.unregister_pane("primary")
        self.projection_hub.publish_source(None, None, source_revision=self._source_revision + 1, context_revision=0)
        self.view.set_base_pixmap(None)
        self.base_pixmap = self.image_source = None


def drop_deleted_selection(canvas: CanvasController) -> None:
    """After another view of the document has deleted an object or taken its creation back."""
    canvas._prune_selection_set(reason="document_changed_elsewhere")
    subject = canvas.selection_subject
    known = {SelectionSubjectKind.ELEMENT: canvas.elements_cache, SelectionSubjectKind.FEATURE: canvas.features_cache,
             SelectionSubjectKind.EDGE: canvas.edges_map}.get(subject.kind)
    if known is not None and subject.id not in known:
        canvas.set_selection_subject(SelectionSubject.none())


__all__ = ["EmbeddedCanvasController", "drop_deleted_selection"]
