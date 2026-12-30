"""The processing set up in a CV panel as plain steps, for views outside the panel.

The panel editors stay the only owners of the values. This adapter reads the current
operation, chain or graph from them, sends one parameter back through the same path as
the panel's own field, and reports which value changed and who changed it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from ..methods.core.param_normalization import normalize_params_against_schema
from ..methods.core.registry import get_method, get_method_by_step_type
from ..methods.core.schema import ParamDef
from .constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_current_algo_ui_mode,
)

PERSON = "person"
AGENT = "agent"

# Their settings are a program or a prompt, not a list of parameters.
_PROGRAMMABLE = frozenset({"python_code", "ai_request"})


@dataclass(frozen=True, slots=True)
class ProcessingStep:
    id: str
    title: str
    params: tuple[ParamDef, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)
    inputs: tuple[str, ...] = ()  # ids of the steps it takes data from
    enabled: bool = True
    editable: bool = True
    method_key: str = ""


@dataclass(frozen=True, slots=True)
class ParameterEdit:
    step_id: str
    step_title: str
    name: str
    label: str
    before: Any
    after: Any
    author: str  # PERSON or AGENT


class ProcessingSettings(QObject):
    changed = Signal()
    edited = Signal(object)  # ParameterEdit

    def __init__(self, panel, *, agent_acting: Callable[[], bool] = lambda: False):
        super().__init__(panel)
        self._panel = panel
        self._agent_acting = agent_acting
        self._watched = False
        self._own_edit = False
        self._author = PERSON
        self._subject: tuple[str, str] | None = None
        self._steps: tuple[ProcessingStep, ...] = ()
        # One edit reaches the panel as several signals, and selecting an object replaces
        # all values before the panel knows its new subject: compare once they settle.
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(0)
        self._settle.timeout.connect(self._publish)
        workspace = panel.pipeline_editor
        for signal in (
            panel.method_params_editor.params_changed,
            workspace.linear_editor.changed,
            workspace.graph_host.changed,
            panel.mode_box.currentIndexChanged,
            panel.single_method_box.currentIndexChanged,
        ):
            signal.connect(self._on_panel_changed)

    # -- reading ---------------------------------------------------------

    def mode(self) -> str:
        return get_current_algo_ui_mode(self._panel)

    def steps(self) -> tuple[ProcessingStep, ...]:
        """The steps as of the last ``changed``."""
        return self._steps

    def _read(self) -> tuple[ProcessingStep, ...]:
        mode = self.mode()
        if mode == UI_MODE_SINGLE_METHOD:
            return self._single_step()
        if mode == UI_MODE_PIPELINE_LINEAR:
            return self._linear_steps()
        if mode == UI_MODE_PIPELINE_GRAPH:
            return self._graph_steps()
        return ()

    def _single_step(self) -> tuple[ProcessingStep, ...]:
        editor = self._panel.method_params_editor
        key = editor.get_mode()
        if not key:
            return ()
        method = get_method(key, cv_mode=editor.catalog_mode)
        step_type = str(getattr(method, "step_type", "") or "")
        return (
            ProcessingStep(
                id=key,
                title=str(getattr(method, "display_name", "") or key),
                params=editor.schema(),
                values=editor.get_params(),
                editable=method is not None and step_type not in _PROGRAMMABLE,
                method_key=key,
            ),
        )

    def _linear_steps(self) -> tuple[ProcessingStep, ...]:
        spec = self._panel.pipeline_editor.linear_editor.get_spec()
        result, previous = [], ()
        for step in spec.steps or ():
            result.append(
                _described(step.id, step.type, "", step.params, spec.cv_mode,
                           enabled=step.enabled, inputs=previous)
            )
            previous = (step.id,)
        return tuple(result)

    def _graph_steps(self) -> tuple[ProcessingStep, ...]:
        from ..pipeline.method_graph_ui.catalog import graph_spec_cv_mode
        from ..pipeline.method_graph_ui.control_presentation import control_title
        from ..pipeline.method_graph_ui.lock_state import is_graph_node_locked
        from ..pipeline.method_graph_ui.models import GraphNodeRole

        spec = self._panel.pipeline_editor.graph_host.get_graph_spec()
        cv_mode = graph_spec_cv_mode(spec)
        inputs: dict[str, list[str]] = {}
        linked: set[str] = set()
        for edge in spec.edges or ():
            linked.update((edge.source_node_id, edge.target_node_id))
            sources = inputs.setdefault(edge.target_node_id, [])
            if edge.enabled and edge.source_node_id not in sources:
                sources.append(edge.source_node_id)
        return tuple(
            _described(node.id, node.node_type, control_title(node.node_type, node.title),
                       node.params, cv_mode, enabled=node.enabled,
                       inputs=tuple(inputs.get(node.id, ())),
                       editable=not is_graph_node_locked(node))
            for node in spec.nodes or ()
            # Every graph keeps its built-in inputs, used or not.
            if node.role is not GraphNodeRole.SOURCE or node.id in linked
        )

    # -- editing ---------------------------------------------------------

    def set_value(self, step_id: str, name: str, value: Any, *, preview: bool = False) -> None:
        """A person's edit made outside the panel; ``preview`` is a value still being dragged."""
        mode = self.mode()
        self._own_edit = True
        try:
            if mode == UI_MODE_SINGLE_METHOD:
                self._panel.method_params_editor.edit_param(name, value, preview=preview)
            elif preview:
                # Each chain or graph edit is one entry of its history.
                return
            elif mode == UI_MODE_PIPELINE_LINEAR:
                self._panel.pipeline_editor.linear_editor.edit_step_param(step_id, name, value)
            elif mode == UI_MODE_PIPELINE_GRAPH:
                self._panel.pipeline_editor.graph_host.edit_node_param(step_id, name, value)
        finally:
            self._own_edit = False

    # -- reporting -------------------------------------------------------

    def set_watched(self, watched: bool) -> None:
        """Nobody looks: the panel's changes cost nothing."""
        self._watched = watched
        self._subject = None
        self.refresh()

    def refresh(self) -> None:
        """The panel may now show another object's processing; it restores it silently."""
        if self._watched:
            self._settle.start()

    def _on_panel_changed(self, *_args) -> None:
        if self._watched:
            self._author = AGENT if self._agent_acting() and not self._own_edit else PERSON
            self._settle.start()

    def _publish(self) -> None:
        subject = (self._panel.current_selection_context_token().element_id, self.mode())
        known = {step.id: step for step in self._steps} if subject == self._subject else {}
        self._subject, self._steps = subject, self._read()
        self.changed.emit()
        for step in self._steps:
            before = known.get(step.id)
            if before is None:
                continue
            for param in step.params:
                if param.name not in step.values or param.name not in before.values:
                    continue
                old, new = before.values[param.name], step.values[param.name]
                if old != new:
                    self.edited.emit(ParameterEdit(
                        step.id, step.title, param.name, param.label, old, new, self._author,
                    ))


