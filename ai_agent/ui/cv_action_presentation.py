"""Finite CV view targets derived from owner state, never model widget locators."""
from __future__ import annotations

from copy import deepcopy
import json

from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.pipeline.registry import get_step_title
from ui_common.action_presentation import ActionPresentationStep
from ui_common.highlight_overlay import visible_widget_global_rect



def _value(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 180 else text[:177] + "…"


class _NodeTarget:
    def __init__(self, graph_view, node_id):
        self.graph_view, self.node_id = graph_view, node_id
        self.widget = graph_view.view.viewport()

    def is_alive(self):
        return isValid(self.graph_view) and isValid(self.widget)

    def _visible_rect(self):
        if not self.is_alive():
            return QRect()
        rect = self.graph_view.node_viewport_rect(self.node_id)
        visible = visible_widget_global_rect(self.widget, self.widget.window())
        return rect.intersected(visible.translated(-self.widget.mapToGlobal(QPoint())))

    def isVisible(self):
        return self.is_alive() and not self._visible_rect().isEmpty()

    def _rect(self):
        # Before reveal, an offscreen node still has geometry. During painting
        # only its visible part is exposed, clipped to the actual viewport.
        visible = self._visible_rect()
        return visible if not visible.isEmpty() else self.graph_view.node_viewport_rect(self.node_id)

    def rect(self):
        return QRect(QPoint(), self._rect().size())

    def mapTo(self, host, point):
        return self.widget.mapTo(host, self._rect().topLeft() + point)


class CVActionPresentation:
    def __init__(self, panel):
        self.panel = panel

    def capture(self, kind):
        panel = self.panel
        params = getattr(panel, "method_params_editor", None)
        pipeline = getattr(panel, "pipeline_editor", None)
        state = {
            "mode": self._combo("mode_box"), "method": self._combo("single_method_box"),
            "scope": bool(panel.apply_to_full_image_chk.isChecked()) if hasattr(panel, "apply_to_full_image_chk") else None,
            "params": deepcopy(params.get_params()) if params is not None else {},
            "nodes": {}, "steps": {}, "edges": (),
        }
        if pipeline is not None and callable(getattr(pipeline, "get_graph_spec", None)):
            spec = pipeline.get_graph_spec()
            state["nodes"] = {node.id: {"title": node.title, "enabled": node.enabled,
                                        "params": deepcopy(node.params)} for node in spec.nodes}
            state["edges"] = tuple((e.id, e.source_node_id, e.source_port_key,
                                     e.target_node_id, e.target_port_key, e.enabled) for e in spec.edges)
        if pipeline is not None and callable(getattr(pipeline, "get_spec", None)):
            spec = pipeline.get_spec()
            state["steps"] = {step.id: {"title": get_step_title(step.type, cv_mode=spec.cv_mode), "enabled": step.enabled,
                                        "params": deepcopy(step.params)} for step in spec.steps}
        return state

    def _combo(self, name):
        combo = getattr(self.panel, name, None)
        return (combo.currentData(MODE_KEY_ROLE), combo.currentText()) if combo is not None else (None, "")

    def _token(self):
        panel = self.panel
        pipeline = getattr(panel, "pipeline_editor", None)
        params = getattr(panel, "method_params_editor", None)
        selection = getattr(panel, "current_selection_context_token", lambda: None)()
        return (self._combo("mode_box"), self._combo("single_method_box"),
                deepcopy(params.get_params()) if params is not None else {},
                bool(panel.apply_to_full_image_chk.isChecked()) if hasattr(panel, "apply_to_full_image_chk") else None,
                getattr(pipeline, "get_graph_authority_generation", lambda: None)(),
                getattr(pipeline, "get_pipeline_authority_generation", lambda: None)(),
                getattr(selection, "stable_key", None))

    def describe(self, kind, before, result):
        if before is None:
            return []
        after = self.capture(kind)
        token = self._token()
        panel = self.panel
        valid = lambda: isValid(panel) and self._token() == token
        steps = []
        def add(resolve, text, reveal=None):
            steps.append(ActionPresentationStep(panel.window(), resolve, text, valid, reveal))

        for key, attr, title in (("mode", "mode_box", QCoreApplication.translate('AgentCVPresentation', "Режим обработки")),
                                 ("method", "single_method_box", QCoreApplication.translate('AgentCVPresentation', "Операция"))):
            if before[key] != after[key]:
                add(lambda attr=attr: getattr(panel, attr),
                    f"{title}: {before[key][1]} → {after[key][1]}")
        if before["scope"] != after["scope"]:
            label = lambda full: QCoreApplication.translate('AgentCVPresentation', "Весь кадр") if full else QCoreApplication.translate('AgentCVPresentation', "Выделенная область")
            add(lambda: panel.apply_to_full_image_chk,
                QCoreApplication.translate('AgentCVPresentation', "Вход обработки") + f": {label(before['scope'])} → {label(after['scope'])}")
        editor = getattr(panel, "method_params_editor", None)
        for name, value in after["params"].items():
            if before["params"].get(name) != value and callable(getattr(editor, "parameter_widget", None)):
                control = editor.parameter_widget(name)
                label = control.accessibleName().strip() if isinstance(control, QWidget) and isValid(control) else ""
                add(lambda name=name: panel.method_params_editor.parameter_widget(name),
                    f"{label or name}: {_value(before['params'].get(name))} → {_value(value)}")

        pipeline = getattr(panel, "pipeline_editor", None)
        graph = getattr(getattr(pipeline, "graph_host", None), "graph_view", None)
        linear = getattr(pipeline, "linear_editor", None)
        for family, owner in (("nodes", graph), ("steps", linear)):
            for identity, row in after[family].items():
                old = before[family].get(identity)
                if old == row:
                    continue
                changes = []
                if old is None:
                    changes.append(QCoreApplication.translate('AgentCVPresentation', "Добавлено"))
                elif old["enabled"] != row["enabled"]:
                    changes.append(QCoreApplication.translate('AgentCVPresentation', "Включено") if row["enabled"] else QCoreApplication.translate('AgentCVPresentation', "Отключено"))
                old_params = old["params"] if old else {}
                for name, value in row["params"].items():
                    if old_params.get(name) != value:
                        changes.append(f"{name}: {_value(old_params.get(name))} → {_value(value)}")
                text = row["title"] + "\n" + "\n".join(changes)
                if family == "nodes" and owner is not None and after["mode"][0] == "pipeline_graph":
                    add(lambda owner=owner, identity=identity: _NodeTarget(owner, identity), text,
                        lambda owner=owner, identity=identity: owner.reveal_node(identity))
                elif family == "steps" and owner is not None and after["mode"][0] == "pipeline_linear":
                    add(lambda owner=owner, identity=identity: owner.step_presentation_widget(identity), text,
                        lambda owner=owner, identity=identity: owner.reveal_step(identity))
                else:
                    add(lambda: panel.mode_box, QCoreApplication.translate('AgentCVPresentation', "Черновик схемы") + "\n" + text)
            removed = set(before[family]) - set(after[family])
            if removed:
                text = QCoreApplication.translate('AgentCVPresentation', "Удалено из схемы") + ": " + ", ".join(before[family][i]["title"] for i in sorted(removed))
                add(lambda: pipeline if pipeline is not None and pipeline.isVisible() else panel.mode_box, text)
        if before["edges"] != after["edges"]:
            add(lambda: graph if graph is not None and graph.isVisible() else panel.mode_box,
                QCoreApplication.translate('AgentCVPresentation', "Соединения схемы изменены") + f"\n{len(before['edges'])} → {len(after['edges'])}")
        if not steps:
            names = {"cv.run_current": "apply_btn", "cv.assign_current_workflow": "save_btn",
                     "cv.apply_result_regions": "preview"}
            target = getattr(panel, names.get(kind, ""), None)
            if not isinstance(target, QWidget):
                target = panel.mode_box
            # 'Run submitted' is not presented as successful recognition.
            add(lambda: target, str(result.message or kind))
        return steps[:12]
