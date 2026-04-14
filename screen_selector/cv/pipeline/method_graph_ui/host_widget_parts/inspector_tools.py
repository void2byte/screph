from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QPlainTextEdit

from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..payload_browser import StructuredPayloadBrowser
from ..payload_inspector import (
    build_edge_payload_text,
    build_node_payload_text,
    get_edge_payload_preview_qimg,
    get_edge_payload_tables,
    get_node_payload_preview_qimg,
    get_node_payload_tables,
)
from ..runtime_debug import (
    build_edge_runtime_text,
    build_node_runtime_text,
    build_runtime_point_prompt_text,
    extract_runtime_step_preview_qimg,
)
from ..runtime_diff import build_pinned_runtime_step_text
from ..validation import analyze_graph_spec
from .support import bind_methods

logger = logging.getLogger(__name__)


def _build_node_runtime_text_for_visible_step(self, node_id: str) -> str:
    trace, _edge_payloads, _current_entry, _normalized_index = self._visible_runtime_bundle()
    target_id = str(node_id or "").strip()
    if not target_id:
        return ""
    entry = next((item for item in reversed(trace) if str(item.get("id") or "") == target_id), None)
    if entry is None:
        if self._runtime_step_index is not None:
            return self.tr("runtime: этот узел ещё не выполнялся на текущем шаге")
        return build_node_runtime_text(self._panel, target_id)

    lines = [
        self.tr("runtime:"),
        self.tr("- роль: {value}").format(value=entry.get("trace_role") or "node"),
    ]
    runtime_state = str(entry.get("runtime_state") or "").strip()
    if runtime_state:
        lines.append(self.tr("- состояние: {value}").format(value=runtime_state))
    runtime_summary = str(entry.get("runtime_summary") or "").strip()
    if runtime_summary:
        lines.append(self.tr("- сводка: {value}").format(value=runtime_summary))
    exec_mode = str(entry.get("exec_mode") or "").strip()
    if exec_mode:
        lines.append(self.tr("- режим исполнения: {value}").format(value=exec_mode))
    if entry.get("ms") is not None:
        lines.append(self.tr("- длительность: {value} мс").format(value=entry.get("ms")))
    if entry.get("mask_cov") is not None:
        lines.append(self.tr("- покрытие mask: {value}").format(value=entry.get("mask_cov")))
    debug = dict(entry.get("debug") or {})
    if "condition" in debug:
        lines.append(self.tr("- условие: {value}").format(value=debug.get("condition")))
    if "selected_branch" in debug:
        lines.append(self.tr("- выбранная ветка: {value}").format(value=debug.get("selected_branch")))
    if "used_fallback" in debug:
        lines.append(self.tr("- использован fallback: {value}").format(value=debug.get("used_fallback")))
    if "selected_branch_missing" in debug:
        lines.append(
            self.tr("- выбранная ветка пуста: {value}").format(
                value=debug.get("selected_branch_missing")
            )
        )
    if "alternate_branch_connected" in debug:
        lines.append(
            self.tr("- противоположная ветка подключена: {value}").format(
                value=debug.get("alternate_branch_connected")
            )
        )
    if "merge_policy" in debug:
        lines.append(self.tr("- политика merge: {value}").format(value=debug.get("merge_policy")))
    if "point_prompt" in debug:
        lines.append(self.tr("- point prompt: {value}").format(value=debug.get("point_prompt")))
    if "value" in debug:
        lines.append(self.tr("- значение: {value}").format(value=debug.get("value")))
    state_reason = str(entry.get("state_reason") or "").strip()
    if state_reason:
        lines.append(self.tr("- причина: {value}").format(value=state_reason))
    warnings = list(entry.get("warnings") or [])
    if warnings:
        lines.append(self.tr("- предупреждения:"))
        lines.extend(self.tr("  {warning}").format(warning=warning) for warning in warnings)
    if self._runtime_step_index is not None:
        lines.append(self.tr("- пошаговый просмотр: шаг {index}").format(index=int(entry.get("idx") or 0)))
    return "\n".join(lines)


