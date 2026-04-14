from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from ..adapter_suggestions import GraphAdapterCandidate, suggest_connection_adapter_candidates
from ..connection_impact import (
    GraphConnectionImpact,
    preview_graph_connection_impact,
    preview_graph_reconnect_impact,
)
from ..edit_ops import (
    add_graph_node,
    connect_graph_nodes,
    disconnect_graph_edge,
    reconnect_graph_edge,
)
from ..models import deserialize_graph_spec, serialize_graph_spec
from ..quick_add_dialog import QuickAddNodeDialog
from ..validation import analyze_graph_spec
from .support import bind_methods


def _connection_success_message(
    self,
    base_message: str,
    impact: GraphConnectionImpact | None,
) -> str:
    message = str(base_message or self.tr("Связь обновлена")).strip() or self.tr("Связь обновлена")
    if impact is None or not impact.has_semantic_changes:
        return message
    if impact.warnings:
        return self.tr("{message}. Добавлены семантические предупреждения.").format(message=message)
    if impact.notes:
        return self.tr("{message}. Добавлены семантические заметки.").format(message=message)
    return message


def _confirm_connection_impact(
    self,
    impact: GraphConnectionImpact,
    *,
    action_label: str,
    title: str,
    source_node_id: str = "",
    source_port_key: str = "",
    target_node_id: str = "",
    target_port_key: str = "",
) -> bool:
    if not impact.ok:
        QMessageBox.warning(
            self,
            self.tr(title),
            str(impact.message or self.tr("Не удалось предварительно показать запрошенную связь.")),
        )
        return False
    if not impact.has_semantic_changes:
        return True

    adapter_candidates = self._suggest_connection_adapters(
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )

    detail_lines: list[str] = []
    if impact.warnings:
        detail_lines.append(self.tr("Предупреждения:"))
        detail_lines.extend(self.tr("- {item}").format(item=item) for item in impact.warnings)
    if impact.notes:
        if detail_lines:
            detail_lines.append("")
        detail_lines.append(self.tr("Заметки:"))
        detail_lines.extend(self.tr("- {item}").format(item=item) for item in impact.notes)

    summary_bits: list[str] = []
    if impact.warnings:
        summary_bits.append(self.tr("{count} предупреждений").format(count=len(impact.warnings)))
    if impact.notes:
        summary_bits.append(self.tr("{count} заметок").format(count=len(impact.notes)))
    if impact.affected_node_ids:
        summary_bits.append(self.tr("{count} затронутых узлов").format(count=len(impact.affected_node_ids)))

    box = QMessageBox(self)
    box.setIcon(
        QMessageBox.Icon.Warning if impact.warnings else QMessageBox.Icon.Information
    )
    box.setWindowTitle(self.tr(title))
    box.setText(
        self.tr(
            "{action_label} совместимо по типу, но это создаёт результаты семантической проверки."
        ).format(action_label=action_label)
    )
    informative = ", ".join(summary_bits) if summary_bits else self.tr("Обнаружены новые семантические findings.")
    box.setInformativeText(
        self.tr("{informative} Продолжить создание связи?").format(informative=informative)
    )
    if detail_lines:
        box.setDetailedText("\n".join(detail_lines))
    box.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
    )
    box.setDefaultButton(QMessageBox.StandardButton.Yes)
    adapter_button = None
    if adapter_candidates:
        adapter_button = box.addButton(
            self.tr("Вставить предложенный адаптер..."),
            QMessageBox.ButtonRole.ActionRole,
        )
    box.exec()
    clicked = box.clickedButton()
    if adapter_button is not None and clicked is adapter_button:
        candidate = self._pick_connection_adapter_candidate(adapter_candidates)
        if candidate is not None:
            self._insert_adapter_candidate(candidate)
        else:
            self.set_status_message(self.tr("Вставка адаптера отменена"))
        return False
    accepted = box.standardButton(clicked) == QMessageBox.StandardButton.Yes
    if not accepted:
        self.set_status_message(self.tr("Создание связи отменено после семантического предпросмотра"))
    return accepted


