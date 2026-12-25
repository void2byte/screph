"""One nested boundary for bulk history, Qt notifications and autosave."""

from contextlib import contextmanager
from copy import deepcopy

from screen_selector.selector.application.undo.canvas_project_state import (
    capture_canvas_project_state,
    restore_canvas_project_state,
)
from screen_selector.selector.application.undo.snapshot_values import (
    snapshot_values_equal,
)


class CanvasMutationScope:
    def __init__(self, canvas):
        self.canvas = canvas
        self.depth = 0
        self.dirty_pending = False

    @property
    def active(self):
        return self.depth > 0

    def mark_dirty(self):
        if self.active:
            self.dirty_pending = True
        elif (
            getattr(self.canvas.main_window_logic, "project_undo_service", None) is None
        ):
            self.canvas.main_window_logic.mark_dirty()

    @contextmanager
    def transaction(self, *, label):
        canvas = self.canvas
        gateway = canvas._project_mutation_gateway()
        # Capture mandatory participants before entering the mutating body.
        before = capture_canvas_project_state(canvas)
        selection = deepcopy(canvas._selection_state)
        selected = (
            canvas.selected_feature_id,
            canvas.selected_feature_match_id,
            canvas.selected_edge_id,
        )
        dirty = bool(getattr(canvas.main_window_logic, "unsaved_changes", False))
        pending_before = self.dirty_pending
        outer = not self.active
        owners = (canvas, canvas.element_controller, canvas.feature_controller)
        blocked = [owner.blockSignals(True) for owner in owners]
        self.depth += 1
        with canvas.data_manager.auto_save_transaction():
            try:
                yield
                if gateway is not None:
                    after = capture_canvas_project_state(canvas)
                    gateway.record_applied(before, after, label=label)
            except BaseException:
                restore_canvas_project_state(canvas, before)
                canvas._selection_state.set_active(selection.active)
                canvas._selection_state.replace_selection_set(
                    selection.selection_set, anchor=selection.anchor
                )
                (
                    canvas.selected_feature_id,
                    canvas.selected_feature_match_id,
                    canvas.selected_edge_id,
                ) = selected
                self.dirty_pending = pending_before
                current_dirty = bool(
                    getattr(canvas.main_window_logic, "unsaved_changes", False)
                )
                if current_dirty != dirty:
                    (
                        canvas.main_window_logic.mark_dirty
                        if dirty
                        else canvas.main_window_logic.mark_clean
                    )()
                canvas.update_view()
                raise
            finally:
                self.depth -= 1
                for owner, previous in zip(owners, blocked):
                    owner.blockSignals(previous)
            if outer:
                self._publish(before, selection, selected)
                pending = self.dirty_pending
                self.dirty_pending = False
                if pending and gateway is None:
                    self.mark_dirty()

    def _publish(self, before, selection, selected):
        canvas = self.canvas
        for key, current, signal in (
            ("elements", canvas.elements_cache, canvas.elements_changed_signal),
            ("features", canvas.features_cache, canvas.features_changed_signal),
            (
                "markup_groups",
                canvas.markup_groups_cache,
                canvas.markup_groups_changed_signal,
            ),
            ("edges", canvas.edges_map, canvas.edges_changed_signal),
        ):
            if not snapshot_values_equal(before[key], current):
                signal.emit()
        for key in sorted(set(canvas.features_cache) - before["features"].keys()):
            canvas.feature_controller.feature_created.emit(key)
        if selection.active != canvas.selection_subject:
            canvas.selection_subject_changed.emit(canvas.selection_subject)
        if selection.selection_set != canvas.selection_set:
            canvas.selection_set_changed.emit(canvas.selection_set)
        if selected[0] != canvas.selected_feature_id:
            canvas.feature_controller.feature_selected.emit(canvas.selected_feature_id)