def _build_edge_runtime_text_for_visible_step(self, edge_id: str) -> str:
    _trace, edge_payloads, _current_entry, _normalized_index = self._visible_runtime_bundle()
    target_id = str(edge_id or "").strip()
    if not target_id:
        return ""
    entry = next((item for item in edge_payloads if str(item.get("id") or "") == target_id), None)
    if entry is None:
        if self._runtime_step_index is not None:
            return self.tr("runtime: эта связь ещё не несла payload на текущем шаге")
        return build_edge_runtime_text(self._panel, target_id)
    lines = [
        self.tr("runtime:"),
        self.tr("- состояние: {value}").format(value=entry.get("state") or "unknown"),
        self.tr("- активна: {value}").format(value=bool(entry.get("active", True))),
        self.tr("- тип payload: {value}").format(value=entry.get("kind") or "unknown"),
        self.tr("- сводка: {value}").format(value=entry.get("summary") or "n/a"),
    ]
    if entry.get("branch"):
        lines.append(self.tr("- ветка: {value}").format(value=entry.get("branch")))
    if entry.get("reason"):
        lines.append(self.tr("- причина: {value}").format(value=entry.get("reason")))
    debug = dict(entry.get("debug") or {})
    if "shape" in debug:
        lines.append(self.tr("- форма: {value}").format(value=debug.get("shape")))
    if "dtype" in debug:
        lines.append(self.tr("- тип данных: {value}").format(value=debug.get("dtype")))
    if "coverage" in debug:
        lines.append(self.tr("- покрытие: {value}").format(value=debug.get("coverage")))
    if "nonzero" in debug:
        lines.append(self.tr("- nonzero: {value}").format(value=debug.get("nonzero")))
    if "count" in debug:
        lines.append(self.tr("- количество: {value}").format(value=debug.get("count")))
    if "length" in debug:
        lines.append(self.tr("- длина: {value}").format(value=debug.get("length")))
    if "point_prompt" in debug:
        lines.append(self.tr("- point prompt: {value}").format(value=debug.get("point_prompt")))
    if "value" in debug:
        lines.append(self.tr("- значение: {value}").format(value=debug.get("value")))
    if entry.get("preview_qimg") is not None:
        lines.append(self.tr("- предпросмотр: доступен"))
    if self._runtime_step_index is not None:
        lines.append(self.tr("- пошаговый просмотр: виден на текущем шаге"))
    return "\n".join(lines)


def _build_node_details_text(self, node) -> str:
    validation = analyze_graph_spec(self._graph_spec)
    node_report = validation.node_reports.get(node.id)
    lines = [
        self.tr("Название: {value}").format(value=node.title),
        self.tr("Тип: {value}").format(value=node.node_type),
        self.tr("Роль: {value}").format(value=str(getattr(node.role, "value", node.role) or "")),
        self.tr("Включён: {value}").format(value=bool(node.enabled)),
        self.tr("Позиция: ({x:.1f}, {y:.1f})").format(x=node.position[0], y=node.position[1]),
        "",
        self.tr("Входы:"),
    ]
    if node.inputs:
        lines.extend(
            self.tr("- {key}: {kind}{optional}").format(
                key=port.key,
                kind=port.kind,
                optional=self.tr(" (необязательный)") if port.optional else "",
            )
            for port in node.inputs
        )
    else:
        lines.append(self.tr("- нет"))
    lines.append("")
    lines.append(self.tr("Выходы:"))
    if node.outputs:
        lines.extend(
            self.tr("- {key}: {kind}{optional}").format(
                key=port.key,
                kind=port.kind,
                optional=self.tr(" (необязательный)") if port.optional else "",
            )
            for port in node.outputs
        )
    else:
        lines.append(self.tr("- нет"))
    if node.params:
        lines.append("")
        lines.append(self.tr("Параметры:"))
        for key, value in sorted(node.params.items()):
            lines.append(self.tr("- {key} = {value!r}").format(key=key, value=value))
    if node_report is not None:
        lines.append("")
        lines.append(self.tr("Контракт:"))
        lines.append(
            self.tr("- доступные входы: ")
            + (
                ", ".join(sorted(str(item) for item in (getattr(node_report, "available_inputs", set()) or set())))
                or self.tr("нет")
            )
        )
        lines.append(
            self.tr("- обязательные входы: ")
            + (
                ", ".join(sorted(str(item) for item in (getattr(node_report, "required_inputs", set()) or set())))
                or self.tr("нет")
            )
        )
        lines.append(
            self.tr("- необязательные входы: ")
            + (
                ", ".join(sorted(str(item) for item in (getattr(node_report, "optional_inputs", set()) or set())))
                or self.tr("нет")
            )
        )
        lines.append(
            self.tr("- выходы: ")
            + (
                ", ".join(sorted(str(item) for item in (getattr(node_report, "outputs", set()) or set())))
                or self.tr("нет")
            )
        )
        if getattr(node_report, "stale_inputs", None):
            lines.append("")
            lines.append(self.tr("Устаревающие входы:"))
            lines.extend(
                self.tr("- {kind}").format(kind=kind)
                for kind in sorted(str(item) for item in (node_report.stale_inputs or set()))
            )
        if getattr(node_report, "invalidates", None):
            lines.append("")
            lines.append(self.tr("Устаревает:"))
            lines.extend(
                self.tr("- {kind}").format(kind=kind)
                for kind in sorted(str(item) for item in (node_report.invalidates or set()))
            )
        if node_report.issues:
            lines.append("")
            lines.append(self.tr("Проблемы:"))
            lines.extend(self.tr("- {issue}").format(issue=issue) for issue in node_report.issues)
        if node_report.warnings:
            lines.append("")
            lines.append(self.tr("Предупреждения:"))
            lines.extend(self.tr("- {warning}").format(warning=warning) for warning in node_report.warnings)
        if node_report.notes:
            lines.append("")
            lines.append(self.tr("Заметки:"))
            lines.extend(self.tr("- {note}").format(note=note) for note in node_report.notes)
        if getattr(node_report, "adapter_suggestions", None):
            lines.append("")
            lines.append(self.tr("Предложенные исправления:"))
            lines.extend(
                self.tr("- {item}").format(item=item)
                for item in list(getattr(node_report, "adapter_suggestions", []) or [])
            )
    runtime_text = self._build_node_runtime_text_for_visible_step(str(node.id or ""))
    if runtime_text:
        lines.append("")
        lines.append(runtime_text)
    return "\n".join(lines)


