from __future__ import annotations

from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication

from ..catalog import build_graph_node, graph_spec_cv_mode
from ..comment_frames import update_comment_frame
from ..edit_ops import update_graph_node
from ..lock_state import is_comment_frame_locked, is_graph_node_locked, with_locked_metadata
from ..models import (
    GraphOutputBinding,
    infer_graph_output_binding,
    resolve_graph_output_binding,
)

logger = logging.getLogger(__name__)


_REQUIRED_NODE_TYPES = ("source_image", "result_output")
_REQUIRED_NODE_IDS = {
    "source_image": "graph-source-image",
    "result_output": "graph-result-output",
    "source_frame_stream": "graph-source-frame-stream",
}


class MethodFlowSelectionMethods:
    """Methods composed explicitly into the method-flow host."""
    def _required_node_types(self, spec=None) -> tuple[str, ...]:
        target_spec = spec if spec is not None else self._graph_spec
        if target_spec.execution_family == "temporal":
            return ("source_frame_stream",)
        return _REQUIRED_NODE_TYPES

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
        if normalized_type in {"source_image", "source_frame_stream"}:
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
        return bool(
            node is not None
            and str(getattr(node, "node_type", "") or "") in self._required_node_types()
        )


    def _ensure_required_nodes(self, spec=None) -> bool:
        if not self._protect_required_nodes_enabled():
            return False
        target_spec = spec if spec is not None else self._graph_spec
        changed = False
        nodes_by_type = {
            str(getattr(node, "node_type", "") or ""): node
            for node in (target_spec.nodes or [])
        }
        workspace_width, workspace_height = self.graph_view.get_workspace_preferences()
        min_x = 24.0
        min_y = 24.0
        max_x = max(float(workspace_width) - 260.0, min_x)
        max_y = max(float(workspace_height) - 120.0, min_y)

        for node_type in self._required_node_types(target_spec):
            node = nodes_by_type.get(node_type)
            if node is None:
                node = build_graph_node(
                    node_type,
                    node_id=_REQUIRED_NODE_IDS.get(node_type),
                    position=self._required_node_position(node_type),
                    cv_mode=graph_spec_cv_mode(target_spec),
                )
                target_spec.nodes.append(node)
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
        current_binding = getattr(target_spec, "output_binding", None)
        inferred_binding = infer_graph_output_binding(target_spec)
        if target_spec.execution_family == "temporal":
            desired_binding = GraphOutputBinding()
        elif current_binding is None:
            desired_binding = inferred_binding
        else:
            resolved_binding = resolve_graph_output_binding(target_spec)
            result_node = next(
                (
                    node
                    for node in target_spec.nodes
                    if str(node.id or "") == resolved_binding.result_node_id
                    and str(node.node_type or "") == "result_output"
                    and bool(node.enabled)
                ),
                None,
            )
            preview_node = next(
                (
                    node
                    for node in target_spec.nodes
                    if str(node.id or "") == resolved_binding.preview_node_id
                    and str(node.node_type or "") == "preview_output"
                    and bool(node.enabled)
                ),
                None,
            )
            desired_binding = GraphOutputBinding(
                result_node_id=(
                    str(result_node.id or "")
                    if result_node is not None
                    else inferred_binding.result_node_id
                ),
                preview_node_id=(
                    str(preview_node.id or "")
                    if preview_node is not None
                    else ""
                ),
            )
        if current_binding != desired_binding:
            target_spec.output_binding = desired_binding
            changed = True
        return changed


    def _refresh_info_label(self) -> None:
        base_text = str(getattr(self, "_info_base_text", "") or "").strip()
        if not hasattr(self, "info_label"):
            return
        note_lines = []
        if self._protect_required_nodes_enabled() and self._graph_spec.execution_family == "temporal":
            note_lines.append(
                QCoreApplication.translate(
                    "MethodFlowSelectionTools",
                    "Для temporal-графа Frame Stream Input добавляется автоматически, "
                    "остаётся включённым и не удаляется."
                )
            )
        elif self._protect_required_nodes_enabled():
            note_lines.append(
                QCoreApplication.translate('MethodFlowSelectionTools',
                    "Для исполняемого графа обязательные узлы «Входное изображение» и «Выход результата» "
                    "добавляются автоматически, остаются включёнными и не удаляются."
                )
            )
        else:
            note_lines.append(
                QCoreApplication.translate('MethodFlowSelectionTools',
                    "Защита обязательных нод отключена. Если вы хотите выполнять граф, "
                    "убедитесь, что в нём вручную добавлены «Входное изображение» и «Выход результата»."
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
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Нечего блокировать") if locked else QCoreApplication.translate('MethodFlowSelectionTools', "Нечего разблокировать"))
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        self.graph_view.select_items(
            node_ids=[str(node.id or "") for node in selected_nodes],
            frame_ids=[str(frame.id or "") for frame in selected_frames],
        )
        if not self._record_history(
            "Lock selection" if locked else "Unlock selection"
        ):
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Выделение заблокировано") if locked else QCoreApplication.translate('MethodFlowSelectionTools', "Выделение разблокировано"))
        self.refresh_view()
        self.layoutChanged.emit()


    def _pin_current_selection(self) -> None:
        descriptor = self._current_selection_descriptor()
        if descriptor is None:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowSelectionTools', "Закрепить инспектор"),
                QCoreApplication.translate('MethodFlowSelectionTools', "Сначала выберите ровно один узел, связь или frame комментария."),
            )
            return
        self._pinned_selection = dict(descriptor)
        self.inspectors_tabs.setCurrentIndex(1)
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Текущий инспектор закреплён"))


    def _clear_pinned_selection(self) -> None:
        if self._pinned_selection is None:
            return
        self._pinned_selection = None
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Закрепление инспектора снято"))


    def _pin_current_runtime_step(self) -> None:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        if normalized is None or not trace:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowSelectionTools', "Закрепить шаг выполнения"),
                QCoreApplication.translate('MethodFlowSelectionTools', "Сначала выберите конкретный шаг выполнения."),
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
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Текущий шаг выполнения закреплён"))


    def _clear_pinned_runtime_step(self) -> None:
        if self._pinned_runtime_step is None:
            return
        self._pinned_runtime_step = None
        self._refresh_pinned_runtime_step_widgets()
        self._refresh_runtime_step_controls()
        self._refresh_recommended_actions()
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Закрепление шага выполнения снято"))


    def _jump_to_pinned_runtime_step(self) -> None:
        pinned = dict(self._pinned_runtime_step or {})
        if not pinned:
            return
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        if not trace:
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Сейчас нет доступной трассы выполнения"))
            return
        try:
            step_index = int(pinned.get("step_index"))
        except Exception:
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Закреплённый шаг выполнения недействителен"))
            return
        if step_index < 0 or step_index >= len(trace):
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Закреплённый шаг выполнения находится вне текущей трассы"))
            return
        self._set_runtime_step_index(step_index)
        pinned_entry = dict(pinned.get("entry") or {})
        current_entry = dict(trace[step_index] or {})
        same_node = str(pinned_entry.get("id") or "") == str(current_entry.get("id") or "")
        if same_node:
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Переход выполнен к закреплённому шагу выполнения"))
        else:
            self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Переход выполнен к закреплённому индексу шага в последней трассе выполнения"))


    def _swap_pinned_selection(self) -> None:
        current = self._current_selection_descriptor()
        pinned = dict(self._pinned_selection or {})
        if current is None or not pinned:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowSelectionTools', "Поменять инспекторы"),
                QCoreApplication.translate('MethodFlowSelectionTools', "Для обмена нужен один закреплённый элемент и один текущий выбранный элемент."),
            )
            return
        self._pinned_selection = current
        self._select_descriptor(pinned)
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()
        self.set_status_message(QCoreApplication.translate('MethodFlowSelectionTools', "Текущий и закреплённый инспекторы поменяны местами"))


    def _build_frame_details_text(self, frame) -> str:
        lines = [
            QCoreApplication.translate('MethodFlowSelectionTools', "Название: {value}").format(value=frame.title),
            QCoreApplication.translate('MethodFlowSelectionTools', "ID: {value}").format(value=frame.id),
            QCoreApplication.translate('MethodFlowSelectionTools', "Позиция: ({x:.1f}, {y:.1f})").format(x=frame.position[0], y=frame.position[1]),
            QCoreApplication.translate('MethodFlowSelectionTools', "Размер: ({w:.1f}, {h:.1f})").format(w=frame.size[0], h=frame.size[1]),
            QCoreApplication.translate('MethodFlowSelectionTools', "Цвет: {value}").format(value=frame.color),
        ]
        if str(frame.comment or "").strip():
            lines.append("")
            lines.append(QCoreApplication.translate('MethodFlowSelectionTools', "Комментарий:"))
            lines.append(str(frame.comment or ""))
        return "\n".join(lines)
