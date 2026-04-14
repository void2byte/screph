from __future__ import annotations

import logging

from PySide6.QtWidgets import QMessageBox

from ..catalog import build_graph_node
from ..comment_frames import update_comment_frame
from ..edit_ops import update_graph_node
from ..lock_state import is_comment_frame_locked, is_graph_node_locked, with_locked_metadata
from .support import bind_methods

logger = logging.getLogger(__name__)

_REQUIRED_NODE_TYPES = ("source_image", "result_output")
_REQUIRED_NODE_IDS = {
    "source_image": "graph-source-image",
    "result_output": "graph-result-output",
}


def _current_selection_descriptor(self) -> dict[str, str] | None:
    selected_nodes = self.graph_view.get_selected_nodes()
    selected_edges = self.graph_view.get_selected_edges()
    selected_frames = self.graph_view.get_selected_comment_frames()
    total = len(selected_nodes) + len(selected_edges) + len(selected_frames)
    if total != 1:
        return None
    node = self.graph_view.get_selected_node()
    edge = self.graph_view.get_selected_edge()
    frame = self.graph_view.get_selected_comment_frame()
    if edge is not None and node is None:
        return {"kind": "edge", "id": str(edge.id or "")}
    if frame is not None and node is None and edge is None:
        return {"kind": "frame", "id": str(frame.id or "")}
    if node is not None:
        return {"kind": "node", "id": str(node.id or "")}
    return None


def _resolve_selection_descriptor(self, descriptor: dict[str, str] | None):
    if not descriptor:
        return None, None
    kind = str(descriptor.get("kind") or "").strip()
    item_id = str(descriptor.get("id") or "").strip()
    if kind == "node":
        return kind, self._find_node_by_id(item_id)
    if kind == "edge":
        return kind, self._find_edge_by_id(item_id)
    if kind == "frame":
        return kind, self._find_comment_frame_by_id(item_id)
    return None, None


def _select_descriptor(self, descriptor: dict[str, str] | None) -> None:
    if not descriptor:
        return
    kind = str(descriptor.get("kind") or "").strip()
    item_id = str(descriptor.get("id") or "").strip()
    if kind == "node":
        self.graph_view.select_node(item_id)
    elif kind == "edge":
        self.graph_view.select_edge(item_id)
    elif kind == "frame":
        self.graph_view.select_comment_frame(item_id)


def _is_graph_node_locked(self, node_id: str) -> bool:
    node = self._find_node_by_id(node_id)
    return bool(node is not None and is_graph_node_locked(node))


def _is_comment_frame_locked(self, frame_id: str) -> bool:
    frame = self._find_comment_frame_by_id(frame_id)
    return bool(frame is not None and is_comment_frame_locked(frame))


def _required_node_position(self, node_type: str) -> tuple[float, float]:
    workspace_width, _workspace_height = self.graph_view.get_workspace_preferences()
    normalized_type = str(node_type or "").strip()
    if normalized_type == "source_image":
        return (40.0, 80.0)
    if normalized_type == "result_output":
        return (max(float(workspace_width) - 260.0, 320.0), 80.0)
    return (40.0, 80.0)


def _protect_required_nodes_enabled(self) -> bool:
    return bool(getattr(self, "_protect_required_nodes", True))


def _is_required_graph_node(self, node_or_id) -> bool:
    if not self._protect_required_nodes_enabled():
        return False
    node = node_or_id
    if not hasattr(node_or_id, "node_type"):
        node = self._find_node_by_id(str(node_or_id or ""))
    return bool(node is not None and str(getattr(node, "node_type", "") or "") in _REQUIRED_NODE_TYPES)


