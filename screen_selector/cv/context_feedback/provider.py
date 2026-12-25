from __future__ import annotations

from weakref import ref
import json

from PySide6.QtCore import QCoreApplication, QPersistentModelIndex, QRect, Qt

from feedback.authoring_policy import authoring_identity, identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import MAX_SELECTION, TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate

from .objects import run_target


class CVAuthoringContextProvider:
    def __init__(self, window):
        self._window = ref(window)
        self._focused = None

    def _editors(self):
        panel = getattr(self._window(), "cv_panel_widget", None)
        workspace = getattr(panel, "pipeline_editor", None)
        return tuple((kind, editor) for kind, name in (("chain", "linear_editor"), ("graph", "graph_host"))
                     if alive(editor := getattr(workspace, name, None)))

    def _editor_for(self, widget):
        return next(((kind, editor) for kind, editor in self._editors()
                     if widget is editor or editor.isAncestorOf(widget)), None)

    def owns_widget(self, widget):
        return self._editor_for(widget) is not None

    def _scope_token(self):
        panel = getattr(self._window(), "cv_panel_widget", None)
        workspace = getattr(panel, "pipeline_editor", None)
        scope = getattr(workspace, "variant_scope", None)
        return (id(scope), scope.active, scope.generation) if scope is not None else None

    def remember_focus(self, widget):
        found = self._editor_for(widget)
        if found:
            self._focused = (found[0], ref(found[1]), ref(widget))

    @staticmethod
    def _unsupported_result(editor, mode, widget):
        preview = getattr(editor, "step_previews" if mode == "chain" else "result_previews", None)
        return alive(preview) and (widget is preview or preview.isAncestorOf(widget))

    def _candidate(self, mode, editor, subject, surface_id, source, index=None):
        kind, identifier, direction, port_key = subject
        persistent = QPersistentModelIndex(index) if index is not None else None

        def read():
            window = self._window()
            if not alive(window) or not alive(editor) or (mode, editor) not in self._editors():
                raise ValueError("The CV authoring surface is no longer available")
            generation = (editor.get_graph_authority_generation() if mode == "graph"
                          else editor.get_pipeline_authority_generation())
            properties = editor.feedback_authoring_metadata(kind, identifier, direction, port_key, source)
            key, revision = authoring_identity("cv", properties)
            project = identity(window.canvas_controller.data_manager.current_project_id)
            target = TargetRef("domain", "cv", key, revision, project)
            if mode == "graph":
                graph = editor.graph_view
                rect = graph.subject_view_rect(kind, identifier, direction, port_key)
                viewport = graph.view.viewport()
            else:
                rows = editor.steps_list
                current = persistent
                if current is None:
                    current = next((rows.model().index(row, 0) for row in range(rows.count())
                                    if rows.item(row).data(Qt.ItemDataRole.UserRole) == identifier), None)
                if current is None or not current.isValid() or current.data(Qt.ItemDataRole.UserRole) != identifier:
                    raise ValueError("The CV step row has changed")
                rect = rows.visualRect(current).intersected(rows.viewport().rect())
                viewport = rows.viewport()
            global_rect(viewport)
            if rect.isEmpty() and source == "selection":
                rect = viewport.rect()  # the rest of a selection may be scrolled away
            if rect.isEmpty():
                raise ValueError("The selected CV authoring entity is no longer visible")
            rect = QRect(viewport.mapToGlobal(rect.topLeft()), rect.size())
            labels = {"step": QCoreApplication.translate("CVFeedback", "Шаг обработки"),
                      "edge": QCoreApplication.translate("CVFeedback", "Связь схемы"),
                      "port": QCoreApplication.translate("CVFeedback", "Порт шага")}
            encoded = canonical_bytes(properties).decode("utf-8")
            return OwnerRead(target, labels[kind], encoded, rect, (id(editor), generation, project, encoded))

        return owner_candidate(surface_id, f"cv:{id(editor)}:{source}", read)

    def targets_at(self, point, surface_id, widget):
        found = self._editor_for(widget)
        if found is None:
            return ()
        mode, editor = found
        if self._unsupported_result(editor, mode, widget):
            raise ValueError("CV result context is unavailable without an exact run identity")
        if mode == "graph":
            view = editor.graph_view.view
            if widget is not view and not view.isAncestorOf(widget):
                return ()
            subject = editor.graph_view.subject_at_position(view.viewport().mapFromGlobal(point))
            return () if subject is None else (self._candidate(mode, editor, subject, surface_id, "graph"),)
        rows = editor.steps_list
        if widget is not rows and not rows.isAncestorOf(widget):
            return ()
        index = rows.indexAt(rows.viewport().mapFromGlobal(point))
        identifier = index.data(Qt.ItemDataRole.UserRole)
        if not index.isValid() or type(identifier) is not str or not identifier:
            return ()
        return (self._candidate(mode, editor, ("step", identifier, "", ""), surface_id, "chain", index),)

    def current_targets(self, surface_id):
        if self._focused is None:
            return ()
        mode, weak_editor, weak_widget = self._focused
        editor, widget = weak_editor(), weak_widget()
        if not alive(editor) or not alive(widget):
            return ()
        if self._unsupported_result(editor, mode, widget):
            raise ValueError("CV result context is unavailable without an exact run identity")
        if mode == "graph":
            graph = editor.graph_view
            subjects = [("step", key, "", "") for key in graph.get_selected_node_ids()]
            subjects += [("edge", key, "", "") for key in graph.get_selected_edge_ids()]
        else:
            subjects = [("step", index.data(Qt.ItemDataRole.UserRole), "", "")
                        for index in editor.steps_list.selectionModel().selectedIndexes()]
        if len(subjects) > MAX_SELECTION:
            raise ValueError("Too many selected CV authoring entities")
        return tuple(self._candidate(mode, editor, subject, surface_id, "selection") for subject in subjects)

    def named_target(self, reference, surface_id):
        if "run_id" in reference:
            return self._run_candidate(reference["run_id"], surface_id)
        for name, mode in (("step_id", "chain"), ("node_id", "graph")):
            if name in reference:
                editor = dict(self._editors()).get(mode)
                return self._candidate(mode, editor, ("step", reference[name], "", ""), surface_id, "selection")
        return None

    def _run_candidate(self, run_id, surface_id):
        def read():
            window = self._window()
            run = window.cv_panel_widget.context_ports.jobs.runs.read(window, run_id)
            if run is None:
                raise ValueError("The journal of CV runs no longer has this run")
            step, error = run["problem_step"] or {}, run["error"] or {}
            # No schema: only agents know this kind of object.
            properties = {"source": "selection", "object_kind": "run", "run_id": run_id, "outcome": run["outcome"],
                          "error_kind": error.get("kind", ""), "problem_step_id": step.get("id", "")}
            encoded = canonical_bytes(properties).decode("utf-8")
            project = identity(window.canvas_controller.data_manager.current_project_id)
            return OwnerRead(run_target(run_id, project), QCoreApplication.translate("CVFeedback", "Запуск обработки"),
                             encoded, global_rect(window), encoded)

        return owner_candidate(surface_id, "cv-run", read)

    def observation_actions(self, observation):
        from ui_common.context_picker.actions import ObservationActions
        from screen_selector.cv.pipeline.result_identity import project_binding

        properties = json.loads(observation.properties_json)
        if properties.get("schema") != "cv-authoring-feedback.v1" or observation.target.owner != "cv":
            return None
        mode = "graph" if properties["spec_kind"] == "method_graph" else "chain"
        editor = next((editor for kind, editor in self._editors() if kind == mode), None)
        if editor is None:
            return None
        port = properties["port"] or {}
        subject = (properties["entity_kind"], properties["entity_id"], port.get("direction", ""), port.get("key", ""))
        weak_editor = ref(editor)
        binding = project_binding(self._window())
        scope_token = self._scope_token()

        def resolve():
            current = weak_editor()
            if (not alive(current) or (mode, current) not in self._editors()
                    or project_binding(self._window()) != binding or self._scope_token() != scope_token):
                raise ValueError("The original CV editor is no longer available")
            value = current.feedback_authoring_metadata(*subject, properties["source"])
            key, _ = authoring_identity("cv", value)
            if key != observation.target.key:
                raise ValueError("The original CV entity was replaced")
            return current

        def reveal():
            current = resolve()
            if mode == "graph":
                graph = current.graph_view
                if subject[0] == "edge":
                    graph.select_edge(subject[1])
                else:
                    graph.select_node(subject[1])
                graph.view.setFocus(Qt.FocusReason.OtherFocusReason)
            else:
                current._select_step_id(subject[1])
                item = current.steps_list.currentItem()
                if item is not None:
                    current.steps_list.scrollToItem(item)
                current.steps_list.setFocus(Qt.FocusReason.OtherFocusReason)

        def refresh():
            return self._candidate(mode, resolve(), subject, observation.surface_id, properties["source"]).snapshot()

        return ObservationActions(reveal=reveal, refresh=refresh)
