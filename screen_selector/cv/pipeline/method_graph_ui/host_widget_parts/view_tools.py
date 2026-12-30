from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QCoreApplication

from ..catalog import (
    get_graph_node_catalog,
    graph_spec_cv_mode,
    reconcile_graph_node_contracts,
)
from ..comment_frames import get_comment_frames
from ..compiler import CompiledGraphPlan, _compile_graph_spec_with_validation
from ..graph_runtime import (
    MethodFlowRuntimeSupport,
    _analyze_method_flow_runtime_with_plan,
)
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..models import (
    GraphSpec,
    graph_spec_semantic_digest,
    serialize_graph_spec,
)
from ..mutation_service import (
    GraphIdentityPolicy,
    GraphMutationExpectation,
    GraphMutationRejected,
    GraphMutationRequest,
    PreparedGraphMutation,
    clone_graph_spec,
)
from ..persistence import load_method_flow_module_settings
from ..recovery import suggest_graph_repairs
from ..text_formatting import plain_tooltip_html
from ..validation import GraphValidationReport, analyze_graph_spec
from ..validation_navigator import count_validation_findings


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _MethodFlowAnalysisSnapshot:
    semantic_key: tuple[str, int, str]
    catalog: object
    validation: GraphValidationReport
    plan: CompiledGraphPlan
    runtime: MethodFlowRuntimeSupport


def _build_analysis_snapshot(
    spec: GraphSpec,
    *,
    semantic_key: tuple[str, int, str],
    catalog: object,
) -> _MethodFlowAnalysisSnapshot:
    validation = analyze_graph_spec(spec)
    plan = _compile_graph_spec_with_validation(spec, validation)
    runtime = _analyze_method_flow_runtime_with_plan(spec, plan)
    return _MethodFlowAnalysisSnapshot(
        semantic_key=semantic_key,
        catalog=catalog,
        validation=validation,
        plan=plan,
        runtime=runtime,
    )


def _ensure_analysis_snapshot(self) -> _MethodFlowAnalysisSnapshot:
    catalog = get_graph_node_catalog(graph_spec_cv_mode(self._graph_spec))
    semantic_key = (
        str(self._graph_spec.spec_id or ""),
        int(self._graph_spec.revision.semantic),
        graph_spec_semantic_digest(self._graph_spec),
    )
    snapshot = self._analysis_snapshot
    if (
        snapshot is not None
        and semantic_key == snapshot.semantic_key
        and catalog is snapshot.catalog
    ):
        return snapshot
    self._connection_impact_cache = {}
    snapshot = _build_analysis_snapshot(
        self._graph_spec,
        semantic_key=semantic_key,
        catalog=catalog,
    )
    self._analysis_snapshot = snapshot
    return snapshot