def _build_edge_details_text(self, edge) -> str:
    node_by_id = {item.id: item for item in (self._graph_spec.nodes or [])}
    source = node_by_id.get(str(edge.source_node_id or ""))
    target = node_by_id.get(str(edge.target_node_id or ""))
    lines = [
        self.tr("Связь: {source}:{source_port} -> {target}:{target_port}").format(
            source=getattr(source, "title", edge.source_node_id),
            source_port=edge.source_port_key,
            target=getattr(target, "title", edge.target_node_id),
            target_port=edge.target_port_key,
        ),
        self.tr("ID: {value}").format(value=edge.id),
        self.tr("Включена: {value}").format(value=bool(edge.enabled)),
    ]
    runtime_text = self._build_edge_runtime_text_for_visible_step(str(edge.id or ""))
    if runtime_text:
        lines.append("")
        lines.append(runtime_text)
    return "\n".join(lines)


def _apply_selection_bundle_to_widgets(
    self,
    descriptor: dict[str, str] | None,
    *,
    details_edit: QPlainTextEdit,
    payload_details_edit: QPlainTextEdit,
    payload_browser: StructuredPayloadBrowser,
    preview_label: QLabel,
    empty_message: str,
    missing_message: str,
) -> None:
    kind, item = self._resolve_selection_descriptor(descriptor)
    if not kind or item is None:
        details_edit.setPlainText(str(empty_message or "").strip())
        payload_details_edit.setPlainText(str(missing_message or "").strip())
        payload_browser.clear(self.tr("Для этого инспектора нет доступного payload."))
        self._set_preview_label_qimage(preview_label, None, empty_text=self.tr("Предпросмотр недоступен"))
        return

    qimg = None
    if kind == "node":
        details_edit.setPlainText(self._build_node_details_text(item))
        payload_details_edit.setPlainText(build_node_payload_text(self._panel, str(item.id or "")))
        payload_browser.set_tables(
            get_node_payload_tables(self._panel, str(item.id or "")),
            empty_message=self.tr("У этого узла нет структурированных таблиц payload в последнем runtime-снимке."),
        )
        qimg = get_node_payload_preview_qimg(self._panel, str(item.id or ""))
    elif kind == "edge":
        details_edit.setPlainText(self._build_edge_details_text(item))
        payload_details_edit.setPlainText(build_edge_payload_text(self._panel, str(item.id or "")))
        payload_browser.set_tables(
            get_edge_payload_tables(self._panel, str(item.id or "")),
            empty_message=self.tr("У этой связи нет структурированных таблиц payload в последнем runtime-снимке."),
        )
        qimg = get_edge_payload_preview_qimg(self._panel, str(item.id or ""))
    elif kind == "frame":
        details_edit.setPlainText(self._build_frame_details_text(item))
        payload_details_edit.setPlainText(
            self.tr(
                "Комментарии/группы не несут runtime-payload.\n\nИспользуйте их, чтобы визуально группировать и помечать части потока CV-методов."
            )
        )
        payload_browser.clear(self.tr("Комментарии/группы не показывают структурированные таблицы payload."))
        self._set_preview_label_qimage(
            preview_label,
            None,
            empty_text=self.tr("У комментариев/групп нет предпросмотра payload"),
        )
        return

    self._set_preview_label_qimage(preview_label, qimg, empty_text=self.tr("Нет предпросмотра для текущего инспектора"))