def _preview_connection_drag_impact(
    self,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
    *,
    edge_id: str = "",
    reconnect: bool = False,
) -> GraphConnectionImpact | None:
    cache_key = (
        "reconnect" if reconnect else "connect",
        str(edge_id or "").strip(),
        str(source_node_id or "").strip(),
        str(source_port_key or "").strip(),
        str(target_node_id or "").strip(),
        str(target_port_key or "").strip(),
    )
    cached = self._connection_impact_cache.get(cache_key)
    if cached is not None:
        return cached
    if reconnect and not str(edge_id or "").strip():
        return None
    if reconnect:
        impact = preview_graph_reconnect_impact(
            self._graph_spec,
            str(edge_id or "").strip(),
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
    else:
        impact = preview_graph_connection_impact(
            self._graph_spec,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
    self._connection_impact_cache[cache_key] = impact
    return impact


def _suggest_connection_adapters(
    self,
    *,
    target_node_id: str,
    target_port_key: str,
) -> list[GraphAdapterCandidate]:
    return suggest_connection_adapter_candidates(
        self._graph_spec,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )


def _suggested_fix_candidates_for_node(self, node_id: str) -> list[GraphAdapterCandidate]:
    normalized_node_id = str(node_id or "").strip()
    if not normalized_node_id:
        return []
    node = self._find_node_by_id(normalized_node_id)
    if node is None:
        return []
    validation = self._last_validation_report or analyze_graph_spec(self._graph_spec)
    node_report = dict(getattr(validation, "node_reports", {}) or {}).get(normalized_node_id)
    stale_inputs = {
        str(item or "").strip()
        for item in (getattr(node_report, "stale_inputs", set()) or set())
        if str(item or "").strip()
    }
    if not stale_inputs:
        return []
    dedupe: dict[tuple[str, str, str, str, str], GraphAdapterCandidate] = {}
    for port in (getattr(node, "inputs", ()) or ()):
        port_key = str(getattr(port, "key", "") or "").strip()
        port_kind = str(getattr(port, "kind", "") or "").strip()
        if not port_key or port_kind not in stale_inputs:
            continue
        for candidate in self._suggest_connection_adapters(
            target_node_id=normalized_node_id,
            target_port_key=port_key,
        ):
            dedupe_key = (
                candidate.node_type,
                candidate.source_node_id,
                candidate.source_port_key,
                candidate.target_node_id,
                candidate.target_port_key,
            )
            dedupe[dedupe_key] = candidate
    return list(dedupe.values())


def _pick_connection_adapter_candidate(
    self,
    candidates: list[GraphAdapterCandidate],
) -> GraphAdapterCandidate | None:
    normalized = [item for item in (candidates or []) if isinstance(item, GraphAdapterCandidate)]
    if not normalized:
        return None
    if len(normalized) == 1:
        return normalized[0]

    entries = []
    candidate_map: dict[str, GraphAdapterCandidate] = {}
    for index, candidate in enumerate(normalized, start=1):
        key = f"{candidate.node_type}#{index}"
        candidate_map[key] = candidate
        entries.append(
            (
                key,
                SimpleNamespace(
                    title=f"{candidate.title} ({candidate.source_kind} -> {candidate.output_kind})",
                    category="adapter suggestion",
                    runtime_note=str(candidate.reason or "").strip()
                    or f"Use {candidate.title} before {candidate.target_port_key}.",
                ),
            )
        )
    dialog = QuickAddNodeDialog(
        entries,
        title="Insert Suggested Adapter",
        parent=self,
    )
    if dialog.exec() != dialog.DialogCode.Accepted:
        return None
    selected = candidate_map.get(dialog.selected_node_type())
    return selected


def _insert_adapter_candidate(self, candidate: GraphAdapterCandidate) -> bool:
    target_node = self._find_node_by_id(candidate.target_node_id)
    source_node = self._find_node_by_id(candidate.source_node_id)
    if target_node is None or source_node is None:
        QMessageBox.warning(
            self,
            self.tr("Невозможно вставить адаптер"),
            self.tr("У предложения адаптера больше нет валидных исходного или целевого узла."),
        )
        return False

    snapshot = deserialize_graph_spec(serialize_graph_spec(self._graph_spec))
    position = (
        (float(source_node.position[0]) + float(target_node.position[0])) * 0.5,
        (float(source_node.position[1]) + float(target_node.position[1])) * 0.5,
    )
    add_result = add_graph_node(
        self._graph_spec,
        candidate.node_type,
        position=position,
    )
    if not add_result.ok or add_result.node is None:
        QMessageBox.warning(
            self,
            self.tr("Невозможно вставить адаптер"),
            add_result.message or self.tr("Не удалось добавить предложенный узел-адаптер."),
        )
        self._graph_spec = snapshot
        return False

    adapter_node = add_result.node
    first_connect = connect_graph_nodes(
        self._graph_spec,
        source_node_id=candidate.source_node_id,
        source_port_key=candidate.source_port_key,
        target_node_id=adapter_node.id,
        target_port_key=candidate.input_port_key,
    )
    if not first_connect.ok:
        self._graph_spec = snapshot
        QMessageBox.warning(
            self,
            self.tr("Невозможно вставить адаптер"),
            first_connect.message or self.tr("Не удалось подключить предложенный адаптер по входу."),
        )
        return False

    second_connect = connect_graph_nodes(
        self._graph_spec,
        source_node_id=adapter_node.id,
        source_port_key=candidate.output_port_key,
        target_node_id=candidate.target_node_id,
        target_port_key=candidate.target_port_key,
    )
    if not second_connect.ok:
        self._graph_spec = snapshot
        QMessageBox.warning(
            self,
            self.tr("Невозможно вставить адаптер"),
            second_connect.message or self.tr("Не удалось подключить предложенный адаптер к целевому узлу."),
        )
        return False

    self._apply_node_layout_defaults_to_graph()
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(adapter_node.id)
    self._record_recent_node_type(candidate.node_type)
    self._record_history("Insert adapter node")
    self.set_status_message(self.tr("Вставлен адаптер: {title}").format(title=candidate.title))
    self.refresh_view()
    self.changed.emit()
    return True


def _apply_selected_node_suggested_fix(self) -> None:
    node = self.graph_view.get_selected_node()
    if node is None:
        QMessageBox.information(
            self,
            self.tr("Применить предложенное исправление"),
            self.tr("Сначала выберите один узел с семантическими предупреждениями."),
        )
        return
    self._apply_suggested_fix_for_node(str(node.id or ""))


def _apply_suggested_fix_for_node(
    self,
    node_id: str,
    *,
    show_missing_message: bool = True,
) -> bool:
    normalized_node_id = str(node_id or "").strip()
    if not normalized_node_id:
        return False
    candidates = self._suggested_fix_candidates_for_node(normalized_node_id)
    if not candidates:
        if show_missing_message:
            QMessageBox.information(
                self,
                self.tr("Применить предложенное исправление"),
                self.tr("Для выбранного узла сейчас нет типизированных исправлений-адаптеров."),
            )
        return False
    candidate = self._pick_connection_adapter_candidate(candidates)
    if candidate is None:
        self.set_status_message(self.tr("Предложенное исправление отменено"))
        return False
    return self._insert_adapter_candidate(candidate)


def _on_graph_view_connection_requested(
    self,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> None:
    if self._is_graph_node_locked(source_node_id) or self._is_graph_node_locked(target_node_id):
        self.set_status_message(self.tr("Заблокированные узлы нельзя переподключать"))
        return
    impact = preview_graph_connection_impact(
        self._graph_spec,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not self._confirm_connection_impact(
        impact,
        action_label=self.tr("Эта связь"),
        title="Confirm Connection",
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    ):
        return
    result = connect_graph_nodes(
        self._graph_spec,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно соединить узлы"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    if result.edge is not None:
        self.graph_view.select_edge(result.edge.id)
    self._record_history("Connect nodes")
    self.set_status_message(
        self._connection_success_message(
            result.message or self.tr("Узлы потока методов соединены"),
            impact,
        )
    )
    self.refresh_view()
    self.changed.emit()


def _on_graph_view_connection_detach_requested(self, edge_id: str) -> None:
    edge = self._find_edge_by_id(edge_id)
    if edge is not None and (
        self._is_graph_node_locked(str(edge.source_node_id or ""))
        or self._is_graph_node_locked(str(edge.target_node_id or ""))
    ):
        self.set_status_message(self.tr("Заблокированные узлы нельзя переподключать"))
        return
    result = disconnect_graph_edge(self._graph_spec, edge_id)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно разъединить"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self._record_history("Delete connection")
    self.set_status_message(result.message or self.tr("Связь потока методов удалена"))
    self.refresh_view()
    self.changed.emit()


def _on_graph_view_connection_reconnect_requested(
    self,
    edge_id: str,
    source_node_id: str,
    source_port_key: str,
    target_node_id: str,
    target_port_key: str,
) -> None:
    edge = self._find_edge_by_id(edge_id)
    if self._is_graph_node_locked(source_node_id) or self._is_graph_node_locked(target_node_id) or (
        edge is not None
        and (
            self._is_graph_node_locked(str(edge.source_node_id or ""))
            or self._is_graph_node_locked(str(edge.target_node_id or ""))
        )
    ):
        self.set_status_message(self.tr("Заблокированные узлы нельзя переподключать"))
        return
    impact = preview_graph_reconnect_impact(
        self._graph_spec,
        edge_id,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not self._confirm_connection_impact(
        impact,
        action_label=self.tr("Это переподключение"),
        title="Confirm Rewire",
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    ):
        return
    result = reconnect_graph_edge(
        self._graph_spec,
        edge_id,
        source_node_id=source_node_id,
        source_port_key=source_port_key,
        target_node_id=target_node_id,
        target_port_key=target_port_key,
    )
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно переподключить"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    if result.edge is not None:
        self.graph_view.select_edge(result.edge.id)
    self._record_history("Rewire connection")
    self.set_status_message(
        self._connection_success_message(
            result.message or self.tr("Связь потока методов переподключена"),
            impact,
        )
    )
    self.refresh_view()
    self.changed.emit()


CONNECTION_METHOD_NAMES = [
    "_connection_success_message",
    "_confirm_connection_impact",
    "_preview_connection_drag_impact",
    "_suggest_connection_adapters",
    "_suggested_fix_candidates_for_node",
    "_pick_connection_adapter_candidate",
    "_insert_adapter_candidate",
    "_apply_selected_node_suggested_fix",
    "_apply_suggested_fix_for_node",
    "_on_graph_view_connection_requested",
    "_on_graph_view_connection_detach_requested",
    "_on_graph_view_connection_reconnect_requested",
]


def bind_connection_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), CONNECTION_METHOD_NAMES)
