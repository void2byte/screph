from __future__ import annotations

from PySide6.QtWidgets import QMenu, QMessageBox

from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..recovery import GraphRepairSuggestion, apply_graph_repair
from .support import bind_methods


def _refresh_repair_actions(self, suggestions: list[GraphRepairSuggestion] | None = None) -> None:
    normalized = list(suggestions or [])
    self._repair_suggestions = normalized
    count = len(normalized)
    self.repair_btn.setEnabled(count > 0)
    self.repair_btn.setText(self.tr("Починить граф ({count})").format(count=count) if count > 0 else self.tr("Починить граф"))
    if not normalized:
        self.repair_btn.setToolTip(self.tr("Сейчас нет безопасных предложений по исправлению."))
        return
    tooltip_lines = [self.tr("Безопасные предложения по исправлению:")]
    for suggestion in normalized[:6]:
        tooltip_lines.append(self.tr("- [{severity}] {title}").format(severity=suggestion.severity, title=suggestion.title))
    if len(normalized) > 6:
        tooltip_lines.append(self.tr("- ... и ещё {count}").format(count=len(normalized) - 6))
    self.repair_btn.setToolTip("\n".join(tooltip_lines))


def _show_linear_export_status(self) -> None:
    conversion = self.export_graph_to_pipeline()
    lines = [
        self.tr("Проверка линейного экспорта"),
        self.tr("- совместимо: {value}").format(value=conversion.compatible),
        "",
    ]
    if conversion.issues:
        lines.append(self.tr("Проблемы:"))
        lines.extend(self.tr("- {issue}").format(issue=issue) for issue in conversion.issues)
        lines.append("")
    if conversion.warnings:
        lines.append(self.tr("Предупреждения:"))
        lines.extend(self.tr("- {warning}").format(warning=warning) for warning in conversion.warnings)
    self.summary.setPlainText("\n".join(lines).strip())


def show_linear_export_status(self) -> None:
    self._show_linear_export_status()


def _apply_repair_suggestion(self, suggestion: GraphRepairSuggestion | None) -> None:
    suggestion = suggestion or GraphRepairSuggestion("", "")
    result = apply_graph_repair(self._graph_spec, suggestion)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно починить граф"), result.message)
        return
    self._apply_node_layout_defaults_to_graph()
    self.graph_view.set_graph_spec(self._graph_spec)
    if result.selected_node_ids or result.selected_edge_ids:
        self.graph_view.select_items(
            node_ids=list(result.selected_node_ids or []),
            edge_ids=list(result.selected_edge_ids or []),
        )
    self._record_history(f"Repair graph ({suggestion.title})")
    self.set_status_message(result.message or self.tr("Граф исправлен"))
    self.refresh_view()
    self.changed.emit()


def _open_repair_menu(self) -> None:
    suggestions = list(self._repair_suggestions or [])
    if not suggestions:
        QMessageBox.information(
            self,
            self.tr("Починить граф"),
            self.tr("Сейчас нет безопасных предложений по исправлению."),
        )
        return
    menu = QMenu(self)
    menu.setToolTipsVisible(True)
    grouped = {"blocker": [], "warning": [], "note": []}
    for suggestion in suggestions:
        grouped.setdefault(str(suggestion.severity or "warning"), []).append(suggestion)
    action_map: dict[object, GraphRepairSuggestion] = {}
    for severity in ("blocker", "warning", "note"):
        entries = grouped.get(severity) or []
        if not entries:
            continue
        if action_map:
            menu.addSeparator()
        header = menu.addAction(
            {
                "blocker": self.tr("Блокер"),
                "warning": self.tr("Предупреждение"),
                "note": self.tr("Заметка"),
            }.get(severity, severity.capitalize())
        )
        header.setEnabled(False)
        for suggestion in entries:
            action = menu.addAction(str(suggestion.title or self.tr("Исправление")))
            action.setToolTip(str(suggestion.description or suggestion.title or self.tr("Исправление")))
            action_map[action] = suggestion
    chosen = menu.exec(self.repair_btn.mapToGlobal(self.repair_btn.rect().bottomLeft()))
    suggestion = action_map.get(chosen)
    if suggestion is not None:
        self._apply_repair_suggestion(suggestion)


def _on_auto_layout_clicked(self) -> None:
    self.graph_view.auto_layout()
    self._graph_spec = self.graph_view.get_graph_spec()
    self._record_history("Auto layout")
    self.set_status_message(self.tr("Автораскладка потока методов применена"))
    self.refresh_view()