def _set_preview_label_qimage(self, preview_label: QLabel, qimg, *, empty_text: str) -> None:
    if qimg is None:
        preview_label.clear()
        preview_label.setText(str(empty_text or self.tr("Предпросмотр недоступен")))
        return
    try:
        pixmap = QPixmap.fromImage(qimg).scaled(
            max(preview_label.width() - 12, 120),
            max(preview_label.height() - 12, 120),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        preview_label.setPixmap(pixmap)
    except Exception as exc:
        logger.debug("Method-flow inspector tools: failed to render preview pixmap", exc_info=exc)
        preview_label.clear()
        preview_label.setText(self.tr("Предпросмотр недоступен"))


def _refresh_pinned_actions(self) -> None:
    has_pinned = self._pinned_selection is not None
    has_current = self._current_selection_descriptor() is not None
    self.pin_current_btn.setEnabled(has_current)
    self.clear_pin_btn.setEnabled(has_pinned)
    self.swap_pin_btn.setEnabled(has_pinned and has_current)


def _refresh_pinned_inspector(self) -> None:
    descriptor = dict(self._pinned_selection or {}) if self._pinned_selection else None
    self._apply_selection_bundle_to_widgets(
        descriptor,
        details_edit=self.pinned_details,
        payload_details_edit=self.pinned_payload_details,
        payload_browser=self.pinned_payload_browser,
        preview_label=self.pinned_preview,
        empty_message=self.tr(
            "Нет закреплённого элемента.\n\nИспользуйте «Закрепить текущее», чтобы держать здесь узел, связь или frame комментария для сравнения."
        ),
        missing_message=self.tr("Закрепите узел или связь, чтобы просматривать здесь их структурированные payload."),
    )


def _refresh_pinned_runtime_step_widgets(self) -> None:
    snapshot = self._runtime_snapshot()
    trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
    normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
    current_entry = dict(trace[normalized] or {}) if normalized is not None and normalized < len(trace) else None
    pinned = dict(self._pinned_runtime_step or {})
    if not pinned:
        self.runtime_pinned_step_label.setText(self.tr("Закреплённый runtime-шаг отсутствует"))
        self.runtime_pinned_details.setPlainText(
            self.tr("Закреплённый runtime-шаг отсутствует.\n\n")
            + self.tr("Выберите конкретный runtime-шаг и нажмите «Закрепить шаг», чтобы держать его здесь для сравнения.")
        )
        self.runtime_pinned_preview_title.setText(self.tr("Закреплённый шаг"))
        self._set_preview_label_qimage(
            self.runtime_pinned_preview,
            None,
            empty_text=self.tr("Нет закреплённого runtime-предпросмотра"),
        )
        return

    pinned_entry = dict(pinned.get("entry") or {})
    pinned_index = pinned.get("step_index")
    pinned_trace_len = pinned.get("trace_len")
    current_frame = getattr(snapshot, "frame", None) if snapshot is not None else None
    snapshot_matches = pinned.get("frame_id") == (id(current_frame) if current_frame is not None else None)
    pinned_title = str(pinned_entry.get("title") or pinned_entry.get("type") or "step").strip() or "step"
    if pinned_index is not None and pinned_trace_len:
        self.runtime_pinned_step_label.setText(
            self.tr("Закреплённый шаг {index}/{total}: {title}").format(
                index=int(pinned_index) + 1,
                total=int(pinned_trace_len),
                title=pinned_title,
            )
        )
        self.runtime_pinned_preview_title.setText(
            self.tr("Закреплённый шаг {index}: {title}").format(index=int(pinned_index) + 1, title=pinned_title)
        )
    else:
        self.runtime_pinned_step_label.setText(self.tr("Закреплено: {title}").format(title=pinned_title))
        self.runtime_pinned_preview_title.setText(self.tr("Закреплённый шаг: {title}").format(title=pinned_title))
    self.runtime_pinned_details.setPlainText(
        build_pinned_runtime_step_text(
            pinned_entry=pinned_entry,
            pinned_index=int(pinned_index) if pinned_index is not None else None,
            pinned_trace_len=int(pinned_trace_len) if pinned_trace_len else None,
            current_entry=current_entry,
            current_index=normalized,
            current_trace_len=len(trace) if trace else None,
            snapshot_matches=snapshot_matches,
        )
    )
    self._set_preview_label_qimage(
        self.runtime_pinned_preview,
        extract_runtime_step_preview_qimg(pinned_entry),
        empty_text=self.tr("Нет предпросмотра для закреплённого runtime-шагa"),
    )


def _refresh_runtime_point_prompt_widgets(self) -> None:
    self.runtime_point_prompt_details.setPlainText(
        build_runtime_point_prompt_text(self._panel, self._runtime_step_index)
    )


def _refresh_runtime_preview_widgets(self) -> None:
    snapshot = self._runtime_snapshot()
    trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
    normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
    if not trace:
        self.runtime_current_preview_title.setText(self.tr("Текущий шаг"))
        self._set_preview_label_qimage(
            self.runtime_current_preview,
            None,
            empty_text=self.tr("Запустите поток методов хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
        )
        if self._pinned_runtime_step is None:
            self.runtime_pinned_preview_title.setText(self.tr("Закреплённый шаг"))
            self._set_preview_label_qimage(
                self.runtime_pinned_preview,
                None,
                empty_text=self.tr("Нет закреплённого runtime-предпросмотра"),
            )
        return

    if normalized is None:
        current_index = len(trace) - 1
        current_entry = dict(trace[current_index] or {})
        current_title = str(current_entry.get("title") or current_entry.get("type") or "Latest step")
        self.runtime_current_preview_title.setText(
            self.tr("Последний шаг {index}: {title} (полный вид)").format(
                index=current_index + 1,
                title=current_title,
            )
        )
    else:
        current_index = normalized
        current_entry = dict(trace[current_index] or {})
        current_title = str(current_entry.get("title") or current_entry.get("type") or self.tr("Текущий шаг"))
        self.runtime_current_preview_title.setText(
            self.tr("Текущий шаг {index}: {title}").format(index=current_index + 1, title=current_title)
        )
    self._set_preview_label_qimage(
        self.runtime_current_preview,
        extract_runtime_step_preview_qimg(current_entry),
        empty_text=self.tr("Нет предпросмотра для текущего runtime-шагa"),
    )


def _refresh_selected_node_details(self) -> None:
    selected_nodes = self.graph_view.get_selected_nodes()
    selected_edges = self.graph_view.get_selected_edges()
    selected_frames = self.graph_view.get_selected_comment_frames()
    selected_fix_candidates = []
    if len(selected_nodes) == 1 and not selected_edges and not selected_frames:
        selected_fix_candidates = self._suggested_fix_candidates_for_node(str(getattr(selected_nodes[0], "id", "") or ""))
    self.apply_suggested_fix_btn.setEnabled(bool(selected_fix_candidates))
    self.apply_suggested_fix_btn.setToolTip(
        (
            self.tr("Для выбранного узла доступно {count} типизированных исправлений-адаптеров.").format(
                count=len(selected_fix_candidates)
            )
            if selected_fix_candidates
            else self.tr(
                "Выберите один узел с семантическими предупреждениями об устаревших данных, чтобы применить предложенное исправление."
            )
        )
    )
    if len(selected_nodes) + len(selected_edges) + len(selected_frames) > 1:
        locked_nodes = sum(1 for node in selected_nodes if is_graph_node_locked(node))
        locked_frames = sum(1 for frame in selected_frames if is_comment_frame_locked(frame))
        lines = [
            self.tr("Множественный выбор"),
            self.tr("- выбранных узлов: {count}").format(count=len(selected_nodes)),
            self.tr("- выбранных связей: {count}").format(count=len(selected_edges)),
            self.tr("- выбранных групп/комментариев: {count}").format(count=len(selected_frames)),
            self.tr("- заблокированных узлов: {count}").format(count=locked_nodes),
            self.tr("- заблокированных групп/комментариев: {count}").format(count=locked_frames),
            "",
        ]
        if selected_nodes:
            lines.append(self.tr("Узлы:"))
            lines.extend(f"- {node.title} ({node.node_type})" for node in selected_nodes[:10])
            if len(selected_nodes) > 10:
                lines.append(self.tr("- ... и ещё {count}").format(count=len(selected_nodes) - 10))
            lines.append("")
        if selected_edges:
            lines.append(self.tr("Связи:"))
            node_by_id = {item.id: item for item in (self._graph_spec.nodes or [])}
            for edge in selected_edges[:10]:
                source = node_by_id.get(edge.source_node_id)
                target = node_by_id.get(edge.target_node_id)
                lines.append(
                    f"- {getattr(source, 'title', edge.source_node_id)}:{edge.source_port_key} -> "
                    f"{getattr(target, 'title', edge.target_node_id)}:{edge.target_port_key}"
                )
            if len(selected_edges) > 10:
                lines.append(self.tr("- ... и ещё {count}").format(count=len(selected_edges) - 10))
        if selected_frames:
            lines.append("")
            lines.append(self.tr("Группы/комментарии:"))
            lines.extend(f"- {frame.title} ({int(frame.size[0])}x{int(frame.size[1])})" for frame in selected_frames[:10])
            if len(selected_frames) > 10:
                lines.append(self.tr("- ... и ещё {count}").format(count=len(selected_frames) - 10))
        lines.append("")
        lines.append(
            self.tr(
                "Используйте меню выделения или шорткаты, чтобы редактировать, группировать, выравнивать, распределять, дублировать или удалять это выделение."
            )
        )
        self.node_details.setPlainText("\n".join(lines).strip())
        self.payload_details.setPlainText(
            self.tr(
                "Множественный выбор не показывает единый общий payload-вид.\n\nВыберите один узел или связь, чтобы смотреть структурированные payload."
            )
        )
        self.payload_browser.clear(
            self.tr("Выберите один узел или связь в потоке CV-методов, чтобы смотреть структурированные таблицы payload.")
        )
        self.selection_preview.clear()
        self.selection_preview.setText(self.tr("Выберите один элемент, чтобы увидеть его предпросмотр"))
        return
    self._apply_selection_bundle_to_widgets(
        self._current_selection_descriptor(),
        details_edit=self.node_details,
        payload_details_edit=self.payload_details,
        payload_browser=self.payload_browser,
        preview_label=self.selection_preview,
        empty_message=self.tr(
            "Ничего не выбрано.\n\nВыберите узел, связь или frame комментария в потоке CV-методов, чтобы посмотреть его."
        ),
        missing_message=self.tr("Выберите узел или связь в потоке CV-методов, чтобы посмотреть структурированные payload."),
    )


def _refresh_selected_payload_details(self) -> None:
    self._apply_selection_bundle_to_widgets(
        self._current_selection_descriptor(),
        details_edit=self.node_details,
        payload_details_edit=self.payload_details,
        payload_browser=self.payload_browser,
        preview_label=self.selection_preview,
        empty_message=self.node_details.toPlainText() or self.tr("Ничего не выбрано."),
        missing_message=self.tr("Выберите узел или связь в потоке CV-методов, чтобы посмотреть структурированные payload."),
    )


def _refresh_selected_preview(self) -> None:
    self._apply_selection_bundle_to_widgets(
        self._current_selection_descriptor(),
        details_edit=self.node_details,
        payload_details_edit=self.payload_details,
        payload_browser=self.payload_browser,
        preview_label=self.selection_preview,
        empty_message=self.node_details.toPlainText() or self.tr("Ничего не выбрано."),
        missing_message=self.tr("Выберите узел или связь в потоке CV-методов, чтобы посмотреть структурированные payload."),
    )


INSPECTOR_METHOD_NAMES = [
    "_build_node_runtime_text_for_visible_step",
    "_build_edge_runtime_text_for_visible_step",
    "_build_node_details_text",
    "_build_edge_details_text",
    "_apply_selection_bundle_to_widgets",
    "_set_preview_label_qimage",
    "_refresh_pinned_actions",
    "_refresh_pinned_inspector",
    "_refresh_pinned_runtime_step_widgets",
    "_refresh_runtime_point_prompt_widgets",
    "_refresh_runtime_preview_widgets",
    "_refresh_selected_node_details",
    "_refresh_selected_payload_details",
    "_refresh_selected_preview",
]


def bind_inspector_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), INSPECTOR_METHOD_NAMES)
