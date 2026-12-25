"""Bind the existing linear/graph authoring authorities to one variant case."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from PySide6.QtCore import QCoreApplication

from ..pipeline.method_graph_ui.relationship import serialize_draft_relationship_evidence
from .contracts import CVVariantCase


class VariantEditorScope:
    def __init__(self, workspace, lab):
        self.workspace = workspace
        self.lab = lab
        self.active = False
        self.binding = False
        self.generation = 0
        self.ordinary = None
        self._ordinary_relationship = None
        self._ordinary_graph_dirty = False
        self._ordinary_project = ""
        self._ordinary_ui_mode = ""
        self._undo_applied = None

    def capture(self, label: str, *, previous: CVVariantCase | None = None) -> CVVariantCase:
        workspace = self.workspace
        values = {}
        if previous is not None:
            values = {"case_id": previous.case_id, "revision": previous.revision,
                      "parent_case_id": previous.parent_case_id, "comment": previous.comment,
                      "change_json": previous.change_json}
        captured = CVVariantCase.capture(
            label, workspace.linear_editor.get_spec(), workspace.graph_host.get_graph_spec(),
            runtime_kind="graph" if workspace.is_advanced_runtime_selected() else "linear",
            relationship=serialize_draft_relationship_evidence(workspace.get_draft_relationship()), **values)
        if previous is not None and captured != previous:
            captured = replace(captured, revision=previous.revision + 1)
        return captured

    def enter(self) -> CVVariantCase:
        from ..pipeline.authoring_scope import active_authoring_scope
        if self.active or active_authoring_scope(self.workspace._panel) is not None:
            raise RuntimeError("The variant editor is already bound.")
        workspace = self.workspace
        workspace.linear_editor._flush_pending_pipeline_save()
        workspace._flush_pending_method_flow_save()
        self.ordinary = self.capture(QCoreApplication.translate("VariantLabWidget", "Исходный вариант"))
        self._ordinary_project = self.lab.project_id()
        from ..panel.constants import get_current_algo_ui_mode
        self._ordinary_ui_mode = get_current_algo_ui_mode(workspace._panel)
        self._ordinary_relationship = deepcopy(workspace.get_draft_relationship())
        self._ordinary_graph_dirty = workspace._graph_dirty
        self.active = True
        timer = getattr(workspace._panel, "_auto_recalculate_result_timer", None)
        if timer is not None:
            timer.stop()
        self._set_scope_controls(True)
        return self.ordinary.duplicate(QCoreApplication.translate("VariantLabWidget", "Вариант A"))

    def bind(self, case: CVVariantCase) -> None:
        if not self.active:
            raise RuntimeError("No active variant scope.")
        self._hydrate(case)

    def _hydrate(self, case: CVVariantCase) -> None:
        workspace = self.workspace
        self.binding = True
        self.generation += 1
        try:
            workspace._method_flow_save_timer.stop()
            workspace._method_flow_save_pending = False
            workspace.linear_editor._pipeline_save_timer.stop()
            workspace.linear_editor._pipeline_save_pending = False
            workspace._syncing_graph = True
            workspace.linear_editor.hydrate_spec(case.linear_spec(), silent=True,
                                                  mutation_origin="variant_scope")
            workspace.graph_host.hydrate_graph_spec(case.graph_spec(), mutation_origin="variant_scope")
            # Scope changes invalidate dialogs even if a case copy has the same spec.
            workspace.linear_editor._pipeline_authority_generation += 1
            workspace.graph_host._graph_authority_generation += 1
            from ..panel.constants import UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
            workspace._runtime_mode_key = UI_MODE_PIPELINE_GRAPH if case.runtime_kind == "graph" else UI_MODE_PIPELINE_LINEAR
            from ..pipeline.method_graph_ui.relationship import deserialize_draft_relationship_evidence
            import json
            evidence = json.loads(case.relationship_json)
            workspace._draft_relationship = deserialize_draft_relationship_evidence(evidence) if evidence else self._ordinary_relationship
            workspace._graph_dirty = bool(workspace._draft_relationship.has_graph_local_edits)
            workspace._refresh_draft_relationship(reason_code="variant_scope_bound")
            workspace._update_hint()
            workspace._update_runtime_labels()
            self._sync_mode_widgets(workspace._runtime_mode_key)
        finally:
            workspace._syncing_graph = False
            self.binding = False

    def authored(self) -> None:
        if self.active and not self.binding:
            self.lab.capture_selected_case()

    def leave(self, *, restore: bool = True) -> None:
        if not self.active:
            return
        self.lab.cancel()
        if restore and self.ordinary is not None and self.lab.project_id() == self._ordinary_project:
            self.lab.restore_canvas()
            self._hydrate(self.ordinary)
            self.workspace._draft_relationship = self._ordinary_relationship
            self.workspace._graph_dirty = self._ordinary_graph_dirty
            self._sync_mode_widgets(self._ordinary_ui_mode)
        self.active = False
        self.generation += 1
        self._set_scope_controls(False)
        self.workspace.linear_editor.refresh_step_previews()
        self.workspace.graph_host._schedule_runtime_ui_refresh(immediate=True)

    def apply_to_ordinary(self, case: CVVariantCase) -> None:
        if self.lab.project_id() != self._ordinary_project:
            raise RuntimeError("The project changed before applying the variant.")
        ordinary = self.ordinary
        self.leave()
        workspace = self.workspace
        self._undo_applied = ordinary
        if case.runtime_kind == "linear":
            from ..pipeline.models import pipeline_spec_semantic_digest
            current = workspace.get_spec()
            workspace.apply_spec_transition(case.linear_spec(), expected_spec_id=current.spec_id,
                                             expected_revision=current.revision,
                                             expected_semantic_digest=pipeline_spec_semantic_digest(current),
                                             expected_authority_generation=workspace.get_pipeline_authority_generation(),
                                             mutation_origin="variant_lab", mutation_operation="apply_variant")
        else:
            workspace.graph_host.import_graph_spec(case.graph_spec(), mutation_origin="variant_lab",
                                                    mutation_operation="apply_variant")
            workspace._on_graph_changed()
        from ..panel.constants import UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
        workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH if case.runtime_kind == "graph" else UI_MODE_PIPELINE_LINEAR)
        self._sync_mode_widgets(workspace.get_runtime_mode_key())
        workspace.linear_editor._persist_pipeline_spec()
        workspace._persist_method_flow_state()
        self._applied_generation = (workspace.get_pipeline_authority_generation(), workspace.get_graph_authority_generation())

    def undo_apply(self) -> None:
        if self._undo_applied is None:
            raise ValueError("There is no applied variant to undo.")
        current = (self.workspace.get_pipeline_authority_generation(), self.workspace.get_graph_authority_generation())
        if current != self._applied_generation or self.lab.project_id() != self._ordinary_project:
            raise ValueError("The ordinary draft changed; undo would overwrite newer edits.")
        self._hydrate(self._undo_applied)
        self._sync_mode_widgets(self._ordinary_ui_mode)
        self.workspace.linear_editor._persist_pipeline_spec()
        self.workspace._persist_method_flow_state()
        self._undo_applied = None

    def _sync_mode_widgets(self, mode_key):
        from ..panel.constants import set_current_algo_ui_mode, get_algo_visible_groups, UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH
        panel = self.workspace._panel
        if getattr(panel, "mode_box", None) is not None:
            set_current_algo_ui_mode(panel, mode_key, emit_signal=False)
        visible = set(get_algo_visible_groups(mode_key))
        for key in ("single_method_row", "method_params_group", "pipeline_linear_group", "pipeline_graph_group"):
            group = getattr(panel, key, None)
            if group is not None:
                group.setVisible(key in visible)
        self.workspace.linear_group.setVisible(mode_key == UI_MODE_PIPELINE_LINEAR)
        self.workspace.graph_group.setVisible(mode_key == UI_MODE_PIPELINE_GRAPH)

    def _set_scope_controls(self, active: bool) -> None:
        # These commands still consume the main ROI; a scoped manual editor must
        # not feed them another image or quietly tune a different source.
        editor = self.workspace.linear_editor
        editor.pipeline_vlm_btn.setEnabled(not active)
        editor.pipeline_vlm_btn.setToolTip(QCoreApplication.translate("VariantLabWidget", "В вариантах параметры меняются вручную на выбранном контрольном входе.") if active
                                            else QCoreApplication.translate("VariantLabWidget", "Собрать черновик при помощи VLM"))


def active_scope(panel):
    workspace = getattr(panel, "pipeline_editor", None)
    scope = getattr(workspace, "variant_scope", None)
    return scope if scope is not None and scope.active else None


def selected_runtime(panel):
    scope = active_scope(panel)
    if scope is not None:
        return scope.lab.selected_run()
    return None


def dispatch_scoped_apply(panel, *, automatic=False) -> bool:
    scope = active_scope(panel)
    if scope is None:
        return False
    if automatic:
        scope.lab.status.setText(QCoreApplication.translate("VariantLabWidget", "В вариантах расчёт запускается кнопкой «Просмотр» на выбранном контрольном входе."))
    else:
        scope.lab._action(scope.lab.run_preview)
    return True
