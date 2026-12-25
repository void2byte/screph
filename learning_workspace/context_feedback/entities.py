"""Learning entity selection from displayed owner caches; no store/file access."""

import json
from weakref import ref

from PySide6.QtCore import QCoreApplication, QRect, Qt

from feedback.learning_entity_policy import SCHEMA, learning_entity_identity
from ui_common.context_picker.actions import ObservationActions
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate
from .cache import run_data
from .scope import bound_scope


class LearningEntityProvider:
    def __init__(self, window):
        self._window = ref(window)
        self._focused = None

    def _surfaces(self):
        workspace = getattr(self._window(), "learning_workspace", None)
        for task in ("classification", "detection", "segmentation"):
            panel = getattr(workspace, task + "_panel", None)
            if alive(panel):
                view = getattr(panel, {"classification": "sample_view", "detection": "object_list", "segmentation": "instance_list"}[task], None)
                if alive(view):
                    yield panel, "labels" if task == "classification" else "annotations", view
        panel = getattr(workspace, "training_panel", None)
        if alive(panel):
            for mode, name in (("versions", "dataset_version_combo"), ("runs", "run_history_table"), ("current", "run_status_widget")):
                view = getattr(panel, name, None)
                if alive(view):
                    yield panel, mode, view

    def _surface(self, widget):
        for panel, mode, view in self._surfaces():
            if widget is view or view.isAncestorOf(widget):
                return panel, mode, view
            if mode == "versions" and (widget is view.view() or view.view().isAncestorOf(widget)):
                return panel, mode, view
        return None

    def owns_widget(self, widget):
        return self._surface(widget) is not None

    def remember_focus(self, widget):
        found = self._surface(widget)
        if found is not None:
            self._focused = ref(found[0]), found[1]

    @staticmethod
    def _label_at(panel, row):
        sample = panel.model.sample_at(panel.model.index(row, 0))
        return None if sample is None else panel.model._feedback_labels.get(sample.sample_id)

    def _entries(self, panel, mode, view):
        if mode == "annotations":
            for row in range(view.count()):
                native = view.item(row).data(Qt.ItemDataRole.UserRole)
                data = getattr(panel, "_feedback_annotation_rows", {}).get(native)
                if data is not None:
                    yield row, data
        elif mode == "versions":
            for row in range(view.count()):
                item = view.itemData(row)
                if item is not None:
                    yield row, item.metadata()
        elif mode == "runs":
            for row, summary in enumerate(panel._run_history):
                if summary.run_revision is not None and summary.attempt_revision is not None:
                    yield row, run_data(summary)
        elif mode == "current" and panel._feedback_current_run is not None:
            yield 0, dict(panel._feedback_current_run)

    @staticmethod
    def _properties(mode, data, source):
        return {"schema": SCHEMA, "source": source,
                "entity_kind": "annotation" if mode in ("labels", "annotations") else "dataset_version" if mode == "versions" else "training_run",
                "data": data}

    def _find(self, panel, mode, key):
        view = next((v for p, m, v in self._surfaces() if p is panel and m == mode), None)
        if view is None:
            raise ValueError("The Learning entity surface is unavailable")
        if mode == "labels":
            identity = json.loads(key)
            if type(identity) is list and len(identity) == 5 and identity[0] == "annotation":
                index = panel.model.index_for_sample(identity[3])
                data = self._label_at(panel, index.row()) if index.isValid() else None
                if data is not None and learning_entity_identity(self._properties(mode, data, "selection"))[0] == key:
                    return view, index.row(), data
            raise ValueError("The displayed Learning annotation has disappeared")
        for row, data in self._entries(panel, mode, view):
            properties = self._properties(mode, data, "selection")
            if learning_entity_identity(properties)[0] == key:
                return view, row, data
        raise ValueError("The displayed Learning entity has disappeared")

    @staticmethod
    def _rect(view, mode, row):
        if mode == "versions" and view.view().isVisible():
            popup = view.view()
            local = popup.visualRect(popup.model().index(row, 0)).intersected(popup.viewport().rect())
            if local.isEmpty():
                raise ValueError("The dataset version row is not visible")
            return QRect(popup.viewport().mapToGlobal(local.topLeft()), local.size())
        if mode in ("versions", "current"):
            return global_rect(view)
        global_rect(view)
        index = view.model().index(row, 0)
        local = view.visualRect(index).intersected(view.viewport().rect())
        if local.isEmpty():
            raise ValueError("The Learning entity row is not visible")
        return QRect(view.viewport().mapToGlobal(local.topLeft()), local.size())

    def _candidate(self, panel, mode, key, surface_id, source="selection"):
        panel_ref = ref(panel)

        def read():
            current, window = panel_ref(), self._window()
            if not alive(current) or not alive(window):
                raise ValueError("The Learning entity owner is unavailable")
            project, scope = bound_scope(window, current)
            view, row, data = self._find(current, mode, key)
            properties = self._properties(mode, data, source)
            native, revision = learning_entity_identity(properties)
            labels = {"annotation": QCoreApplication.translate("LearningFeedback", "Аннотация"),
                "dataset_version": QCoreApplication.translate("LearningFeedback", "Опубликованная версия датасета"),
                "training_run": QCoreApplication.translate("LearningFeedback", "Запуск обучения")}
            encoded = canonical_bytes(properties).decode()
            presentation = view.currentIndex() if mode == "versions" else None
            return OwnerRead(TargetRef("domain", "learning", native, revision, project),
                labels[properties["entity_kind"]], encoded, self._rect(view, mode, row), (scope, encoded, presentation))

        return owner_candidate(surface_id, f"learning-entity:{mode}", read)

    def targets_at(self, point, surface_id, widget):
        found = self._surface(widget)
        if found is None:
            return ()
        panel, mode, view = found
        if mode == "versions":
            row = view.currentIndex()
            popup = view.view()
            if widget is popup or popup.isAncestorOf(widget):
                row = popup.indexAt(popup.viewport().mapFromGlobal(point)).row()
        elif mode == "current":
            row = 0
        else:
            row = view.indexAt(view.viewport().mapFromGlobal(point)).row()
        data = (self._label_at(panel, row) if mode == "labels" else
                next((data for candidate_row, data in self._entries(panel, mode, view) if candidate_row == row), None))
        if data is None:
            return ()
        key, _ = learning_entity_identity(self._properties(mode, data, "selection"))
        source = {"labels": "sample", "annotations": "annotation_list", "versions": "version_catalog", "runs": "run_history", "current": "current_run"}[mode]
        return (self._candidate(panel, mode, key, surface_id, source),)

    def current_targets(self, surface_id):
        if self._focused is None:
            return ()
        panel_ref, mode = self._focused
        panel = panel_ref()
        view = next((v for p, m, v in self._surfaces() if p is panel and m == mode), None)
        if view is None:
            return ()
        rows = ({view.currentIndex()} if mode == "versions" else {0} if mode == "current"
                else {index.row() for index in view.selectionModel().selectedIndexes()})
        if len(rows) > 16:
            raise ValueError("Too many selected Learning annotations")
        entries = ((row, self._label_at(panel, row)) for row in sorted(rows)) if mode == "labels" else self._entries(panel, mode, view)
        return tuple(self._candidate(panel, mode, learning_entity_identity(self._properties(mode, data, "selection"))[0], surface_id)
                     for row, data in entries if row in rows and data is not None)

    def observation_actions(self, observation):
        properties = json.loads(observation.properties_json)
        if observation.target.owner != "learning" or properties.get("schema") != SCHEMA:
            return None
        key = observation.target.key
        for panel, mode, _view in self._surfaces():
            try:
                view, row, data = self._find(panel, mode, key)
                current_properties = self._properties(mode, data, properties["source"])
                current_rect = self._rect(view, mode, row)
                if (canonical_bytes(current_properties).decode() != observation.properties_json
                        or (current_rect.x(), current_rect.y(), current_rect.width(), current_rect.height())
                        != (observation.rect.x, observation.rect.y, observation.rect.width, observation.rect.height)):
                    continue
                project, scope = bound_scope(self._window(), panel)
            except ValueError:
                continue
            if project != observation.target.project_id:
                continue
            panel_ref = ref(panel)

            def resolve(panel_ref=panel_ref, mode=mode, scope=scope, project=project):
                current, window = panel_ref(), self._window()
                if not alive(current) or not alive(window) or bound_scope(window, current) != (project, scope):
                    raise ValueError("The original Learning project binding has changed")
                return current, self._find(current, mode, key)

            def reveal(mode=mode):
                current, (view, row, _data) = resolve()
                if mode in ("runs", "versions") and hasattr(current, "workspace_tabs"):
                    current.workspace_tabs.setCurrentWidget(current.results_scroll)
                global_rect(view)
                if mode == "versions":
                    view.setCurrentIndex(row)
                elif mode != "current":
                    index = view.model().index(row, 0)
                    view.setCurrentIndex(index)
                    view.scrollTo(index)
                view.setFocus()

            def refresh(mode=mode):
                current, _ = resolve()
                return self._candidate(current, mode, key, observation.surface_id).snapshot()

            return ObservationActions(reveal=reveal, refresh=refresh)
        return None
