"""Exact Variant Lab history rows, without substituting the latest matching run."""

from weakref import ref
import json

from PySide6.QtCore import QCoreApplication, QModelIndex, QPersistentModelIndex, QRect, Qt, QSignalBlocker

from feedback.artifact_policy import artifact_identity
from feedback.authoring_policy import identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import MAX_SELECTION, TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate


class CVRunProvider:
    def __init__(self, window):
        self._window = ref(window)
        self._table_focus = False

    def _lab(self):
        panel = getattr(self._window(), "cv_panel_widget", None)
        workspace = getattr(panel, "pipeline_editor", None)
        lab = getattr(workspace, "variant_lab", None)
        return lab if alive(lab) else None

    def owns_widget(self, widget):
        lab = self._lab()
        return lab is not None and (widget is lab or lab.isAncestorOf(widget))

    def remember_focus(self, widget):
        lab = self._lab()
        table = getattr(lab, "table", None)
        self._table_focus = alive(table) and (widget is table or table.isAncestorOf(widget))

    def _candidate(self, index, surface_id, source):
        lab = self._lab()
        if lab is None or not index.isValid():
            raise ValueError("The CV run row is unavailable")
        persistent = QPersistentModelIndex(QModelIndex(index).siblingAtColumn(0))
        initial = persistent.data(Qt.ItemDataRole.UserRole)
        if initial is None:
            raise ValueError("The CV run row has no owner identity")

        def read():
            if self._lab() is not lab or not persistent.isValid() or persistent.model() is not lab.table.model():
                raise ValueError("The CV run table has changed")
            study = lab.study
            if study is None or len(lab.runs) > 256:
                raise ValueError("The CV run study is unavailable or exceeds the bound")
            study_id = identity(study.study_id)
            current = persistent.data(Qt.ItemDataRole.UserRole)
            if current is not initial or not any(run is initial for run in lab.runs):
                raise ValueError("The CV run row has changed")
            properties = {"schema": "cv-run-feedback.v1", "source": source, "revision_status": "unknown"}
            properties.update({name: getattr(initial, name) for name in (
                "run_id", "case_id", "input_id", "case_digest", "input_digest", "compiled_digest", "state")})
            if properties["compiled_digest"] == "" and properties["state"] in {"failed", "cancelled"}:
                properties["compiled_digest"] = None
            key, revision = artifact_identity("cv", properties)
            project = identity(self._window().canvas_controller.data_manager.current_project_id)
            if study.project_id != project:
                raise ValueError("The CV run belongs to another project")
            target = TargetRef("domain", "cv", key, revision, project)
            viewport = lab.table.viewport()
            global_rect(viewport)
            local = lab.table.visualRect(persistent).intersected(viewport.rect())
            if local.isEmpty():
                raise ValueError("The CV run row is no longer visible")
            rect = QRect(viewport.mapToGlobal(local.topLeft()), local.size())
            encoded = canonical_bytes(properties).decode("utf-8")
            return OwnerRead(target, QCoreApplication.translate("CVFeedback", "Запуск варианта обработки"),
                             encoded, rect, (id(lab), id(initial), study_id, encoded, project))

        return owner_candidate(surface_id, f"cv-run:{id(lab)}:{source}", read)

    def targets_at(self, point, surface_id, widget):
        lab = self._lab()
        table = getattr(lab, "table", None)
        if not alive(table) or not (widget is table or table.isAncestorOf(widget)):
            return ()
        index = table.indexAt(table.viewport().mapFromGlobal(point))
        return (self._candidate(index, surface_id, "variant_run"),) if index.isValid() else ()

    def current_targets(self, surface_id):
        lab = self._lab()
        if lab is None or not self._table_focus:
            return ()
        indexes = lab.table.selectionModel().selectedIndexes()
        by_row = {index.row(): index for index in indexes}
        if len(by_row) > MAX_SELECTION:
            raise ValueError("Too many selected CV runs")
        return tuple(self._candidate(index, surface_id, "selection") for index in by_row.values())

    def observation_actions(self, observation):
        from ui_common.context_picker.actions import ObservationActions
        from screen_selector.cv.pipeline.result_identity import project_binding

        properties = json.loads(observation.properties_json)
        if properties.get("schema") != "cv-run-feedback.v1" or observation.target.owner != "cv":
            return None
        lab = self._lab()
        if lab is None or lab.table.rowCount() > 256:
            return None
        matches = [lab.table.model().index(row, 0) for row in range(lab.table.rowCount())
                   if lab.table.item(row, 0) is not None
                   and getattr(lab.table.item(row, 0).data(Qt.ItemDataRole.UserRole), "run_id", None) == properties["run_id"]]
        if len(matches) != 1:
            return None
        persistent = QPersistentModelIndex(matches[0])
        weak_original = ref(persistent.data(Qt.ItemDataRole.UserRole))
        weak_lab = ref(lab)
        binding = project_binding(self._window())
        study_id = lab.study.study_id

        def resolve():
            current = weak_lab()
            original = weak_original()
            if (not alive(current) or self._lab() is not current or not persistent.isValid()
                    or original is None
                    or project_binding(self._window()) != binding or current.study is None
                    or current.study.study_id != study_id or current.study.project_id != observation.target.project_id
                    or persistent.data(Qt.ItemDataRole.UserRole) is not original
                    or not any(run is original for run in current.runs)):
                raise ValueError("The original CV history row is no longer available")
            return current

        def reveal():
            current = resolve()
            current.table.scrollTo(persistent)
            with QSignalBlocker(current.table):
                current.table.setCurrentIndex(persistent)
            current.table.setFocus(Qt.FocusReason.OtherFocusReason)

        def refresh():
            resolve()
            return self._candidate(persistent, observation.surface_id, properties["source"]).snapshot()

        return ObservationActions(reveal=reveal, refresh=refresh)