def binding_title(binding: Mapping[str, Any]) -> str:
    """What processes a region, in one line: the operation, the chain's steps or the graph."""
    from ..pipeline.registry import get_step_title

    cv_mode = binding["cv_mode"]
    if binding["ui_mode"] == UI_MODE_SINGLE_METHOD:
        method = get_method(binding["mode"], cv_mode=cv_mode)
        return str(getattr(method, "display_name", "") or binding["mode"])
    if binding["ui_mode"] == UI_MODE_PIPELINE_LINEAR:
        titles = [get_step_title(step["type"], cv_mode=cv_mode)
                  for step in binding["pipeline"].get("steps", ()) if step.get("enabled", True)]
        return " → ".join(titles[:2] + ["…"] * (len(titles) > 2))
    nodes = [node for node in (binding["graph"] or {}).get("nodes", ())
             if node.get("role") not in {"source", "sink"}]
    return QCoreApplication.translate(
        "ProcessingSettings", "Граф, узлов: {count}").format(count=len(nodes))


def value_text(param: ParamDef, value: Any) -> str:
    """The value the way its field shows it."""
    if param.kind == "bool":
        return (QCoreApplication.translate("ProcessingSettings", "да") if value
                else QCoreApplication.translate("ProcessingSettings", "нет"))
    if param.kind in {"choice", "multi_choice"}:
        labels = {str(choice.value): choice.label for choice in param.choices}
        items = value if isinstance(value, (list, tuple)) else (value,)
        return ", ".join(str(labels.get(str(item), item)) for item in items)
    if param.kind == "float":
        try:
            return f"{float(value):g}{param.suffix}"
        except (TypeError, ValueError):
            pass
    text = f"{value}{param.suffix}"
    return text if len(text) <= 40 else text[:39] + "…"


def _described(step_id, step_type, title, params, cv_mode, *, enabled, inputs, editable=True):
    from ..pipeline.registry import remap_step_param_aliases

    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    definition = method.get_step_definition() if method is not None else None
    schema = tuple(getattr(definition, "params", ()) or ())
    return ProcessingStep(
        id=step_id,
        title=str(title or getattr(definition, "title", "") or step_type),
        params=schema,
        values=normalize_params_against_schema(
            schema, remap_step_param_aliases(step_type, dict(params or {})),
            defaults=dict(getattr(definition, "default_params", {}) or {}), include_defaults=True),
        inputs=inputs,
        enabled=bool(enabled),
        editable=bool(editable and schema and step_type not in _PROGRAMMABLE),
        method_key=str(getattr(method, "name", "") or ""),
    )


__all__ = [
    "AGENT", "PERSON", "ParameterEdit", "ProcessingSettings", "ProcessingStep",
    "binding_title", "value_text",
]
