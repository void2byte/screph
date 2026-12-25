from __future__ import annotations

from weakref import ref

from PySide6.QtCore import QCoreApplication, QPersistentModelIndex, QRect

from feedback.authoring_policy import authoring_identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import MAX_SELECTION, TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate
from .scope import bound_scope


class LearningContextProvider:
    def observation_actions(self, observation):
        from .actions import authoring_actions
        return authoring_actions(self, observation)

    def __init__(self, window):
        self._window = ref(window)
        self._focused = None
        self._sample_focus = False

    def _panels(self):
        workspace = getattr(self._window(), "learning_workspace", None)
        return tuple((task, panel) for task in ("classification", "detection", "segmentation")
                     if alive(panel := getattr(workspace, task + "_panel", None)))

    def _panel_for(self, widget):
        return next(((task, panel) for task, panel in self._panels()
                     if widget is panel or panel.isAncestorOf(widget)), None)

    def owns_widget(self, widget):
        return self._panel_for(widget) is not None

    def remember_focus(self, widget):
        found = self._panel_for(widget)
        if found is not None:
            _, panel = found
            self._focused = ref(panel)
            view = panel.sample_view
            self._sample_focus = widget is view or view.isAncestorOf(widget)

    def _candidate(self, task, panel, surface_id, sample_id="", index=None, source="selection"):
        persistent = QPersistentModelIndex(index) if index is not None else None
        initial_store = panel._store

        def read():
            window = self._window()
            if not alive(window) or not alive(panel) or panel._store is not initial_store or initial_store is None:
                raise ValueError("The Learning dataset is no longer available")
            project_id, scope_token = bound_scope(window, panel)
            store = panel._store
            displayed = getattr(panel, "_feedback_display_revision", None)
            if displayed is None or displayed[0] is not store:
                raise ValueError("The Learning displayed revision is unavailable")
            _, draft_id, revision = displayed
            sample = None
            rect = None if sample_id else global_rect(panel.dataset_combo)
            if sample_id:
                item = panel.model.sample_at(persistent) if persistent is not None else None
                if item is None or item.sample_id != sample_id:
                    raise ValueError("The Learning sample row has changed")
                sample = {"sample_id": item.sample_id, "width": item.width,
                          "height": item.height, "content_sha256": item.content_sha256}
                if persistent is not None:
                    current = panel.model.sample_at(persistent)
                    if current is None or current.sample_id != sample_id:
                        raise ValueError("The Learning sample row has changed")
                    local = panel.sample_view.visualRect(persistent).intersected(panel.sample_view.viewport().rect())
                    if local.isEmpty():
                        raise ValueError("The Learning sample row is no longer visible")
                    rect = QRect(panel.sample_view.viewport().mapToGlobal(local.topLeft()), local.size())
                else:
                    rect = global_rect(panel.sample_view)
            properties = {"schema": "learning-authoring-feedback.v1", "source": source,
                          "entity_kind": "sample" if sample else "draft", "draft_id": draft_id,
                          "draft_revision": revision, "revision_scope": "displayed", "task": task, "sample": sample}
            key, version = authoring_identity("learning", properties)
            target = TargetRef("domain", "learning", key, version, project_id)
            label = (QCoreApplication.translate("LearningFeedback", "Образец датасета") if sample
                     else QCoreApplication.translate("LearningFeedback", "Черновик датасета"))
            return OwnerRead(target, label, canonical_bytes(properties).decode("utf-8"), rect,
                             (id(store), revision, draft_id, project_id, scope_token,
                              sample["content_sha256"] if sample else ""))

        return owner_candidate(surface_id, f"learning:{id(panel)}:{source}", read)

    def targets_at(self, point, surface_id, widget):
        found = self._panel_for(widget)
        if found is None:
            return ()
        task, panel = found
        if panel._store is None:
            return ()
        view = panel.sample_view
        if widget is view or view.isAncestorOf(widget):
            index = view.indexAt(view.viewport().mapFromGlobal(point))
            item = panel.model.sample_at(index)
            return (() if item is None else (self._candidate(task, panel, surface_id,
                    item.sample_id, index, "sample"),))
        combo = panel.dataset_combo
        if widget is combo or combo.isAncestorOf(widget):
            return (self._candidate(task, panel, surface_id, source="draft"),)
        return ()

    def current_targets(self, surface_id):
        panel = self._focused() if self._focused else None
        found = next(((task, current) for task, current in self._panels() if current is panel), None)
        if found is None or panel._store is None:
            return ()
        task, panel = found
        if not self._sample_focus:
            return (self._candidate(task, panel, surface_id),)
        indexes = panel.sample_view.selectionModel().selectedIndexes()
        if len(indexes) > MAX_SELECTION:
            raise ValueError("Too many selected Learning samples")
        return tuple(self._candidate(task, panel, surface_id, item.sample_id, index)
                     for index in indexes if (item := panel.model.sample_at(index)) is not None)
