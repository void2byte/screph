"""Displayed immutable publication DTOs; never load a manifest or a model."""

from weakref import ref

from PySide6.QtCore import QCoreApplication, QPersistentModelIndex, QRect

from feedback.artifact_policy import artifact_identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate
from .scope import bound_scope


class LearningArtifactProvider:
    def observation_actions(self, observation):
        from .actions import artifact_actions
        return artifact_actions(self, observation)

    def __init__(self, window):
        self._window = ref(window)
        self._focused_kind = None

    def _panel(self):
        workspace = getattr(self._window(), "learning_workspace", None)
        panel = getattr(workspace, "training_panel", None)
        return panel if alive(panel) else None

    def owns_widget(self, widget):
        panel = self._panel()
        return panel is not None and (widget is panel or panel.isAncestorOf(widget))

    def _kind(self, widget):
        panel = self._panel()
        if panel is None:
            return None
        for kind, owner in (("model", panel.promoted_combo), ("candidate", panel.candidate_label)):
            if widget is owner or owner.isAncestorOf(widget):
                return kind
        return None

    def remember_focus(self, widget):
        self._focused_kind = self._kind(widget)

    def _candidate(self, kind, surface_id, source, index=None):
        panel = self._panel()
        if panel is None:
            raise ValueError("The Learning publication surface is unavailable")
        persistent = QPersistentModelIndex(index) if index is not None else None
        initial = (panel.promoted_combo.itemData(persistent.row()) if persistent is not None
                   else panel.promoted_combo.currentData()) if kind == "model" else panel._candidate
        if initial is None:
            raise ValueError("No exact published Learning artifact is displayed")

        def read():
            if self._panel() is not panel:
                raise ValueError("The Learning publication owner has changed")
            project, scope_token = bound_scope(self._window(), panel)
            if kind == "model":
                combo = panel.promoted_combo
                if persistent is not None:
                    if not persistent.isValid() or persistent.model() is not combo.model():
                        raise ValueError("The model catalog row has changed")
                    current = combo.itemData(persistent.row())
                    view = combo.view()
                    global_rect(view)
                    local = view.visualRect(persistent).intersected(view.viewport().rect())
                    rect = QRect(view.viewport().mapToGlobal(local.topLeft()), local.size())
                else:
                    current = combo.currentData()
                    rect = global_rect(combo)
                data = {name: getattr(initial, name) for name in ("model_id", "manifest_digest", "checkpoint_digest")}
            else:
                current = panel._candidate
                rect = global_rect(panel.candidate_label)
                if kind == "training_result":
                    data = {name: getattr(initial, name) for name in (
                        "run_id", "candidate_manifest_digest", "dataset_version_digest", "checkpoint_digest",
                        "experiment_spec_digest", "metrics_digest")}
                else:
                    data = {"dataset_version_digest": initial.dataset_version_digest,
                            "provenance_run_id": initial.run_id}
            if current is not initial or rect.isEmpty():
                raise ValueError("The published Learning artifact has changed")
            properties = {"schema": "learning-artifact-feedback.v1", "source": source,
                          "entity_kind": kind, "data": data}
            key, revision = artifact_identity("learning", properties)
            target = TargetRef("domain", "learning", key, revision, project)
            labels = {"model": QCoreApplication.translate("LearningFeedback", "Выпущенная модель"),
                      "training_result": QCoreApplication.translate("LearningFeedback", "Результат обучения"),
                      "dataset_version": QCoreApplication.translate("LearningFeedback", "Версия датасета результата")}
            encoded = canonical_bytes(properties).decode("utf-8")
            return OwnerRead(target, labels[kind], encoded, rect,
                             (id(panel), id(initial), encoded, project, scope_token))

        return owner_candidate(surface_id, f"learning-artifact:{id(panel)}:{source}", read)

    def targets_at(self, point, surface_id, widget):
        kind = self._kind(widget)
        if kind == "model":
            combo = self._panel().promoted_combo
            view = combo.view()
            if widget is view or view.isAncestorOf(widget):
                index = view.indexAt(view.viewport().mapFromGlobal(point))
                return (self._candidate("model", surface_id, "model_catalog", index),) if index.isValid() else ()
            return (self._candidate("model", surface_id, "model_catalog"),)
        if kind == "candidate":
            return tuple(self._candidate(entity, surface_id, "candidate")
                         for entity in ("training_result", "dataset_version"))
        return ()

    def current_targets(self, surface_id):
        if self._focused_kind == "model":
            return (self._candidate("model", surface_id, "selection"),)
        if self._focused_kind == "candidate":
            return tuple(self._candidate(entity, surface_id, "selection")
                         for entity in ("training_result", "dataset_version"))
        raise ValueError("The focused Learning surface has no exact published artifact identity")
