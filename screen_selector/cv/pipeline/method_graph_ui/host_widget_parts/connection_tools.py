from __future__ import annotations

from ui_common import notifications

from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox, QMessageBox

from ...settings_access import (
    load_pipeline_setting_for_panel,
    save_pipeline_setting_for_panel,
)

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
from ..extract_contours_contract import (
    EXTRACT_CONTOURS_IMAGE_MODE,
    EXTRACT_CONTOURS_MASK_MODE,
    extract_contours_input_mode,
    is_extract_contours_node,
)
from ..lock_state import is_graph_node_locked
from ..mutation_service import (
    GraphIdentityPolicy,
    GraphMutationRejected,
    clone_graph_spec,
)
from ..quick_add_dialog import QuickAddNodeDialog
from ..persistence import METHOD_FLOW_EXTRACT_CONTOURS_IMAGE_WARNING_SUPPRESSED_KEY
from ..validation import analyze_graph_spec


class MethodFlowConnectionMethods:
    """Methods composed explicitly into the method-flow host."""
    def _connection_success_message(
        self,
        base_message: str,
        impact: GraphConnectionImpact | None,
    ) -> str:
        message = str(base_message or QCoreApplication.translate('MethodFlowConnectionTools', "Связь обновлена")).strip() or QCoreApplication.translate('MethodFlowConnectionTools', "Связь обновлена")
        if impact is None or not impact.has_semantic_changes:
            return message
        if impact.warnings:
            return QCoreApplication.translate('MethodFlowConnectionTools', "{message}. Добавлены семантические предупреждения.").format(message=message)
        if impact.notes:
            return QCoreApplication.translate('MethodFlowConnectionTools', "{message}. Добавлены семантические заметки.").format(message=message)
        return message


    def _confirm_extract_contours_image_mode(
        self,
        spec,
        *,
        target_node_id: str,
        target_port_key: str,
    ) -> bool:
        if str(target_port_key or "").strip() != EXTRACT_CONTOURS_IMAGE_MODE:
            return True
        target_node = next(
            (
                node
                for node in tuple(getattr(spec, "nodes", ()) or ())
                if str(getattr(node, "id", "") or "").strip()
                == str(target_node_id or "").strip()
            ),
            None,
        )
        if not is_extract_contours_node(target_node):
            return True
        current_mode = extract_contours_input_mode(spec, str(target_node_id or ""))
        if current_mode == EXTRACT_CONTOURS_IMAGE_MODE:
            return True

        panel = getattr(self, "_panel", None)
        suppressed = bool(
            load_pipeline_setting_for_panel(
                panel,
                key=METHOD_FLOW_EXTRACT_CONTOURS_IMAGE_WARNING_SUPPRESSED_KEY,
                default=False,
                expected_type=bool,
                context="ExtractContoursImageModeWarning",
            )
        )
        if suppressed:
            return True

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(
            QCoreApplication.translate(
                "MethodFlowConnectionTools",
                "Расширенный режим контуров",
            )
        )
        box.setText(
            QCoreApplication.translate(
                "MethodFlowConnectionTools",
                "К блоку Contours подключается исходное изображение.",
            )
        )
        informative_text = QCoreApplication.translate(
            "MethodFlowConnectionTools",
            "Будет включён расширенный режим: изображение сначала переводится "
            "в градации серого, затем применяются Blur и Canny, и только после "
            "этого извлекаются контуры. Результат зависит от порогов Canny, "
            "размытия и общих фильтров контуров. Это не эквивалентно передаче "
            "готовой бинарной маски.",
        )
        if current_mode == EXTRACT_CONTOURS_MASK_MODE:
            informative_text += " " + QCoreApplication.translate(
                "MethodFlowConnectionTools",
                "Текущая связь со входом mask будет заменена.",
            )
        box.setInformativeText(informative_text)
        dont_show_again = QCheckBox(
            QCoreApplication.translate(
                "MethodFlowConnectionTools",
                "Больше не показывать",
            ),
            box,
        )
        box.setCheckBox(dont_show_again)
        enable_button = box.addButton(
            QCoreApplication.translate(
                "MethodFlowConnectionTools",
                "Включить расширенный режим",
            ),
            QMessageBox.ButtonRole.AcceptRole,
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not enable_button:
            self.set_status_message(
                QCoreApplication.translate(
                    "MethodFlowConnectionTools",
                    "Подключение изображения к Contours отменено",
                )
            )
            return False

        if dont_show_again.isChecked():
            save_pipeline_setting_for_panel(
                panel,
                key=METHOD_FLOW_EXTRACT_CONTOURS_IMAGE_WARNING_SUPPRESSED_KEY,
                value=True,
                context="ExtractContoursImageModeWarning",
            )
        return True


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
        mutation_base_spec=None,
        mutation_expectation=None,
    ) -> bool:
        if not impact.ok:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', title),
                str(impact.message or QCoreApplication.translate('MethodFlowConnectionTools', "Не удалось предварительно показать запрошенную связь.")),
            )
            return False
        target_node = next(
            (
                node
                for node in tuple(getattr(mutation_base_spec, "nodes", ()) or ())
                if str(getattr(node, "id", "") or "").strip()
                == str(target_node_id or "").strip()
            ),
            None,
        )
        activates_advanced_contours = (
            str(target_port_key or "").strip() == EXTRACT_CONTOURS_IMAGE_MODE
            and is_extract_contours_node(target_node)
            and extract_contours_input_mode(
                mutation_base_spec,
                str(target_node_id or ""),
            )
            != EXTRACT_CONTOURS_IMAGE_MODE
        )
        if not self._confirm_extract_contours_image_mode(
            mutation_base_spec,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        ):
            return False
        if activates_advanced_contours and not impact.warnings:
            remaining_notes = tuple(
                note
                for note in impact.notes
                if "Advanced image mode is active:" not in str(note or "")
            )
            if not remaining_notes:
                return True
            impact = GraphConnectionImpact(
                ok=impact.ok,
                message=impact.message,
                warnings=impact.warnings,
                notes=remaining_notes,
                affected_node_ids=impact.affected_node_ids,
            )
        if not impact.has_semantic_changes:
            return True

        adapter_candidates = self._suggest_connection_adapters(
            target_node_id=target_node_id,
            target_port_key=target_port_key,
            spec=mutation_base_spec,
        )

        detail_lines: list[str] = []
        if impact.warnings:
            detail_lines.append(QCoreApplication.translate('MethodFlowConnectionTools', "Предупреждения:"))
            detail_lines.extend(QCoreApplication.translate('MethodFlowConnectionTools', "- {item}").format(item=item) for item in impact.warnings)
        if impact.notes:
            if detail_lines:
                detail_lines.append("")
            detail_lines.append(QCoreApplication.translate('MethodFlowConnectionTools', "Заметки:"))
            detail_lines.extend(QCoreApplication.translate('MethodFlowConnectionTools', "- {item}").format(item=item) for item in impact.notes)

        summary_bits: list[str] = []
        if impact.warnings:
            summary_bits.append(QCoreApplication.translate('MethodFlowConnectionTools', "{count} предупреждений").format(count=len(impact.warnings)))
        if impact.notes:
            summary_bits.append(QCoreApplication.translate('MethodFlowConnectionTools', "{count} заметок").format(count=len(impact.notes)))
        if impact.affected_node_ids:
            summary_bits.append(QCoreApplication.translate('MethodFlowConnectionTools', "{count} затронутых узлов").format(count=len(impact.affected_node_ids)))

        box = QMessageBox(self)
        box.setIcon(
            QMessageBox.Icon.Warning if impact.warnings else QMessageBox.Icon.Information
        )
        box.setWindowTitle(QCoreApplication.translate('MethodFlowConnectionTools', title))
        box.setText(
            QCoreApplication.translate('MethodFlowConnectionTools',
                "{action_label} совместимо по типу, но это создаёт результаты семантической проверки."
            ).format(action_label=action_label)
        )
        informative = ", ".join(summary_bits) if summary_bits else QCoreApplication.translate('MethodFlowConnectionTools', "Обнаружены новые семантические findings.")
        box.setInformativeText(
            QCoreApplication.translate('MethodFlowConnectionTools', "{informative} Продолжить создание связи?").format(informative=informative)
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
                QCoreApplication.translate('MethodFlowConnectionTools', "Вставить предложенный адаптер..."),
                QMessageBox.ButtonRole.ActionRole,
            )
        box.exec()
        clicked = box.clickedButton()
        if adapter_button is not None and clicked is adapter_button:
            candidate = self._pick_connection_adapter_candidate(adapter_candidates)
            if candidate is not None:
                self._insert_adapter_candidate(
                    candidate,
                    base_spec=mutation_base_spec,
                    expectation=mutation_expectation,
                )
            else:
                self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Вставка адаптера отменена"))
            return False
        accepted = box.standardButton(clicked) == QMessageBox.StandardButton.Yes
        if not accepted:
            self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Создание связи отменено после семантического предпросмотра"))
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
        spec=None,
    ) -> list[GraphAdapterCandidate]:
        return suggest_connection_adapter_candidates(
            spec if spec is not None else self._graph_spec,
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
        snapshot = getattr(self, "_analysis_snapshot", None)
        validation = snapshot.validation if snapshot is not None else analyze_graph_spec(self._graph_spec)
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


    def _insert_adapter_candidate(
        self,
        candidate: GraphAdapterCandidate,
        *,
        base_spec=None,
        expectation=None,
    ) -> bool:
        graph_candidate = clone_graph_spec(
            base_spec if base_spec is not None else self._committed_graph_spec
        )
        target_node = next(
            (
                node
                for node in graph_candidate.nodes
                if str(node.id or "") == str(candidate.target_node_id or "")
            ),
            None,
        )
        source_node = next(
            (
                node
                for node in graph_candidate.nodes
                if str(node.id or "") == str(candidate.source_node_id or "")
            ),
            None,
        )
        if target_node is None or source_node is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно вставить адаптер"),
                QCoreApplication.translate('MethodFlowConnectionTools', "У предложения адаптера больше нет валидных исходного или целевого узла."),
            )
            return False
        if is_graph_node_locked(source_node) or is_graph_node_locked(target_node):
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно вставить адаптер"),
                QCoreApplication.translate('MethodFlowConnectionTools',
                    "Исходный или целевой узел был заблокирован после построения "
                    "предложения. Разблокируйте узлы и повторите preview."
                ),
            )
            return False

        position = (
            (float(source_node.position[0]) + float(target_node.position[0])) * 0.5,
            (float(source_node.position[1]) + float(target_node.position[1])) * 0.5,
        )
        add_result = add_graph_node(
            graph_candidate,
            candidate.node_type,
            position=position,
        )
        if not add_result.ok or add_result.node is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно вставить адаптер"),
                add_result.message or QCoreApplication.translate('MethodFlowConnectionTools', "Не удалось добавить предложенный узел-адаптер."),
            )
            return False

        adapter_node = add_result.node
        first_connect = connect_graph_nodes(
            graph_candidate,
            source_node_id=candidate.source_node_id,
            source_port_key=candidate.source_port_key,
            target_node_id=adapter_node.id,
            target_port_key=candidate.input_port_key,
        )
        if not first_connect.ok:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно вставить адаптер"),
                first_connect.message or QCoreApplication.translate('MethodFlowConnectionTools', "Не удалось подключить предложенный адаптер по входу."),
            )
            return False

        second_connect = connect_graph_nodes(
            graph_candidate,
            source_node_id=adapter_node.id,
            source_port_key=candidate.output_port_key,
            target_node_id=candidate.target_node_id,
            target_port_key=candidate.target_port_key,
        )
        if not second_connect.ok:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно вставить адаптер"),
                second_connect.message or QCoreApplication.translate('MethodFlowConnectionTools', "Не удалось подключить предложенный адаптер к целевому узлу."),
            )
            return False

        self._apply_node_layout_defaults_to_graph(graph_candidate)
        try:
            prepared = self._commit_graph_candidate(
                graph_candidate,
                base_spec=self._committed_graph_spec,
                message="Insert adapter node",
                origin="ui",
                operation="insert_adapter_node",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Предложение устарело"),
                QCoreApplication.translate('MethodFlowConnectionTools',
                    "Граф изменился после построения предложения адаптера. "
                    "Запустите исправление ещё раз."
                ),
            )
            return False
        if not prepared.changed:
            return False
        self.graph_view.select_node(adapter_node.id)
        self._record_recent_node_type(candidate.node_type)
        self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Вставлен адаптер: {title}").format(title=candidate.title))
        self.refresh_view()
        self.changed.emit()
        return True


    def _apply_selected_node_suggested_fix(self) -> None:
        node = self.graph_view.get_selected_node()
        if node is None:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Применить предложенное исправление"),
                QCoreApplication.translate('MethodFlowConnectionTools', "Сначала выберите один узел с семантическими предупреждениями."),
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
        base_spec, expectation = self._capture_graph_mutation_base()
        candidates = self._suggested_fix_candidates_for_node(normalized_node_id)
        if not candidates:
            if show_missing_message:
                notifications.information(
                    self,
                    QCoreApplication.translate('MethodFlowConnectionTools', "Применить предложенное исправление"),
                    QCoreApplication.translate('MethodFlowConnectionTools', "Для выбранного узла сейчас нет типизированных исправлений-адаптеров."),
                )
            return False
        candidate = self._pick_connection_adapter_candidate(candidates)
        if candidate is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Предложенное исправление отменено"))
            return False
        return self._insert_adapter_candidate(
            candidate,
            base_spec=base_spec,
            expectation=expectation,
        )


    def _on_graph_view_connection_requested(
        self,
        source_node_id: str,
        source_port_key: str,
        target_node_id: str,
        target_port_key: str,
    ) -> None:
        if self._is_graph_node_locked(source_node_id) or self._is_graph_node_locked(target_node_id):
            self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Заблокированные узлы нельзя переподключать"))
            return
        base_spec, expectation = self._capture_graph_mutation_base()
        impact = preview_graph_connection_impact(
            base_spec,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
        if not self._confirm_connection_impact(
            impact,
            action_label=QCoreApplication.translate('MethodFlowConnectionTools', "Эта связь"),
            title="Confirm Connection",
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
            mutation_base_spec=base_spec,
            mutation_expectation=expectation,
        ):
            return
        result = connect_graph_nodes(
            base_spec,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно соединить узлы"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Connect nodes",
                origin="ui",
                operation="connect_nodes",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Связь устарела"),
                QCoreApplication.translate('MethodFlowConnectionTools',
                    "Граф изменился во время подтверждения. "
                    "Повторите соединение узлов."
                ),
            )
            return
        if not prepared.changed:
            return
        if result.edge is not None:
            self.graph_view.select_edge(result.edge.id)
        self.set_status_message(
            self._connection_success_message(
                result.message or QCoreApplication.translate('MethodFlowConnectionTools', "Узлы графа обработки соединены"),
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
            self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Заблокированные узлы нельзя переподключать"))
            return
        result = disconnect_graph_edge(self._graph_spec, edge_id)
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно разъединить"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        if not self._record_history("Delete connection"):
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowConnectionTools', "Связь графа обработки удалена"))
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
            self.set_status_message(QCoreApplication.translate('MethodFlowConnectionTools', "Заблокированные узлы нельзя переподключать"))
            return
        base_spec, expectation = self._capture_graph_mutation_base()
        impact = preview_graph_reconnect_impact(
            base_spec,
            edge_id,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
        if not self._confirm_connection_impact(
            impact,
            action_label=QCoreApplication.translate('MethodFlowConnectionTools', "Это переподключение"),
            title="Confirm Rewire",
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
            mutation_base_spec=base_spec,
            mutation_expectation=expectation,
        ):
            return
        result = reconnect_graph_edge(
            base_spec,
            edge_id,
            source_node_id=source_node_id,
            source_port_key=source_port_key,
            target_node_id=target_node_id,
            target_port_key=target_port_key,
        )
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowConnectionTools', "Невозможно переподключить"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Rewire connection",
                origin="ui",
                operation="reconnect_nodes",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowConnectionTools', "Переподключение устарело"),
                QCoreApplication.translate('MethodFlowConnectionTools',
                    "Граф изменился во время подтверждения. "
                    "Повторите переподключение."
                ),
            )
            return
        if not prepared.changed:
            return
        if result.edge is not None:
            self.graph_view.select_edge(result.edge.id)
        self.set_status_message(
            self._connection_success_message(
                result.message or QCoreApplication.translate('MethodFlowConnectionTools', "Связь графа обработки переподключена"),
                impact,
            )
        )
        self.refresh_view()
        self.changed.emit()
