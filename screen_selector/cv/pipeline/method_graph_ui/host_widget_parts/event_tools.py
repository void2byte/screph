from __future__ import annotations

from ui_common import notifications

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMenu

from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..mutation_service import GraphIdentityPolicy, clone_graph_spec
from ..recovery import GraphRepairSuggestion, apply_graph_repair
from ..text_formatting import plain_tooltip_html


class MethodFlowEventMethods:
    """Methods composed explicitly into the method-flow host."""
    def _refresh_repair_actions(self, suggestions: list[GraphRepairSuggestion] | None = None) -> None:
        normalized = list(suggestions or [])
        self._repair_suggestions = normalized
        count = len(normalized)
        self.repair_btn.setEnabled(count > 0)
        self.repair_btn.setText(QCoreApplication.translate('MethodFlowEventTools', "Починить граф ({count})").format(count=count) if count > 0 else QCoreApplication.translate('MethodFlowEventTools', "Починить граф"))
        if not normalized:
            self.repair_btn.setToolTip(
                plain_tooltip_html(QCoreApplication.translate('MethodFlowEventTools', "Сейчас нет безопасных предложений по исправлению."))
            )
            return
        tooltip_lines = [QCoreApplication.translate('MethodFlowEventTools', "Безопасные предложения по исправлению:")]
        for suggestion in normalized[:6]:
            tooltip_lines.append(QCoreApplication.translate('MethodFlowEventTools', "- [{severity}] {title}").format(severity=suggestion.severity, title=suggestion.title))
        if len(normalized) > 6:
            tooltip_lines.append(QCoreApplication.translate('MethodFlowEventTools', "- ... и ещё {count}").format(count=len(normalized) - 6))
        self.repair_btn.setToolTip(plain_tooltip_html("\n".join(tooltip_lines)))


    def _show_linear_export_status(self) -> None:
        conversion = self.export_graph_to_pipeline()
        category = str(
            getattr(getattr(conversion, "category", ""), "value", "")
            or getattr(conversion, "category", "")
            or "unknown"
        )
        lines = [
            QCoreApplication.translate('MethodFlowEventTools', "Проверка линейного экспорта"),
            QCoreApplication.translate('MethodFlowEventTools', "- категория: {value}").format(value=category),
            QCoreApplication.translate('MethodFlowEventTools', "- совместимо: {value}").format(value=conversion.compatible),
            QCoreApplication.translate('MethodFlowEventTools', "- требуется подтверждение: {value}").format(
                value=bool(getattr(conversion, "requires_confirmation", False))
            ),
            "",
        ]
        diagnostics = tuple(getattr(conversion, "diagnostics", ()) or ())
        if diagnostics:
            lines.append(QCoreApplication.translate('MethodFlowEventTools', "Диагностика:"))
            for diagnostic in diagnostics:
                lines.append(
                    QCoreApplication.translate('MethodFlowEventTools', "- [{severity}] {code}: {message}").format(
                        severity=str(getattr(diagnostic, "severity", "") or ""),
                        code=str(getattr(diagnostic, "code", "") or ""),
                        message=str(getattr(diagnostic, "message", "") or ""),
                    )
                )
                action = str(
                    getattr(diagnostic, "recommended_action", "") or ""
                ).strip()
                if action:
                    lines.append(
                        QCoreApplication.translate('MethodFlowEventTools', "  действие: {action}").format(action=action)
                    )
        recommended_action = str(
            getattr(conversion, "recommended_action", "") or ""
        ).strip()
        if recommended_action:
            lines.extend(
                [
                    "",
                    QCoreApplication.translate('MethodFlowEventTools', "Рекомендуемое действие:"),
                    QCoreApplication.translate('MethodFlowEventTools', "- {action}").format(action=recommended_action),
                ]
            )
        self.summary.setPlainText("\n".join(lines).strip())


    def show_linear_export_status(self) -> None:
        self._show_linear_export_status()


    def _apply_repair_suggestion(self, suggestion: GraphRepairSuggestion | None) -> None:
        suggestion = suggestion or GraphRepairSuggestion("", "")
        candidate = clone_graph_spec(self._committed_graph_spec)
        result = apply_graph_repair(candidate, suggestion)
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowEventTools', "Невозможно починить граф"), result.message)
            return
        self._apply_node_layout_defaults_to_graph(candidate)
        self._commit_graph_candidate(
            candidate,
            base_spec=self._committed_graph_spec,
            message=f"Repair graph ({suggestion.title})",
            origin="ui",
            operation=f"repair:{suggestion.kind or suggestion.repair_id}",
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
        )
        if result.selected_node_ids or result.selected_edge_ids:
            self.graph_view.select_items(
                node_ids=list(result.selected_node_ids or []),
                edge_ids=list(result.selected_edge_ids or []),
            )
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowEventTools', "Граф исправлен"))
        self.refresh_view()
        self.changed.emit()


    def _open_repair_menu(self) -> None:
        suggestions = list(self._repair_suggestions or [])
        if not suggestions:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowEventTools', "Починить граф"),
                QCoreApplication.translate('MethodFlowEventTools', "Сейчас нет безопасных предложений по исправлению."),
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
                    "blocker": QCoreApplication.translate('MethodFlowEventTools', "Блокер"),
                    "warning": QCoreApplication.translate('MethodFlowEventTools', "Предупреждение"),
                    "note": QCoreApplication.translate('MethodFlowEventTools', "Заметка"),
                }.get(severity, severity.capitalize())
            )
            header.setEnabled(False)
            for suggestion in entries:
                action = menu.addAction(str(suggestion.title or QCoreApplication.translate('MethodFlowEventTools', "Исправление")))
                action.setToolTip(
                    plain_tooltip_html(
                        str(suggestion.description or suggestion.title or QCoreApplication.translate('MethodFlowEventTools', "Исправление"))
                    )
                )
                action_map[action] = suggestion
        chosen = menu.exec(self.repair_btn.mapToGlobal(self.repair_btn.rect().bottomLeft()))
        suggestion = action_map.get(chosen)
        if suggestion is not None:
            self._apply_repair_suggestion(suggestion)


    def _on_auto_layout_clicked(self) -> None:
        self.graph_view.auto_layout()
        self._graph_spec = self.graph_view.get_graph_spec()
        if not self._record_history("Auto layout"):
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowEventTools', "Автораскладка графа обработки применена"))
        self.refresh_view()
        self.layoutChanged.emit()


    def _on_graph_view_changed(self) -> None:
        # `changed` is a view-working-copy notification. Observable host state is
        # published only by the corresponding *Committed handler after the
        # mutation service has advanced revisions and history.
        self._graph_spec = self.graph_view.get_graph_spec()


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


    def _on_graph_view_nodes_moved(self, node_ids) -> None:
        moved_ids = [str(item or "").strip() for item in (node_ids or []) if str(item or "").strip()]
        if not moved_ids:
            return
        self._graph_spec = self.graph_view.get_graph_spec()
        message = "Move selection" if len(moved_ids) > 1 else "Move node"
        if not self._record_history(message):
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowEventTools', "Выделение перемещено") if len(moved_ids) > 1 else QCoreApplication.translate('MethodFlowEventTools', "Узел перемещён"))
        self.refresh_view()
        self.layoutChanged.emit()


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
        if not self._record_history(
            "Resize selection" if len(resized_ids) > 1 else "Resize node"
        ):
            return
        self.set_status_message(
            QCoreApplication.translate('MethodFlowEventTools', "Выделение изменено по размеру") if len(resized_ids) > 1 else QCoreApplication.translate('MethodFlowEventTools', "Узел изменён по размеру")
        )
        if changed_defaults:
            self._refresh_recommended_actions()
        self.refresh_view()
        self.layoutChanged.emit()


    def _on_graph_view_comment_frames_moved(self, frame_ids) -> None:
        moved_ids = [str(item or "").strip() for item in (frame_ids or []) if str(item or "").strip()]
        if not moved_ids:
            return
        self._graph_spec = self.graph_view.get_graph_spec()
        message = "Move groups/comments" if len(moved_ids) > 1 else "Move group/comment"
        if not self._record_history(message):
            return
        self.set_status_message(
            QCoreApplication.translate('MethodFlowEventTools', "Группы/комментарии перемещены") if len(moved_ids) > 1 else QCoreApplication.translate('MethodFlowEventTools', "Группа/комментарий перемещён")
        )
        self.refresh_view()
        self.layoutChanged.emit()


    def _on_graph_view_comment_frames_resized(self, frame_ids) -> None:
        resized_ids = [str(item or "").strip() for item in (frame_ids or []) if str(item or "").strip()]
        if not resized_ids:
            return
        self._graph_spec = self.graph_view.get_graph_spec()
        message = "Resize groups/comments" if len(resized_ids) > 1 else "Resize group/comment"
        if not self._record_history(message):
            return
        self.set_status_message(
            QCoreApplication.translate('MethodFlowEventTools', "Группы/комментарии изменены по размеру")
            if len(resized_ids) > 1
            else QCoreApplication.translate('MethodFlowEventTools', "Группа/комментарий изменён по размеру")
        )
        self.refresh_view()
        self.layoutChanged.emit()


    def _on_panel_result_ready(self, *args) -> None:
        del args
        self._schedule_runtime_ui_refresh()