def _ensure_required_nodes(self) -> bool:
    if not self._protect_required_nodes_enabled():
        return False
    changed = False
    nodes_by_type = {
        str(getattr(node, "node_type", "") or ""): node
        for node in (self._graph_spec.nodes or [])
    }
    workspace_width, workspace_height = self.graph_view.get_workspace_preferences()
    min_x = 24.0
    min_y = 24.0
    max_x = max(float(workspace_width) - 260.0, min_x)
    max_y = max(float(workspace_height) - 120.0, min_y)

    for node_type in _REQUIRED_NODE_TYPES:
        node = nodes_by_type.get(node_type)
        if node is None:
            node = build_graph_node(
                node_type,
                node_id=_REQUIRED_NODE_IDS.get(node_type),
                position=self._required_node_position(node_type),
            )
            self._graph_spec.nodes.append(node)
            nodes_by_type[node_type] = node
            changed = True
            continue
        if not bool(getattr(node, "enabled", True)):
            node.enabled = True
            changed = True
        try:
            x = min(max(float(node.position[0]), min_x), max_x)
            y = min(max(float(node.position[1]), min_y), max_y)
            if (x, y) != tuple(node.position):
                node.position = (x, y)
                changed = True
        except Exception as exc:
            logger.debug(
                "Method-flow selection tools: failed to clamp required node position node_type=%s",
                node_type,
                exc_info=exc,
            )
            node.position = self._required_node_position(node_type)
            changed = True
    return changed


def _refresh_info_label(self) -> None:
    base_text = str(getattr(self, "_info_base_text", "") or "").strip()
    if not hasattr(self, "info_label"):
        return
    note_lines = []
    if self._protect_required_nodes_enabled():
        note_lines.append(
            self.tr(
                "Для исполняемого графа обязательные ноды Input Image и Result Output "
                "добавляются автоматически, остаются включёнными и не удаляются."
            )
        )
    else:
        note_lines.append(
            self.tr(
                "Защита обязательных нод отключена. Если вы хотите выполнять граф, "
                "убедитесь, что в нём вручную добавлены Input Image и Result Output."
            )
        )
    text = base_text
    if note_lines:
        text = f"{base_text}\n\n" + "\n".join(note_lines) if base_text else "\n".join(note_lines)
    self.info_label.setText(text)


def _set_graph_node_locked(self, node_id: str, locked: bool) -> bool:
    node = self._find_node_by_id(node_id)
    if node is None:
        return False
    if self._is_required_graph_node(node_id):
        return False
    result = update_graph_node(
        self._graph_spec,
        node_id,
        metadata=with_locked_metadata(getattr(node, "metadata", {}) or {}, locked),
    )
    return bool(result.ok)


def _set_comment_frame_locked(self, frame_id: str, locked: bool) -> bool:
    frame = self._find_comment_frame_by_id(frame_id)
    if frame is None:
        return False
    result = update_comment_frame(
        self._graph_spec,
        frame_id,
        metadata=with_locked_metadata(getattr(frame, "metadata", {}) or {}, locked),
    )
    return bool(result.ok)


def _set_selected_lock_state(self, locked: bool) -> None:
    selected_nodes = self.graph_view.get_selected_nodes()
    selected_frames = self.graph_view.get_selected_comment_frames()
    changed = False
    for node in selected_nodes:
        changed = self._set_graph_node_locked(str(node.id or ""), locked) or changed
    for frame in selected_frames:
        changed = self._set_comment_frame_locked(str(frame.id or ""), locked) or changed
    if not changed:
        self.set_status_message(self.tr("Нечего блокировать") if locked else self.tr("Нечего разблокировать"))
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_items(
        node_ids=[str(node.id or "") for node in selected_nodes],
        frame_ids=[str(frame.id or "") for frame in selected_frames],
    )
    self._record_history("Lock selection" if locked else "Unlock selection")
    self.set_status_message(self.tr("Выделение заблокировано") if locked else self.tr("Выделение разблокировано"))
    self.refresh_view()
    self.changed.emit()


def _pin_current_selection(self) -> None:
    descriptor = self._current_selection_descriptor()
    if descriptor is None:
        QMessageBox.information(
            self,
            self.tr("Закрепить инспектор"),
            self.tr("Сначала выберите ровно один узел, связь или frame комментария."),
        )
        return
    self._pinned_selection = dict(descriptor)
    self.inspectors_tabs.setCurrentIndex(1)
    self._refresh_pinned_inspector()
    self._refresh_pinned_actions()
    self.set_status_message(self.tr("Текущий инспектор закреплён"))


def _clear_pinned_selection(self) -> None:
    if self._pinned_selection is None:
        return
    self._pinned_selection = None
    self._refresh_pinned_inspector()
    self._refresh_pinned_actions()
    self.set_status_message(self.tr("Закрепление инспектора снято"))


