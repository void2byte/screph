from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt

from ..compiler import compile_graph_spec
from ..graph_runtime import analyze_method_flow_runtime
from ..graph_search import build_graph_search_matches
from ..history import MethodFlowHistoryRestoreError
from ..models import GraphSpec
from ..mutation_service import GraphIdentityPolicy
from ..comment_frames import get_comment_frames
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..validation import analyze_graph_spec
from ..validation_navigator import (
    build_validation_findings,
    count_validation_findings,
    find_next_validation_finding,
)


class MethodFlowNavigationMethods:
    """Methods composed explicitly into the method-flow host."""
    def _refresh_validation_navigator(self, validation) -> None:
        findings = build_validation_findings(validation)
        self._validation_findings = findings
        if self._validation_focus_key:
            still_exists = any(item.key == self._validation_focus_key for item in findings)
            if not still_exists:
                self._validation_focus_key = None
        blocker_count = count_validation_findings(findings, "blocker")
        warning_count = count_validation_findings(findings, "warning")
        note_count = count_validation_findings(findings, "note")
        self.validation_next_blocker_btn.setEnabled(blocker_count > 0)
        self.validation_next_warning_btn.setEnabled(warning_count > 0)
        self.validation_next_note_btn.setEnabled(note_count > 0)
        self.validation_next_blocker_btn.setText(
            QCoreApplication.translate('MethodFlowNavigationTools', "Следующий блокер ({count})").format(count=blocker_count)
            if blocker_count
            else QCoreApplication.translate('MethodFlowNavigationTools', "Следующий блокер")
        )
        self.validation_next_warning_btn.setText(
            QCoreApplication.translate('MethodFlowNavigationTools', "Следующее предупреждение ({count})").format(count=warning_count)
            if warning_count
            else QCoreApplication.translate('MethodFlowNavigationTools', "Следующее предупреждение")
        )
        self.validation_next_note_btn.setText(
            QCoreApplication.translate('MethodFlowNavigationTools', "Следующая заметка ({count})").format(count=note_count)
            if note_count
            else QCoreApplication.translate('MethodFlowNavigationTools', "Следующая заметка")
        )
        if not findings:
            self.validation_focus_label.setText(QCoreApplication.translate('MethodFlowNavigationTools', "Нет findings проверки"))
            self.validation_focus_details.setPlainText(
                QCoreApplication.translate('MethodFlowNavigationTools', "Нет findings проверки.\n\nТекущий граф не содержит блокеров, предупреждений или заметок в типизированном отчёте проверки.")
            )
            return
        current = next(
            (item for item in findings if str(item.key or "").strip() == str(self._validation_focus_key or "").strip()),
            None,
        )
        if current is None:
            self.validation_focus_label.setText(
                QCoreApplication.translate('MethodFlowNavigationTools', "Найденные элементы проверки: blocker={blockers}, warning={warnings}, note={notes}").format(
                    blockers=blocker_count,
                    warnings=warning_count,
                    notes=note_count,
                )
            )
            self.validation_focus_details.setPlainText(
                "\n".join(
                    [
                        QCoreApplication.translate('MethodFlowNavigationTools', "Навигатор проверки"),
                        QCoreApplication.translate('MethodFlowNavigationTools', "- блокер: {count}").format(count=blocker_count),
                        QCoreApplication.translate('MethodFlowNavigationTools', "- предупреждение: {count}").format(count=warning_count),
                        QCoreApplication.translate('MethodFlowNavigationTools', "- заметка: {count}").format(count=note_count),
                        "",
                        QCoreApplication.translate('MethodFlowNavigationTools', "Используйте кнопки выше, чтобы переходить между типизированными findings проверки."),
                    ]
                )
            )
            return
        self._apply_validation_finding_to_widgets(current)


    def _apply_validation_finding_to_widgets(self, finding) -> None:
        severity = str(finding.severity or "warning").strip().lower() or "warning"
        severity_title = {
            "blocker": QCoreApplication.translate('MethodFlowNavigationTools', "Блокер"),
            "warning": QCoreApplication.translate('MethodFlowNavigationTools', "Предупреждение"),
            "note": QCoreApplication.translate('MethodFlowNavigationTools', "Заметка"),
        }.get(severity, severity.capitalize())
        target_label = str(finding.title or QCoreApplication.translate('MethodFlowNavigationTools', "Граф")).strip() or QCoreApplication.translate('MethodFlowNavigationTools', "Граф")
        if str(finding.target_type or "") == "node" and str(finding.target_id or "").strip():
            self.validation_focus_label.setText(QCoreApplication.translate('MethodFlowNavigationTools', "{severity}: {title}").format(severity=severity_title, title=target_label))
        else:
            self.validation_focus_label.setText(QCoreApplication.translate('MethodFlowNavigationTools', "{severity}: finding уровня графа").format(severity=severity_title))
        lines = [
            QCoreApplication.translate('MethodFlowNavigationTools', "Фокус проверки"),
            QCoreApplication.translate('MethodFlowNavigationTools', "- severity: {severity}").format(severity=severity),
            QCoreApplication.translate('MethodFlowNavigationTools', "- target: {target}").format(target=target_label),
            QCoreApplication.translate('MethodFlowNavigationTools', "- target type: {type}").format(type=finding.target_type or QCoreApplication.translate('MethodFlowNavigationTools', "graph")),
        ]
        if str(finding.target_id or "").strip():
            lines.append(QCoreApplication.translate('MethodFlowNavigationTools', "- target id: {id}").format(id=finding.target_id))
        lines.extend(
            [
                "",
                QCoreApplication.translate('MethodFlowNavigationTools', "Сообщение:"),
                str(finding.message or "").strip() or QCoreApplication.translate('MethodFlowNavigationTools', "н/д"),
            ]
        )
        self.validation_focus_details.setPlainText("\n".join(lines).strip())


    def _jump_to_next_validation_finding(self, severity: str) -> None:
        finding = find_next_validation_finding(
            self._validation_findings,
            current_key=self._validation_focus_key,
            severity=severity,
        )
        normalized_severity = str(severity or "").strip().lower() or "warning"
        if finding is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowNavigationTools', "Нет более поздних findings типа {severity}").format(severity=normalized_severity))
            return
        self._validation_focus_key = str(finding.key or "").strip() or None
        if str(finding.target_type or "") == "node" and str(finding.target_id or "").strip():
            self.graph_view.select_node(str(finding.target_id or ""))
            self.inspectors_tabs.setCurrentIndex(0)
        else:
            self.graph_view.select_items()
        self._apply_validation_finding_to_widgets(finding)
        self.set_status_message(
            QCoreApplication.translate('MethodFlowNavigationTools', "Сфокусировано на {severity}: {title}").format(severity=normalized_severity, title=finding.title)
            if str(finding.title or "").strip()
            else QCoreApplication.translate('MethodFlowNavigationTools', "Сфокусировано: {severity}").format(severity=normalized_severity)
        )


    def _focus_graph_search_input(self) -> None:
        self.graph_search_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.graph_search_input.selectAll()


    def _refresh_graph_search(self, *, validation=None) -> None:
        query = str(self.graph_search_input.text() or "").strip()
        if validation is None:
            snapshot = getattr(self, "_analysis_snapshot", None)
            validation = snapshot.validation if snapshot is not None else analyze_graph_spec(self._graph_spec)
        snapshot = self._runtime_snapshot()
        matches = build_graph_search_matches(self._graph_spec, validation, snapshot, query)
        self._graph_search_matches = matches
        if not query:
            self._graph_search_index = None
            self.graph_search_prev_btn.setEnabled(False)
            self.graph_search_next_btn.setEnabled(False)
            self.graph_search_count_label.setText(QCoreApplication.translate('MethodFlowNavigationTools', "Поиск не выполнен"))
            self.graph_search_details.setPlainText(
                QCoreApplication.translate(
                    "MethodFlowNavigationTools",
                    "Graph Search\n\n"
                    "Use free text or filters like:\n"
                    "- kind:mask\n"
                    "- state:error\n"
                    "- severity:blocker\n"
                    "- warning:fallback\n"
                    "- role:control\n"
                    "- exec:point_prompt",
                )
            )
            return
        if not matches:
            self._graph_search_index = None
            self.graph_search_prev_btn.setEnabled(False)
            self.graph_search_next_btn.setEnabled(False)
            self.graph_search_count_label.setText(QCoreApplication.translate('MethodFlowNavigationTools', "0 совпадений"))
            self.graph_search_details.setPlainText(
                QCoreApplication.translate('MethodFlowNavigationTools', "Совпадений по графу не найдено для:\n{query}\n\n").format(query=query)
                + QCoreApplication.translate('MethodFlowNavigationTools', "Попробуйте свободный текст, фрагменты названия/типа или фильтры вроде `kind:mask` и `severity:warning`.")
            )
            return
        if self._graph_search_index is None or self._graph_search_index >= len(matches):
            self._graph_search_index = 0
        self.graph_search_prev_btn.setEnabled(len(matches) > 1)
        self.graph_search_next_btn.setEnabled(True)
        self._apply_graph_search_match_to_widgets(matches[self._graph_search_index])
        self.graph_search_count_label.setText(
            QCoreApplication.translate(
                "MethodFlowNavigationTools",
                "{current}/{total} matches",
            ).format(current=self._graph_search_index + 1, total=len(matches))
        )


    def _apply_graph_search_match_to_widgets(self, match) -> None:
        self.graph_search_details.setPlainText(
            "\n".join(
                [
                    QCoreApplication.translate("MethodFlowNavigationTools", "Graph Search Match"),
                    QCoreApplication.translate("MethodFlowNavigationTools", "- node: {title}").format(title=match.title),
                    QCoreApplication.translate("MethodFlowNavigationTools", "- type: {node_type}").format(node_type=match.node_type),
                    QCoreApplication.translate("MethodFlowNavigationTools", "- node id: {node_id}").format(node_id=match.node_id),
                    "",
                    QCoreApplication.translate("MethodFlowNavigationTools", "Reasons:"),
                    *[f"- {reason}" for reason in match.reasons],
                ]
            ).strip()
        )


    def _focus_graph_search_match(self, index: int) -> None:
        if not self._graph_search_matches:
            return
        normalized_index = max(0, min(int(index), len(self._graph_search_matches) - 1))
        self._graph_search_index = normalized_index
        match = self._graph_search_matches[normalized_index]
        self.graph_view.select_node(match.node_id)
        self.inspectors_tabs.setCurrentIndex(0)
        self._apply_graph_search_match_to_widgets(match)
        self.graph_search_count_label.setText(
            QCoreApplication.translate('MethodFlowNavigationTools', "{current}/{total} совпадений").format(
                current=normalized_index + 1,
                total=len(self._graph_search_matches),
            )
        )
        self.set_status_message(QCoreApplication.translate('MethodFlowNavigationTools', "Поиск по графу сфокусирован на {title}").format(title=match.title))


    def _focus_next_graph_search_match(self) -> None:
        if not self._graph_search_matches:
            self.set_status_message(QCoreApplication.translate('MethodFlowNavigationTools', "Совпадений по графу не найдено"))
            return
        if self._graph_search_index is None:
            self._focus_graph_search_match(0)
            return
        self._focus_graph_search_match((self._graph_search_index + 1) % len(self._graph_search_matches))


    def _focus_previous_graph_search_match(self) -> None:
        if not self._graph_search_matches:
            self.set_status_message(QCoreApplication.translate('MethodFlowNavigationTools', "Совпадений по графу не найдено"))
            return
        if self._graph_search_index is None:
            self._focus_graph_search_match(len(self._graph_search_matches) - 1)
            return
        self._focus_graph_search_match((self._graph_search_index - 1) % len(self._graph_search_matches))


    def _on_graph_search_changed(self, _text: str) -> None:
        self._graph_search_index = None
        snapshot = getattr(self, "_analysis_snapshot", None)
        self._refresh_graph_search(
            validation=snapshot.validation if snapshot is not None else None
        )


    def _apply_history_snapshot(
        self,
        spec: GraphSpec | None,
        *,
        status_message: str,
        publish: bool = True,
    ):
        if spec is None:
            return None
        self._commit_graph_candidate(
            spec,
            base_spec=self._graph_spec,
            message=status_message,
            origin="history",
            operation=str(status_message or "restore_history").strip().lower(),
            identity_policy=GraphIdentityPolicy.ALLOW_REPLACEMENT,
            record_history=False,
            reset_history=False,
        )
        self.set_status_message(status_message)
        self.refresh_view()
        if publish:
            self.changed.emit()
        return self.get_graph_spec()


    def _restore_history_entry(self, entry_id: str, *, status_message: str):
        failure = getattr(self, "_history_restore_failure", None)
        if failure is not None:
            raise failure
        target = self._history.target(entry_id)
        if target is None:
            return None
        old_id = self._history.current_entry_id()
        old_spec = self.get_graph_spec()
        checkpoint = self._history.checkpoint()
        try:
            applied = self._apply_history_snapshot(
                target.spec,
                status_message=status_message,
                publish=False,
            )
            self._history.activate(
                target.entry_id,
                expected_current_entry_id=old_id,
            )
            self._history.synchronize_current_snapshot(applied)
            self.changed.emit()
            return applied
        except Exception as error:
            rollback_errors = []
            try:
                self._history.restore_checkpoint(checkpoint)
            except Exception as rollback_error:
                rollback_errors.append(rollback_error)
            try:
                self._apply_history_snapshot(
                    old_spec,
                    status_message="History rollback",
                    publish=False,
                )
            except Exception as rollback_error:
                rollback_errors.append(rollback_error)
            if rollback_errors:
                detail = "; ".join(str(item) for item in rollback_errors)
                self._history_restore_failure = MethodFlowHistoryRestoreError(
                    f"Graph history restore failed: {error}; rollback failed: {detail}"
                )
                raise self._history_restore_failure from error
            raise


    def _refresh_state_label(self, *, validation=None, plan=None, runtime=None) -> None:
        snapshot = getattr(self, "_analysis_snapshot", None)
        if validation is None:
            validation = snapshot.validation if snapshot is not None else analyze_graph_spec(self._graph_spec)
        if plan is None:
            plan = snapshot.plan if snapshot is not None else compile_graph_spec(self._graph_spec)
        if runtime is None:
            runtime = snapshot.runtime if snapshot is not None else analyze_method_flow_runtime(self._graph_spec)
        locked_nodes = sum(1 for node in (self._graph_spec.nodes or []) if is_graph_node_locked(node))
        locked_frames = sum(1 for frame in get_comment_frames(self._graph_spec) if is_comment_frame_locked(frame))
        chunks = [
            QCoreApplication.translate('MethodFlowNavigationTools', "узлы={count}").format(count=len(self._graph_spec.nodes or [])),
            QCoreApplication.translate('MethodFlowNavigationTools', "связи={count}").format(count=len(self._graph_spec.edges or [])),
            QCoreApplication.translate('MethodFlowNavigationTools', "группы={count}").format(count=len(get_comment_frames(self._graph_spec))),
            QCoreApplication.translate('MethodFlowNavigationTools', "в порядке") if validation.compatible else QCoreApplication.translate('MethodFlowNavigationTools', "есть проблемы"),
        ]
        is_temporal = self._graph_spec.execution_family == "temporal"
        if is_temporal:
            chunks.append(
                QCoreApplication.translate("MethodFlowNavigationTools", "temporal/video runtime")
            )
        if locked_nodes or locked_frames:
            chunks.append(QCoreApplication.translate('MethodFlowNavigationTools', "заблокировано={count}").format(count=locked_nodes + locked_frames))
        if not is_temporal and runtime.executable:
            chunks.append(QCoreApplication.translate('MethodFlowNavigationTools', "готов к runtime"))
        elif not is_temporal and runtime.requires_point_prompt:
            chunks.append(QCoreApplication.translate('MethodFlowNavigationTools', "ожидает point-prompt"))
        if not is_temporal and plan.linear_pipeline_exportable:
            chunks.append(QCoreApplication.translate('MethodFlowNavigationTools', "экспортируем в линейный"))
        elif is_temporal:
            chunks.append(
                QCoreApplication.translate(
                    "MethodFlowNavigationTools", "линейный экспорт недоступен"
                )
            )
        if self._status_message:
            chunks.append(self._status_message)
        status_text = " | ".join(chunks)
        self.state_label.setText(status_text)
        self.state_label.setAccessibleName(status_text)
        canvas_status = getattr(self, "canvas_status_label", None)
        if canvas_status is not None:
            selected_count = sum(1 for item in validation.node_reports.values() if item.in_execution)
            unused_count = sum(1 for item in validation.node_reports.values() if not item.in_execution)
            readiness = self.tr("Выбранные выходы готовы") if runtime.executable else self.tr("Исправьте ошибки выбранных выходов")
            if is_temporal:
                readiness = self.tr("Видеопоток")
            elif not any(
                str(getattr(node.role, "value", node.role)) == "method"
                and node.enabled and node.id in validation.node_reports
                and validation.node_reports[node.id].in_execution
                for node in self._graph_spec.nodes
            ):
                readiness = QCoreApplication.translate("MethodFlowNavigationMethods", "Подключите шаг к результату")
            elif runtime.requires_point_prompt and not runtime.executable:
                readiness = self.tr("Укажите точку на изображении")
            canvas_status.setText(self.tr("{state} · В цепочке: {active} · Вне выходов: {unused}").format(
                state=readiness, active=selected_count, unused=unused_count,
            ))
            canvas_status.setToolTip(status_text)
            canvas_status.setAccessibleName(canvas_status.text())
