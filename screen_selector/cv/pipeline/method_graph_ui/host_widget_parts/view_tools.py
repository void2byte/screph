from __future__ import annotations

from ..comment_frames import get_comment_frames
from ..compiler import compile_graph_spec
from ..graph_runtime import analyze_method_flow_runtime
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..persistence import load_method_flow_module_settings
from ..recovery import suggest_graph_repairs
from ..validation import analyze_graph_spec
from ..validation_navigator import count_validation_findings
from .support import bind_methods


def _sync_module_settings_from_persistence(self) -> bool:
    settings = load_method_flow_module_settings(self._panel)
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


def refresh_view(self) -> None:
    self._connection_impact_cache = {}
    self._sync_module_settings_from_persistence()
    required_nodes_changed = self._ensure_required_nodes()
    if required_nodes_changed:
        self._apply_node_layout_defaults_to_graph()
        self.graph_view.set_graph_spec(self._graph_spec)
    self._refresh_info_label()
    validation = analyze_graph_spec(self._graph_spec)
    self._last_validation_report = validation
    plan = compile_graph_spec(self._graph_spec)
    runtime = analyze_method_flow_runtime(self._graph_spec)
    repair_suggestions = suggest_graph_repairs(self._graph_spec)
    frame_count = len(get_comment_frames(self._graph_spec))
    self.graph_view.set_validation_report(validation)

    self._refresh_state_label(validation=validation, plan=plan)
    self._refresh_validation_navigator(validation)
    self._refresh_graph_search(validation=validation)
    self.apply_to_linear_btn.setEnabled(bool(plan.linear_pipeline_exportable))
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
    self._refresh_selection_menu()
    self._update_history_buttons()
    self._refresh_repair_actions(repair_suggestions)
    self._refresh_recommended_actions(validation=validation, repair_suggestions=repair_suggestions)

    lines = [
        self.tr("Проверка потока методов"),
        self.tr("- совместимо: {value}").format(value=validation.compatible),
        self.tr("- runtime-выполнимо: {value}").format(value=runtime.executable),
        self.tr("- требует point-prompt: {value}").format(value=runtime.requires_point_prompt),
        self.tr("- упорядоченных узлов: {count}").format(count=len(validation.ordered_node_ids)),
        self.tr("- групп/комментариев: {count}").format(count=frame_count),
        self.tr("- экспортируемо в линейный: {value}").format(value=plan.linear_pipeline_exportable),
        self.tr("- блокеров: {count}").format(count=count_validation_findings(self._validation_findings, "blocker")),
        self.tr("- предупреждений: {count}").format(count=count_validation_findings(self._validation_findings, "warning")),
        self.tr("- заметок: {count}").format(count=count_validation_findings(self._validation_findings, "note")),
        "",
    ]
    node_types = {str(getattr(node, "node_type", "") or "") for node in (self._graph_spec.nodes or [])}
    missing_required_nodes = [
        node_type for node_type in ("source_image", "result_output") if node_type not in node_types
    ]
    if self._protect_required_nodes_enabled():
        lines.append(self.tr("Обязательные ноды Input Image и Result Output защищены и поддерживаются автоматически."))
        lines.append("")
    elif missing_required_nodes:
        lines.append(self.tr("Внимание: добавьте обязательные ноды Input Image и Result Output вручную."))
        lines.append("")
    if validation.issues:
        lines.append(self.tr("Проблемы:"))
        lines.extend(self.tr("- {issue}").format(issue=issue) for issue in validation.issues)
        lines.append("")
    if validation.warnings or plan.warnings:
        lines.append(self.tr("Предупреждения:"))
        for warning in validation.warnings + plan.warnings:
            lines.append(self.tr("- {warning}").format(warning=warning))
        lines.append("")
    if validation.notes:
        lines.append(self.tr("Заметки:"))
        lines.extend(self.tr("- {note}").format(note=note) for note in validation.notes)
        lines.append("")
    if runtime.issues:
        lines.append(self.tr("Runtime-проблемы:"))
        lines.extend(self.tr("- {issue}").format(issue=issue) for issue in runtime.issues)
        lines.append("")
    if runtime.warnings:
        lines.append(self.tr("Runtime-предупреждения:"))
        lines.extend(self.tr("- {warning}").format(warning=warning) for warning in runtime.warnings)
        lines.append("")
    if repair_suggestions:
        lines.append(self.tr("Безопасные предложения по восстановлению:"))
        for suggestion in repair_suggestions:
            lines.append(self.tr("- [{severity}] {title}").format(severity=suggestion.severity, title=suggestion.title))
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
    self._refresh_runtime_debug()
    self._refresh_selected_node_details()
    self._refresh_pinned_inspector()
    self._refresh_pinned_actions()


def _record_history(self, message: str) -> None:
    self._history.record(self._graph_spec, message=message)
    self._update_history_buttons()


def _update_history_buttons(self) -> None:
    self.undo_btn.setEnabled(self._history.can_undo())
    self.redo_btn.setEnabled(self._history.can_redo())
    undo_label = self._history.undo_label()
    redo_label = self._history.redo_label()
    self.undo_btn.setToolTip(self.tr("Отменить: {label}").format(label=undo_label) if undo_label else self.tr("Нечего отменять"))
    self.redo_btn.setToolTip(self.tr("Повторить: {label}").format(label=redo_label) if redo_label else self.tr("Нечего повторять"))


VIEW_METHOD_NAMES = [
    "_sync_module_settings_from_persistence",
    "refresh_view",
    "_record_history",
    "_update_history_buttons",
]


def bind_view_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), VIEW_METHOD_NAMES)
