"""What an agent learns of the steps and runs of a processing scheme which a person shows to it.

Ports, connections and results have no reader: a message keeps what their provider said of them.
"""

from __future__ import annotations

from copy import deepcopy
import json
import weakref

from PySide6.QtCore import QCoreApplication, Qt

from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.pipeline.result_identity import ResultPublication, project_binding
from screen_selector.cv.pipeline.stage_gallery import result_preview
from ui_common.application_surfaces import bring_forward, live_window
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.objects import UNAVAILABLE, ObjectFacts, ObjectPicture, fingerprint


def run_target(run_id, project_id):
    return TargetRef("domain", "cv", canonical_bytes(["cv_run", run_id]).decode("utf-8"), project_id=project_id)


class CVObjects:
    """Steps of the chain and of the graph open in one window, and its recent runs.

    GUI thread only; the window keeps it alive.
    """

    def __init__(self, window):
        self._window = weakref.ref(window)

    def project_id(self):
        window = live_window(self._window())
        return str(window.canvas_controller.data_manager.current_project_id or "") if window is not None else ""

    def find(self, reference):
        if "run_id" in reference:
            target = run_target(str(reference["run_id"]), self.project_id())
            return target if self._found([target]) != [UNAVAILABLE] else None
        named = {"chain": reference.get("step_id"), "graph": reference.get("node_id")}
        for mode, _editor, spec, steps in self._schemes():
            if named[mode] in steps:
                key = canonical_bytes([spec.spec_id, "step", named[mode], "", ""]).decode("utf-8")
                return TargetRef("domain", "cv", key, project_id=self.project_id())
        return None

    def read(self, targets):
        described = {tuple: lambda found: _step(*found), dict: _run}
        return [described.get(type(found), lambda state: state)(found) for found in self._found(targets)]

    def pictures(self, targets):
        return [self._picture(*found) if isinstance(found, tuple) else None for found in self._found(targets)]

    def reveal(self, target):
        window = self._window()
        (found,) = self._found([target])
        if isinstance(found, dict):  # a run is seen on the step in which it has failed
            name = "node_id" if "nodes" in (found["recipe"] or {}) else "step_id"
            step = found["problem_step"]
            if step is None or (target := self.find({name: step["id"]})) is None:
                raise ValueError("No step of an open scheme tells of the run")
            (found,) = self._found([target])
        mode, editor, _spec, step = found
        # The page of the panel is the way the scheme runs, saved with it: showing a step must not switch it.
        if not editor.isVisibleTo(window.cv_panel_scroll):
            raise ValueError("The scheme of the step is not the one shown in the panel")
        window.capture_dock.show()
        window.capture_tabs.setCurrentWidget(window.cv_panel_scroll)
        bring_forward(window)
        window.capture_dock.raise_()
        if mode == "graph":
            editor.graph_view.select_node(step.id)
            shown = editor.graph_view
        else:
            shown = editor.steps_list
            row = next(row for row in range(shown.count())
                       if shown.item(row).data(Qt.ItemDataRole.UserRole) == step.id)
            shown.setCurrentRow(row)
            shown.scrollToItem(shown.item(row))
        window.cv_panel_scroll.ensureWidgetVisible(shown, 0, 0)

    def _schemes(self):
        """``(mode, editor, scheme, its steps by ID)`` of the chain and of the graph."""
        workspace = self._window().cv_panel_widget.pipeline_editor
        for mode, editor in (("chain", workspace.linear_editor), ("graph", workspace.graph_host)):
            spec = editor.committed_spec
            yield mode, editor, spec, {step.id: step for step in (spec.steps if mode == "chain" else spec.nodes)}

    def _found(self, targets):
        """Where the step of each target is, the record of a run, or the answer when there is none."""
        schemes = {spec.spec_id: (mode, editor, spec, steps) for mode, editor, spec, steps in self._schemes()}
        result = []
        for target in targets:
            match json.loads(target.key):
                case [str(spec_id), "step", str(identity), "", ""] if spec_id in schemes:
                    mode, editor, spec, steps = schemes[spec_id]
                    step = steps.get(identity)
                    result.append((mode, editor, spec, step) if step is not None else None)
                case ["cv_run", str(run_id)]:
                    window = self._window()
                    run = window.cv_panel_widget.context_ports.jobs.runs.read(window, run_id)
                    result.append(UNAVAILABLE if run is None else run)  # the journal is short; the run has been
                case _:
                    result.append(UNAVAILABLE)  # its scheme is not open now, or it has no reader
        return result

    def _picture(self, mode, editor, _spec, step):
        previews = editor.step_previews if mode == "chain" else editor.result_previews
        run = getattr(previews, "result_publication", None)
        if (previews._stale or not isinstance(run, ResultPublication)
                or project_binding(self._window()) != (run.project_id, run.project_generation)):
            return None  # the scheme or the project has changed since that run
        image = next((image for stage in previews.stages if stage.stage_id == step.id
                      and (image := result_preview(stage)) is not None), None)
        return None if image is None else ObjectPicture(image, None, {"run_id": run.run_id, "step_id": step.id})


def _run(run):
    facts = {name: run[name] for name in ("run_id", "kind", "mode", "outcome", "reason", "error", "problem_step",
                                          "started_at", "duration_ms")}
    facts["source"] = {name: run["source"].get(name) for name in ("element_id", "scope", "timeline_frame")}
    step = run["problem_step"]
    if run["outcome"] != "error":
        label = QCoreApplication.translate("CVFeedback", "Запуск обработки")
    elif step is None:
        label = QCoreApplication.translate("CVFeedback", "Запуск с ошибкой")
    else:
        label = QCoreApplication.translate("CVFeedback", "Запуск с ошибкой в шаге «{name}»").format(
            name=_plain(step["title"] or step["type"]))
    return ObjectFacts("run", label, facts, {"action": "cv.inspect_runs", "arguments": {"run_id": run["run_id"]}})


def _plain(name):
    """A name inside the reference of a message: one line, no closing bracket."""
    return " ".join(str(name).split()).replace("[", "(").replace("]", ")")


def _step(mode, _editor, spec, step):
    method = step.type if mode == "chain" else step.node_type
    described = get_method_by_step_type(method, cv_mode=spec.cv_mode)
    definition = described.get_step_definition() if described is not None else None
    node = get_graph_node_catalog(spec.cv_mode).get(method)
    title = _plain((step.title if mode == "graph" else "") or (definition.title if definition else "") or method)
    params, texts = _changed_params(step.params, node.default_params if node else {}, definition)
    facts = {"scheme": mode, "id": step.id, "method": method, "enabled": step.enabled, "params": params}
    if texts:
        facts["changed_text_params"] = texts
    if mode == "graph":
        facts["name"] = step.title
    label = QCoreApplication.translate("CVFeedback", "Шаг «{name}»").format(name=title)
    return ObjectFacts("step", label, facts, {"action": "cv.inspect_runs", "arguments": {"node_id": step.id}})


def _changed_params(params, defaults, definition):
    """Values that differ from the method's own, and fingerprints of such texts by name.

    A text may be source code, a path or a setting of a provider: the agent reads it with its own tools.
    """
    choices = {param.name for param in (definition.params if definition else ())
               if param.kind in ("choice", "multi_choice")}
    changed = {name: deepcopy(value) for name, value in sorted((params or {}).items())
               if name not in defaults or defaults[name] != value}
    shown = {name: value for name, value in changed.items()
             if value is None or isinstance(value, (bool, int, float)) or name in choices}
    return shown, {name: fingerprint(value) for name, value in changed.items() if name not in shown}