def _pin_current_runtime_step(self) -> None:
    snapshot = self._runtime_snapshot()
    trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
    normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
    if normalized is None or not trace:
        QMessageBox.information(
            self,
            self.tr("Закрепить runtime-шаг"),
            self.tr("Сначала выберите конкретный runtime-шаг."),
        )
        return
    entry = dict(trace[normalized] or {})
    frame = getattr(snapshot, "frame", None) if snapshot is not None else None
    self._pinned_runtime_step = {
        "step_index": normalized,
        "trace_len": len(trace),
        "frame_id": id(frame) if frame is not None else None,
        "entry": self._clone_runtime_entry_value(entry),
    }
    self._refresh_pinned_runtime_step_widgets()
    self._refresh_runtime_step_controls()
    self._refresh_recommended_actions()
    self.set_status_message(self.tr("Текущий runtime-шаг закреплён"))


def _clear_pinned_runtime_step(self) -> None:
    if self._pinned_runtime_step is None:
        return
    self._pinned_runtime_step = None
    self._refresh_pinned_runtime_step_widgets()
    self._refresh_runtime_step_controls()
    self._refresh_recommended_actions()
    self.set_status_message(self.tr("Закрепление runtime-шагa снято"))


def _jump_to_pinned_runtime_step(self) -> None:
    pinned = dict(self._pinned_runtime_step or {})
    if not pinned:
        return
    snapshot = self._runtime_snapshot()
    trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
    if not trace:
        self.set_status_message(self.tr("Сейчас нет доступной runtime-трассы"))
        return
    try:
        step_index = int(pinned.get("step_index"))
    except Exception:
        self.set_status_message(self.tr("Закреплённый runtime-шаг недействителен"))
        return
    if step_index < 0 or step_index >= len(trace):
        self.set_status_message(self.tr("Закреплённый runtime-шаг находится вне текущей трассы"))
        return
    self._set_runtime_step_index(step_index)
    pinned_entry = dict(pinned.get("entry") or {})
    current_entry = dict(trace[step_index] or {})
    same_node = str(pinned_entry.get("id") or "") == str(current_entry.get("id") or "")
    if same_node:
        self.set_status_message(self.tr("Переход выполнен к закреплённому runtime-шагу"))
    else:
        self.set_status_message(self.tr("Переход выполнен к закреплённому индексу шага в последней runtime-трассе"))


def _swap_pinned_selection(self) -> None:
    current = self._current_selection_descriptor()
    pinned = dict(self._pinned_selection or {})
    if current is None or not pinned:
        QMessageBox.information(
            self,
            self.tr("Поменять инспекторы"),
            self.tr("Для обмена нужен один закреплённый элемент и один текущий выбранный элемент."),
        )
        return
    self._pinned_selection = current
    self._select_descriptor(pinned)
    self._refresh_pinned_inspector()
    self._refresh_pinned_actions()
    self.set_status_message(self.tr("Текущий и закреплённый инспекторы поменяны местами"))


def _build_frame_details_text(self, frame) -> str:
    lines = [
        self.tr("Название: {value}").format(value=frame.title),
        self.tr("ID: {value}").format(value=frame.id),
        self.tr("Позиция: ({x:.1f}, {y:.1f})").format(x=frame.position[0], y=frame.position[1]),
        self.tr("Размер: ({w:.1f}, {h:.1f})").format(w=frame.size[0], h=frame.size[1]),
        self.tr("Цвет: {value}").format(value=frame.color),
    ]
    if str(frame.comment or "").strip():
        lines.append("")
        lines.append(self.tr("Комментарий:"))
        lines.append(str(frame.comment or ""))
    return "\n".join(lines)


SELECTION_METHOD_NAMES = [
    "_current_selection_descriptor",
    "_resolve_selection_descriptor",
    "_select_descriptor",
    "_is_graph_node_locked",
    "_is_comment_frame_locked",
    "_required_node_position",
    "_protect_required_nodes_enabled",
    "_is_required_graph_node",
    "_ensure_required_nodes",
    "_refresh_info_label",
    "_set_graph_node_locked",
    "_set_comment_frame_locked",
    "_set_selected_lock_state",
    "_pin_current_selection",
    "_clear_pinned_selection",
    "_pin_current_runtime_step",
    "_clear_pinned_runtime_step",
    "_jump_to_pinned_runtime_step",
    "_swap_pinned_selection",
    "_build_frame_details_text",
]


def bind_selection_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), SELECTION_METHOD_NAMES)