class MethodFlowViewMethods:
    """Methods composed explicitly into the method-flow host."""
    def _sync_module_settings_from_persistence(self) -> bool:
        settings = load_method_flow_module_settings(self._settings_context)
        current = dict(self.graph_view.get_module_settings() or {})
        desired = {
            "workspace_width": int(getattr(settings, "workspace_width", 960) or 960),
            "workspace_height": int(getattr(settings, "workspace_height", 540) or 540),
            "snap_to_grid": bool(getattr(settings, "snap_to_grid", False)),
            "grid_size": int(getattr(settings, "grid_size", 20) or 20),
            "show_minimap": bool(getattr(settings, "show_minimap", True)),
            "minimap_width": int(getattr(settings, "minimap_width", 220) or 220),
            "minimap_height": int(getattr(settings, "minimap_height", 150) or 150),
            "show_edge_labels": bool(getattr(settings, "show_edge_labels", True)),
            "show_runtime_badges": bool(getattr(settings, "show_runtime_badges", True)),
            "show_validation_badges": bool(getattr(settings, "show_validation_badges", True)),
            "auto_layout_horizontal_spacing": int(
                getattr(settings, "auto_layout_horizontal_spacing", 280) or 280
            ),
            "auto_layout_vertical_spacing": int(
                getattr(settings, "auto_layout_vertical_spacing", 180) or 180
            ),
        }
        protect_required_nodes = bool(getattr(settings, "protect_required_nodes", True))
        changed = current != desired or bool(getattr(self, "_protect_required_nodes", True)) != protect_required_nodes
        if not changed:
            return False
        self._protect_required_nodes = protect_required_nodes
        self.graph_view.apply_module_settings(settings)
        return True


    def _refresh_summary_text(
        self,
        *,
        validation,
        plan,
        runtime,
        repair_suggestions,
        frame_count: int | None = None,
    ) -> None:
        if frame_count is None:
            frame_count = len(get_comment_frames(self._graph_spec))
        is_temporal = self._graph_spec.execution_family == "temporal"
        lines = [
            QCoreApplication.translate('MethodFlowViewTools', "Проверка графа обработки"),
            QCoreApplication.translate(
                "MethodFlowViewTools", "- семейство выполнения: {value}"
            ).format(
                value="temporal/video" if is_temporal else "frame"
            ),
            QCoreApplication.translate('MethodFlowViewTools', "- совместимо: {value}").format(value=validation.compatible),
            (
                QCoreApplication.translate(
                    "MethodFlowViewTools",
                    "- temporal runtime: scope/provider binding задаётся при запуске",
                )
                if is_temporal
                else QCoreApplication.translate('MethodFlowViewTools', "- runtime-выполнимо: {value}").format(value=runtime.executable)
            ),
            (
                QCoreApplication.translate(
                    "MethodFlowViewTools",
                    "- линейный экспорт: недоступен для temporal lifecycle",
                )
                if is_temporal
                else (QCoreApplication.translate("MethodFlowViewTools", "Точка нужна только на ручной ветви или для её просмотра")
                      if runtime.conditional_point_prompt and not runtime.requires_point_prompt
                      else QCoreApplication.translate('MethodFlowViewTools', "- требует point-prompt: {value}").format(value=runtime.requires_point_prompt))
            ),
            QCoreApplication.translate('MethodFlowViewTools', "- упорядоченных узлов: {count}").format(count=len(validation.ordered_node_ids)),
            QCoreApplication.translate('MethodFlowViewTools', "- групп/комментариев: {count}").format(count=frame_count),
            QCoreApplication.translate('MethodFlowViewTools', "- экспортируемо в линейный: {value}").format(
                value=(False if is_temporal else plan.linear_pipeline_exportable)
            ),
            QCoreApplication.translate('MethodFlowViewTools', "- блокеров: {count}").format(count=count_validation_findings(self._validation_findings, "blocker")),
            QCoreApplication.translate('MethodFlowViewTools', "- предупреждений: {count}").format(count=count_validation_findings(self._validation_findings, "warning")),
            QCoreApplication.translate('MethodFlowViewTools', "- заметок: {count}").format(count=count_validation_findings(self._validation_findings, "note")),
            "",
        ]
        node_types = {str(getattr(node, "node_type", "") or "") for node in (self._graph_spec.nodes or [])}
        required_types = self._required_node_types()
        missing_required_nodes = [node_type for node_type in required_types if node_type not in node_types]
        if self._protect_required_nodes_enabled() and is_temporal:
            lines.append(
                QCoreApplication.translate(
                    "MethodFlowViewTools",
                    "Frame Stream Input защищён и поддерживается автоматически.",
                )
            )
            lines.append("")
        elif self._protect_required_nodes_enabled():
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Обязательные узлы «Входное изображение» и «Выход результата» защищены и поддерживаются автоматически."))
            lines.append("")
        elif missing_required_nodes:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Внимание: добавьте обязательные узлы «Входное изображение» и «Выход результата» вручную."))
            lines.append("")
        if validation.issues:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Проблемы:"))
            lines.extend(QCoreApplication.translate('MethodFlowViewTools', "- {issue}").format(issue=issue) for issue in validation.issues)
            lines.append("")
        if validation.warnings or plan.warnings:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Предупреждения:"))
            for warning in (
                *tuple(validation.warnings or ()),
                *tuple(plan.warnings or ()),
            ):
                lines.append(QCoreApplication.translate('MethodFlowViewTools', "- {warning}").format(warning=warning))
            lines.append("")
        if validation.notes:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Заметки:"))
            lines.extend(QCoreApplication.translate('MethodFlowViewTools', "- {note}").format(note=note) for note in validation.notes)
            lines.append("")
        if runtime.issues and not is_temporal:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Runtime-проблемы:"))
            lines.extend(QCoreApplication.translate('MethodFlowViewTools', "- {issue}").format(issue=issue) for issue in runtime.issues)
            lines.append("")
        if runtime.warnings and not is_temporal:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Runtime-предупреждения:"))
            lines.extend(QCoreApplication.translate('MethodFlowViewTools', "- {warning}").format(warning=warning) for warning in runtime.warnings)
            lines.append("")
        if repair_suggestions and not is_temporal:
            lines.append(QCoreApplication.translate('MethodFlowViewTools', "Безопасные предложения по восстановлению:"))
            for suggestion in repair_suggestions:
                lines.append(QCoreApplication.translate('MethodFlowViewTools', "- [{severity}] {title}").format(severity=suggestion.severity, title=suggestion.title))
                if suggestion.description:
                    lines.append(f"  {suggestion.description}")
            lines.append("")
        if plan.ordered_method_node_ids:
            nodes_by_id = {node.id: node for node in (self._graph_spec.nodes or [])}
            lines.append("Method execution order:")
            for idx, node_id in enumerate(plan.ordered_method_node_ids, start=1):
                node = nodes_by_id.get(node_id)
                if node is not None:
                    lines.append(f"- {idx}. {node.title} ({node.node_type})")
        self.summary.setPlainText("\n".join(lines).strip())


    def _retranslate_dynamic_texts(self) -> None:
        self._refresh_info_label()
        snapshot = _ensure_analysis_snapshot(self)
        validation = snapshot.validation
        plan = snapshot.plan
        runtime = snapshot.runtime
        repair_suggestions = list(self._repair_suggestions or [])

        self._refresh_state_label(validation=validation, plan=plan, runtime=runtime)
        self._refresh_validation_navigator(validation)
        self._refresh_graph_search(validation=validation)
        self._update_history_buttons()
        self._refresh_recommended_actions(validation=validation, repair_suggestions=repair_suggestions)
        self._refresh_summary_text(
            validation=validation,
            plan=plan,
            runtime=runtime,
            repair_suggestions=repair_suggestions,
        )
        self._refresh_runtime_debug()
        self._refresh_selected_node_details()
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()


    def refresh_view(self) -> None:
        self._sync_module_settings_from_persistence()
        self._refresh_info_label()
        self._refresh_execution_family_banner()
        snapshot = _ensure_analysis_snapshot(self)
        validation = snapshot.validation
        plan = snapshot.plan
        runtime = snapshot.runtime
        # Repair eligibility also depends on layout-only lock state, so it must
        # never reuse the semantic analysis cache.
        repair_suggestions = suggest_graph_repairs(self._graph_spec)
        frame_count = len(get_comment_frames(self._graph_spec))
        self.graph_view.set_validation_report(validation)

        self._refresh_state_label(validation=validation, plan=plan, runtime=runtime)
        self._refresh_validation_navigator(validation)
        self._refresh_graph_search(validation=validation)
        self.apply_to_linear_btn.setEnabled(
            self._graph_spec.execution_family == "frame" and bool(plan.linear_pipeline_exportable)
        )
        self.snippets_btn.setEnabled(
            self._graph_spec.execution_family == "frame"
        )
        if self._graph_spec.execution_family != "frame":
            self.apply_to_linear_btn.setToolTip(
                QCoreApplication.translate('MethodFlowViewTools', "Граф для временной последовательности или видео нельзя преобразовать в покадровую цепочку.")
            )
        else:
            self.apply_to_linear_btn.setToolTip("")
        self.add_group_btn.setEnabled(True)
        selected_edges = self.graph_view.get_selected_edges()
        has_deletable_edge = any(
            not self._is_graph_node_locked(str(edge.source_node_id or ""))
            and not self._is_graph_node_locked(str(edge.target_node_id or ""))
            for edge in selected_edges
        )
        self.delete_node_btn.setEnabled(
            bool(
                any(
                    not is_graph_node_locked(node) and not self._is_required_graph_node(node)
                    for node in self.graph_view.get_selected_nodes()
                )
                or has_deletable_edge
                or any(
                    not is_comment_frame_locked(frame)
                    for frame in self.graph_view.get_selected_comment_frames()
                )
            )
        )
        self.connect_nodes_btn.setEnabled(len(self._graph_spec.nodes or []) >= 2)
        self.disconnect_edge_btn.setEnabled(bool(self._graph_spec.edges))
        self._update_history_buttons()
        self._refresh_repair_actions(repair_suggestions)
        self._refresh_recommended_actions(validation=validation, repair_suggestions=repair_suggestions)

        self._refresh_summary_text(
            validation=validation,
            plan=plan,
            runtime=runtime,
            repair_suggestions=repair_suggestions,
            frame_count=frame_count,
        )
        self._refresh_runtime_debug()
        self._refresh_selected_node_details()
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()


    def _commit_graph_candidate(
        self,
        candidate,
        *,
        base_spec=None,
        message: str = "",
        origin: str = "ui",
        operation: str = "",
        identity_policy: GraphIdentityPolicy | str = GraphIdentityPolicy.PRESERVE,
        expectation: GraphMutationExpectation | None = None,
        prepared_mutation: PreparedGraphMutation | None = None,
        record_history: bool = True,
        reset_history: bool = False,
        reconcile_contracts: bool = False,
        apply_layout_defaults: bool = False,
        ensure_required_nodes: bool = False,
        post_commit: Callable[[], object] | None = None,
    ) -> PreparedGraphMutation:
        """Prepare and atomically publish one authored graph transaction."""

        authority = clone_graph_spec(
            getattr(self, "_committed_graph_spec", self._graph_spec)
        )
        if (
            base_spec is not None
            and serialize_graph_spec(clone_graph_spec(base_spec))
            != serialize_graph_spec(authority)
        ):
            raise GraphMutationRejected(
                "non_authoritative_base",
                "Graph commit base does not match the current authority snapshot.",
            )
        base = authority

        def _normalize(candidate_spec):
            normalized = candidate_spec
            if reconcile_contracts:
                normalized = reconcile_graph_node_contracts(normalized).spec
            if apply_layout_defaults:
                self._apply_node_layout_defaults_to_graph(normalized)
            if ensure_required_nodes:
                self._ensure_required_nodes(normalized)
            return normalized

        normalizers = (
            (_normalize,)
            if reconcile_contracts or apply_layout_defaults or ensure_required_nodes
            else ()
        )
        previous_committed = clone_graph_spec(
            getattr(self, "_committed_graph_spec", base)
        )
        previous_generation = int(
            getattr(self, "_graph_authority_generation", 0)
        )
        previous_cache = self._connection_impact_cache
        try:
            if prepared_mutation is not None:
                if normalizers:
                    raise ValueError(
                        "Prepared graph mutation cannot be normalized again."
                    )
                if serialize_graph_spec(prepared_mutation.base_spec) != (
                    serialize_graph_spec(authority)
                ):
                    raise GraphMutationRejected(
                        "prepared_base_mismatch",
                        "Prepared graph mutation no longer matches authority.",
                    )
                if serialize_graph_spec(prepared_mutation.result_spec) != (
                    serialize_graph_spec(clone_graph_spec(candidate))
                ):
                    raise GraphMutationRejected(
                        "prepared_result_mismatch",
                        "Prepared graph result does not match commit candidate.",
                    )
                prepared = prepared_mutation
            else:
                prepared = self._graph_mutation_service.prepare(
                    base,
                    candidate,
                    request=GraphMutationRequest(
                        origin=origin,
                        operation=operation or message or "graph_mutation",
                        identity_policy=identity_policy,
                        expectation=expectation,
                    ),
                    normalizers=normalizers,
                    authority_generation=previous_generation,
                )
        except Exception:
            self._graph_spec = clone_graph_spec(previous_committed)
            try:
                self.graph_view.set_graph_spec(self._graph_spec)
            except Exception as rollback_exc:
                logger.critical(
                    "Method-flow graph preparation rollback could not restore the view.",
                    exc_info=rollback_exc,
                )
            raise

        if not prepared.changed:
            if reset_history:
                history_checkpoint = self._history.checkpoint()
                try:
                    self._history.reset(
                        prepared.result_spec,
                        message=message or QCoreApplication.translate('MethodFlowViewTools', "Текущий граф"),
                        origin=prepared.request.origin,
                        operation=prepared.request.operation,
                    )
                    if post_commit is not None:
                        post_commit()
                except Exception:
                    self._history.restore_checkpoint(history_checkpoint)
                    raise
                adapter = getattr(self, "_unified_history_adapter", None)
                if adapter is not None:
                    try:
                        adapter.notify_source_changed()
                    except Exception:
                        logger.exception(
                            "Method-flow graph history adapter failed after "
                            "a no-op hydration reset."
                        )
                try:
                    self._update_history_buttons()
                except Exception:
                    logger.exception(
                        "Method-flow graph history controls failed to refresh "
                        "after a no-op hydration reset."
                    )
            elif post_commit is not None:
                post_commit()
            return prepared

        history_checkpoint = self._history.checkpoint()
        history_changed = False
        try:
            if reset_history:
                self._history.reset(
                    prepared.result_spec,
                    message=message or QCoreApplication.translate('MethodFlowViewTools', "Текущий граф"),
                    origin=prepared.request.origin,
                    operation=prepared.request.operation,
                )
                history_changed = True
            elif record_history and prepared.changed:
                history_changed = self._history.append_prepared(
                    prepared,
                    message=message or QCoreApplication.translate('MethodFlowViewTools', "Изменение графа"),
                )

            self._committed_graph_spec = clone_graph_spec(prepared.result_spec)
            self._graph_authority_generation = previous_generation + 1
            self._graph_spec = clone_graph_spec(prepared.result_spec)
            self._connection_impact_cache = {}
            self.graph_view.set_graph_spec(self._graph_spec)
            if post_commit is not None:
                post_commit()
        except Exception:
            self._history.restore_checkpoint(history_checkpoint)
            self._committed_graph_spec = previous_committed
            self._graph_authority_generation = previous_generation
            self._graph_spec = clone_graph_spec(previous_committed)
            self._connection_impact_cache = previous_cache
            try:
                self.graph_view.set_graph_spec(self._graph_spec)
            except Exception as rollback_exc:
                logger.critical(
                    "Method-flow graph commit rollback could not restore the view.",
                    exc_info=rollback_exc,
                )
            raise

        adapter = getattr(self, "_unified_history_adapter", None)
        if history_changed and adapter is not None:
            try:
                adapter.notify_source_changed()
            except Exception:
                logger.exception(
                    "Method-flow graph history adapter failed after commit."
                )
        try:
            self._update_history_buttons()
        except Exception:
            logger.exception(
                "Method-flow graph history controls failed to refresh after commit."
            )
        return prepared


    def _capture_graph_mutation_base(
        self,
    ) -> tuple[GraphSpec, GraphMutationExpectation]:
        """Capture the exact authority reviewed by a modal UI operation."""

        base_spec = clone_graph_spec(
            getattr(self, "_committed_graph_spec", self._graph_spec)
        )
        expectation = GraphMutationExpectation(
            spec_id=str(base_spec.spec_id or ""),
            revision=base_spec.revision,
            semantic_digest=graph_spec_semantic_digest(base_spec),
            authority_generation=int(
                getattr(self, "_graph_authority_generation", 0)
            ),
        )
        return base_spec, expectation


    def _record_history(
        self,
        message: str,
        *,
        origin: str = "ui",
        operation: str = "",
    ) -> bool:
        prepared = self._commit_graph_candidate(
            self._graph_spec,
            base_spec=getattr(self, "_committed_graph_spec", self._history.current()),
            message=message,
            origin=origin,
            operation=operation or message,
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
        )
        return prepared.changed


    def _update_history_buttons(self) -> None:
        self.undo_btn.setEnabled(self._history.can_undo())
        self.redo_btn.setEnabled(self._history.can_redo())
        undo_label = self._history.undo_label()
        redo_label = self._history.redo_label()
        self.undo_btn.setToolTip(
            plain_tooltip_html(
                QCoreApplication.translate('MethodFlowViewTools', "Отменить: {label}").format(label=undo_label)
                if undo_label
                else QCoreApplication.translate('MethodFlowViewTools', "Нечего отменять")
            )
        )
        self.redo_btn.setToolTip(
            plain_tooltip_html(
                QCoreApplication.translate('MethodFlowViewTools', "Повторить: {label}").format(label=redo_label)
                if redo_label
                else QCoreApplication.translate('MethodFlowViewTools', "Нечего повторять")
            )
        )