def _on_graph_view_changed(self) -> None:
    self._graph_spec = self.graph_view.get_graph_spec()
    self.set_status_message(self.tr("Поток методов изменён"))
    self.refresh_view()
    self.changed.emit()


def _on_graph_view_selection_changed(self, _node_id: str) -> None:
    self._refresh_selected_node_details()
    self._refresh_pinned_actions()
    self._refresh_recommended_actions()
    selected_edges = self.graph_view.get_selected_edges()
    has_deletable_edge = any(
        not self._is_graph_node_locked(str(edge.source_node_id or ""))
        and not self._is_graph_node_locked(str(edge.target_node_id or ""))
        for edge in selected_edges
    )
    self.delete_node_btn.setEnabled(
        bool(
            any(not is_graph_node_locked(node) for node in self.graph_view.get_selected_nodes())
            or has_deletable_edge
            or any(not is_comment_frame_locked(frame) for frame in self.graph_view.get_selected_comment_frames())
        )
    )
    self._refresh_selection_menu()


def _on_graph_view_nodes_moved(self, node_ids) -> None:
    moved_ids = [str(item or "").strip() for item in (node_ids or []) if str(item or "").strip()]
    if not moved_ids:
        return
    self._graph_spec = self.graph_view.get_graph_spec()
    message = "Move selection" if len(moved_ids) > 1 else "Move node"
    self._record_history(message)
    self.set_status_message(self.tr("Выделение перемещено") if len(moved_ids) > 1 else self.tr("Узел перемещён"))


def _on_graph_view_nodes_resized(self, node_ids) -> None:
    resized_ids = [str(item or "").strip() for item in (node_ids or []) if str(item or "").strip()]
    if not resized_ids:
        return
    self._graph_spec = self.graph_view.get_graph_spec()
    changed_defaults = False
    for node_id in resized_ids:
        node = next((item for item in (self._graph_spec.nodes or []) if str(item.id or "") == node_id), None)
        if node is None:
            continue
        changed_defaults = self._remember_node_layout_size(node) or changed_defaults
    self._record_history("Resize selection" if len(resized_ids) > 1 else "Resize node")
    self.set_status_message(
        self.tr("Выделение изменено по размеру") if len(resized_ids) > 1 else self.tr("Узел изменён по размеру")
    )
    if changed_defaults:
        self._refresh_recommended_actions()
    self._refresh_selected_node_details()
    self._refresh_pinned_inspector()
    self.changed.emit()


def _on_graph_view_comment_frames_moved(self, frame_ids) -> None:
    moved_ids = [str(item or "").strip() for item in (frame_ids or []) if str(item or "").strip()]
    if not moved_ids:
        return
    self._graph_spec = self.graph_view.get_graph_spec()
    message = "Move groups/comments" if len(moved_ids) > 1 else "Move group/comment"
    self._record_history(message)
    self.set_status_message(
        self.tr("Группы/комментарии перемещены") if len(moved_ids) > 1 else self.tr("Группа/комментарий перемещён")
    )
    self._refresh_selected_node_details()
    self._refresh_pinned_inspector()


def _on_graph_view_comment_frames_resized(self, frame_ids) -> None:
    resized_ids = [str(item or "").strip() for item in (frame_ids or []) if str(item or "").strip()]
    if not resized_ids:
        return
    self._graph_spec = self.graph_view.get_graph_spec()
    message = "Resize groups/comments" if len(resized_ids) > 1 else "Resize group/comment"
    self._record_history(message)
    self.set_status_message(
        self.tr("Группы/комментарии изменены по размеру")
        if len(resized_ids) > 1
        else self.tr("Группа/комментарий изменён по размеру")
    )
    self._refresh_selected_node_details()
    self._refresh_pinned_inspector()


def _on_panel_result_ready(self, *args) -> None:
    del args
    self._schedule_runtime_ui_refresh()


EVENT_METHOD_NAMES = [
    "_refresh_repair_actions",
    "_show_linear_export_status",
    "show_linear_export_status",
    "_apply_repair_suggestion",
    "_open_repair_menu",
    "_on_auto_layout_clicked",
    "_on_graph_view_changed",
    "_on_graph_view_selection_changed",
    "_on_graph_view_nodes_moved",
    "_on_graph_view_nodes_resized",
    "_on_graph_view_comment_frames_moved",
    "_on_graph_view_comment_frames_resized",
    "_on_panel_result_ready",
]


def bind_event_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), EVENT_METHOD_NAMES)
