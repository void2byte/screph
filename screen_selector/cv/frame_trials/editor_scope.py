"""Temporary shared authoring draft for timeline trial inputs.

The ordinary ROI configuration remains owned by its existing stores. This
binding borrows the same widgets while retaining their exact ordinary draft.
"""

from copy import deepcopy
from PySide6.QtCore import QCoreApplication

from ..panel.constants import snapshot_algo_mode_selection, restore_algo_mode_selection
from ..panel.params import CONTROL_ATTRS, TOGGLE_ATTRS
from ..panel.settings_access import load_cv_panel_method_params_snapshot_for_panel
from ..pipeline.authoring_scope import active_authoring_scope


class TrialEditorScope:
    def __init__(self, panel, on_authored):
        self.panel = panel
        self.workspace = getattr(panel, "pipeline_editor", None)
        self.on_authored = on_authored
        self.active = False
        self.binding = False
        self.generation = 0
        self.ordinary = None
        self._method_params = {}
        self._controls = []

    def _context_identity(self):
        canvas = getattr(getattr(self.panel, "mw", None), "canvas_controller", None)
        manager = getattr(getattr(self.panel, "_capture_model", None), "frame_manager", None)
        token_getter = getattr(self.panel, "current_selection_context_token", None)
        token = token_getter().stable_key if callable(token_getter) else None
        return (getattr(canvas, "_project_generation", None), token,
                getattr(manager, "timeline_id", None),
                getattr(manager, "timeline_revision", None),
                getattr(manager, "external_source_generation", None))

    def _project_identity(self):
        mw = getattr(self.panel, "mw", None)
        canvas = getattr(mw, "canvas_controller", None)
        data_manager = getattr(mw, "data_manager", None)
        token_getter = getattr(self.panel, "current_selection_context_token", None)
        token = token_getter() if callable(token_getter) else None
        return (getattr(canvas, "_project_generation", None),
                getattr(data_manager, "current_project_id", None),
                getattr(token, "project_ref", None))

    def enter(self):
        if self.active or active_authoring_scope(self.panel) is not None:
            raise RuntimeError("The CV editor already has a temporary authoring owner.")
        workspace = self.workspace = self.panel.pipeline_editor
        # Flush only ordinary pending writes, before installing the binding.
        if workspace.linear_editor._pipeline_save_pending:
            workspace.linear_editor._flush_pending_pipeline_save()
        if workspace._method_flow_save_pending:
            workspace._flush_pending_method_flow_save()
        self._method_params = load_cv_panel_method_params_snapshot_for_panel(self.panel)
        self._method_params.update(deepcopy(getattr(self.panel, "_method_params_by_mode", {})))
        editor = getattr(self.panel, "method_params_editor", None)
        self.ordinary = {
            "selection": snapshot_algo_mode_selection(self.panel),
            "method_params": deepcopy(getattr(self.panel, "_method_params_by_mode", {})),
            "form": editor.capture_authored_state() if editor is not None else None,
            "draft": workspace.capture_draft_state(),
            "dirty": bool(getattr(self.panel, "_params_dirty", False)),
            "controls": self._capture_controls(),
        }
        self._ordinary_params_owner = getattr(self.panel, "_method_params_by_mode", None)
        self._identity = self._context_identity()
        self._project = self._project_identity()
        self._previous_scope = workspace.linear_editor.authoring_scope
        self.active = True
        self.binding = True
        self.generation += 1
        try:
            workspace.linear_editor.authoring_scope = self
            workspace.linear_editor._close_all_step_settings_windows()
            workspace.linear_editor._pipeline_authority_generation += 1
            workspace.graph_host._graph_authority_generation += 1
            # Undo in the borrowed graph stays within the trial draft.
            workspace.graph_host._history.reset(workspace.graph_host.get_graph_spec(),
                                                origin="frame_trial", operation="bind_trial")
            workspace.graph_host._update_history_buttons()
            adapter = getattr(workspace.graph_host, "_unified_history_adapter", None)
            if adapter is not None:
                adapter.notify_source_changed()
            self._set_scope_controls(True)
            timer = getattr(self.panel, "_auto_recalculate_result_timer", None)
            if timer is not None:
                timer.stop()
        finally:
            self.binding = False
        return self.ordinary

    def _capture_controls(self):
        values = {}
        for name in CONTROL_ATTRS + TOGGLE_ATTRS:
            control = getattr(self.panel, name, None)
            if control is not None:
                values[name] = control.isChecked() if name in TOGGLE_ATTRS else control.value()
        return values

    def capture_trial(self):
        editor = getattr(self.panel, "method_params_editor", None)
        return {"selection": snapshot_algo_mode_selection(self.panel),
                "method_params": deepcopy(self._method_params),
                "form": editor.capture_authored_state() if editor is not None else None,
                "draft": self.workspace.capture_draft_state(),
                "controls": self._capture_controls()}

    def restore_trial(self, state):
        if not self.active:
            raise RuntimeError("Trial draft restoration requires its active editor scope.")
        self.binding = True
        try:
            self._method_params = deepcopy(state["method_params"])
            self.workspace.restore_draft_state(state["draft"], mutation_origin="frame_trial_resume")
            self._restore_selection(state["selection"])
            for name, value in state["controls"].items():
                control = getattr(self.panel, name, None)
                if control is not None:
                    blocked = control.blockSignals(True)
                    try:
                        control.setChecked(value) if name in TOGGLE_ATTRS else control.setValue(value)
                    finally:
                        control.blockSignals(blocked)
            from ..panel.mode import update_visible_groups_for_mode
            update_visible_groups_for_mode(self.panel)
            editor = getattr(self.panel, "method_params_editor", None)
            if editor is not None and state["form"] is not None:
                editor.restore_authored_state(state["form"])
        finally:
            self.binding = False

    def load_method_params(self, key):
        if key not in self._method_params and ":custom-method:" in key:
            from ..programmable.library import ProgrammableOperationLibrary
            self._method_params[key] = ProgrammableOperationLibrary().load(key.split(":", 1)[1]).params
        return deepcopy(self._method_params.get(key, {}))

    def _restore_selection(self, selection):
        from ..panel.constants import MODE_KEY_ROLE
        restore_algo_mode_selection(self.panel, selection, emit_signal=False)
        combo = getattr(self.panel, "single_method_box", None)
        if combo is not None:
            index = combo.findData(selection["single_method"], MODE_KEY_ROLE)
            if index >= 0:
                blocked = combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(blocked)

    def save_method_params(self, key, params):
        if not self.binding:
            self._method_params[key] = deepcopy(dict(params or {}))

    def authored(self):
        if self.active and not self.binding:
            self.on_authored()

    def can_restore(self, *, allow_source_change=False):
        return (self.active and self.ordinary is not None
                and self._project_identity() == self._project
                and (allow_source_change or self._context_identity() == self._identity)
                and getattr(self.panel, "_method_params_by_mode", None) is self._ordinary_params_owner
                and getattr(self.panel, "_method_params_by_mode", {}) == self.ordinary["method_params"])

    def leave(self, *, restore=True, allow_source_change=False):
        if not self.active:
            return
        self.binding = True
        self.generation += 1
        try:
            if restore and self.can_restore(allow_source_change=allow_source_change):
                self.workspace.restore_draft_state(self.ordinary["draft"], mutation_origin="frame_trial_restore")
                self._restore_selection(self.ordinary["selection"])
                for name, value in self.ordinary["controls"].items():
                    control = getattr(self.panel, name, None)
                    if control is not None:
                        blocked = control.blockSignals(True)
                        try:
                            if name in TOGGLE_ATTRS:
                                control.setChecked(value)
                            else:
                                control.setValue(value)
                        finally:
                            control.blockSignals(blocked)
                from ..panel.mode import update_visible_groups_for_mode
                update_visible_groups_for_mode(self.panel)
                editor = getattr(self.panel, "method_params_editor", None)
                if editor is not None and self.ordinary["form"] is not None:
                    editor.restore_authored_state(self.ordinary["form"])
                self.panel._params_dirty = self.ordinary["dirty"]
        finally:
            self.workspace.linear_editor._pipeline_authority_generation += 1
            self.workspace.graph_host._graph_authority_generation += 1
            self.workspace.linear_editor.authoring_scope = self._previous_scope
            self.active = False
            self.binding = False
            self._set_scope_controls(False)
            self.ordinary = None
            self._method_params.clear()

    def apply_to_ordinary(self, *, allow_source_change=False):
        """Explicitly adopt the trial configuration, without executing it."""
        if not self.active or not self.can_restore(allow_source_change=allow_source_change):
            raise ValueError("The ordinary CV configuration changed before adopting the trial draft.")
        workspace, panel = self.workspace, self.panel
        draft = workspace.capture_draft_state()
        selection = snapshot_algo_mode_selection(panel)
        controls = self._capture_controls()
        method_params = deepcopy(self._method_params)
        editor = getattr(panel, "method_params_editor", None)
        form = editor.capture_authored_state() if editor is not None else None
        self.leave(allow_source_change=allow_source_change)
        previous_syncing = workspace._syncing_graph
        workspace._syncing_graph = True
        try:
            workspace.linear_editor.import_spec(draft["linear"], silent=True,
                mutation_origin="frame_trial", mutation_operation="adopt_trial_draft")
            workspace.graph_host.import_graph_spec(draft["graph"],
                mutation_origin="frame_trial", mutation_operation="adopt_trial_draft")
            workspace.graph_host.bind_pipeline_spec(workspace.linear_editor.get_spec())
            workspace._draft_relationship = deepcopy(draft["relationship"])
            workspace._graph_dirty = draft["graph_dirty"]
            workspace._runtime_mode_key = draft["runtime_mode"]
            self._restore_selection(selection)
            for name, value in controls.items():
                control = getattr(panel, name, None)
                if control is not None:
                    blocked = control.blockSignals(True)
                    try:
                        control.setChecked(value) if name in TOGGLE_ATTRS else control.setValue(value)
                    finally:
                        control.blockSignals(blocked)
            from ..panel.mode import update_visible_groups_for_mode, save_last_mode
            from ..panel.params import save_control_values
            from ..panel.settings_access import (save_cv_panel_method_params_for_panel,
                save_cv_panel_apply_to_full_image_for_panel)
            panel._method_params_by_mode.update(deepcopy(method_params))
            for key, params in method_params.items():
                save_cv_panel_method_params_for_panel(panel, key, params)
            # Updating presentation must not request an automatic ordinary run.
            previous_restoring = getattr(panel, "_restoring_selection_analysis_state", False)
            panel._restoring_selection_analysis_state = True
            try:
                update_visible_groups_for_mode(panel)
                if editor is not None and form is not None:
                    editor.restore_authored_state(form)
            finally:
                panel._restoring_selection_analysis_state = previous_restoring
            workspace._update_hint()
            workspace._update_runtime_labels()
            workspace.linear_editor._persist_pipeline_spec()
            workspace._persist_method_flow_state()
            save_last_mode(panel)
            save_control_values(panel)
            save_cv_panel_apply_to_full_image_for_panel(panel, panel.apply_to_full_image_chk.isChecked())
            panel._params_dirty = True
        finally:
            workspace._syncing_graph = previous_syncing
        return True

    def _set_scope_controls(self, active):
        if active:
            button = getattr(self.panel, "apply_btn", None)
            if button is not None:
                self._ordinary_apply_caption = (button.text(), button.toolTip(), button.accessibleName())
                caption = QCoreApplication.translate("TrialEditorScope", "Пересчитать проверку")
                button.setText(caption)
                button.setAccessibleName(caption)
                button.setToolTip(QCoreApplication.translate("TrialEditorScope", "Пересчитать пробный результат без изменения разметки и обычных результатов."))
            editor = getattr(self.panel, "method_params_editor", None)
            controls = [getattr(self.workspace.linear_editor, "pipeline_vlm_btn", None),
                        getattr(editor, "_auto_tune_controls", None)]
            self._controls = [(control, control.isEnabled()) for control in controls if control is not None]
            for control, _enabled in self._controls:
                control.setEnabled(False)
        else:
            button = getattr(self.panel, "apply_btn", None)
            caption = getattr(self, "_ordinary_apply_caption", None)
            if button is not None and caption is not None:
                button.setText(caption[0])
                button.setToolTip(caption[1])
                button.setAccessibleName(caption[2])
            for control, enabled in self._controls:
                control.setEnabled(enabled)
            self._controls.clear()
