from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QPlainTextEdit

from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..payload_browser import StructuredPayloadBrowser
from ..payload_inspector import (
    build_edge_payload_text,
    build_node_payload_text,
    get_edge_payload_preview_qimg,
    get_edge_payload_tables,
    get_node_image_payload_preview_pair,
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

logger = logging.getLogger(__name__)


class MethodFlowInspectorMethods:
    """Methods composed explicitly into the processing-graph host."""
    def _build_node_runtime_text_for_visible_step(self, node_id: str) -> str:
        trace, _edge_payloads, _current_entry, _normalized_index = self._visible_runtime_bundle()
        target_id = str(node_id or "").strip()
        if not target_id:
            return ""
        entry = next((item for item in reversed(trace) if str(item.get("id") or "") == target_id), None)
        if entry is None:
            if self._runtime_step_index is not None:
                return QCoreApplication.translate('MethodFlowInspectorTools', "runtime: этот узел ещё не выполнялся на текущем шаге")
            return build_node_runtime_text(self._panel, target_id)

        lines = [
            QCoreApplication.translate('MethodFlowInspectorTools', "runtime:"),
            QCoreApplication.translate('MethodFlowInspectorTools', "- роль: {value}").format(value=entry.get("trace_role") or "node"),
        ]
        runtime_state = str(entry.get("runtime_state") or "").strip()
        if runtime_state:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- состояние: {value}").format(value=runtime_state))
        runtime_summary = str(entry.get("runtime_summary") or "").strip()
        if runtime_summary:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- сводка: {value}").format(value=runtime_summary))
        exec_mode = str(entry.get("exec_mode") or "").strip()
        if exec_mode:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- режим исполнения: {value}").format(value=exec_mode))
        if entry.get("ms") is not None:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- длительность: {value} мс").format(value=entry.get("ms")))
        if entry.get("mask_cov") is not None:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- покрытие mask: {value}").format(value=entry.get("mask_cov")))
        debug = dict(entry.get("debug") or {})
        if "condition" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- условие: {value}").format(value=debug.get("condition")))
        if "selected_branch" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- выбранная ветка: {value}").format(value=debug.get("selected_branch")))
        if "used_fallback" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- использован fallback: {value}").format(value=debug.get("used_fallback")))
        if "selected_branch_missing" in debug:
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- выбранная ветка пуста: {value}").format(
                    value=debug.get("selected_branch_missing")
                )
            )
        if "alternate_branch_connected" in debug:
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- противоположная ветка подключена: {value}").format(
                    value=debug.get("alternate_branch_connected")
                )
            )
        if "merge_policy" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- политика merge: {value}").format(value=debug.get("merge_policy")))
        if "point_prompt" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- point prompt: {value}").format(value=debug.get("point_prompt")))
        if "value" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- значение: {value}").format(value=debug.get("value")))
        state_reason = str(entry.get("state_reason") or "").strip()
        if state_reason:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- причина: {value}").format(value=state_reason))
        warnings = list(entry.get("warnings") or [])
        if warnings:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- предупреждения:"))
            lines.extend(QCoreApplication.translate('MethodFlowInspectorTools', "  {warning}").format(warning=warning) for warning in warnings)
        if self._runtime_step_index is not None:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- пошаговый просмотр: шаг {index}").format(index=int(entry.get("idx") or 0)))
        return "\n".join(lines)


    def _build_edge_runtime_text_for_visible_step(self, edge_id: str) -> str:
        _trace, edge_payloads, _current_entry, _normalized_index = self._visible_runtime_bundle()
        target_id = str(edge_id or "").strip()
        if not target_id:
            return ""
        entry = next((item for item in edge_payloads if str(item.get("id") or "") == target_id), None)
        if entry is None:
            if self._runtime_step_index is not None:
                return QCoreApplication.translate('MethodFlowInspectorTools', "runtime: эта связь ещё не несла payload на текущем шаге")
            return build_edge_runtime_text(self._panel, target_id)
        lines = [
            QCoreApplication.translate('MethodFlowInspectorTools', "runtime:"),
            QCoreApplication.translate('MethodFlowInspectorTools', "- состояние: {value}").format(value=entry.get("state") or "unknown"),
            QCoreApplication.translate('MethodFlowInspectorTools', "- активна: {value}").format(value=bool(entry.get("active", True))),
            QCoreApplication.translate('MethodFlowInspectorTools', "- тип payload: {value}").format(value=entry.get("kind") or "unknown"),
            QCoreApplication.translate('MethodFlowInspectorTools', "- сводка: {value}").format(value=entry.get("summary") or "n/a"),
        ]
        if entry.get("branch"):
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- ветка: {value}").format(value=entry.get("branch")))
        if entry.get("reason"):
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- причина: {value}").format(value=entry.get("reason")))
        debug = dict(entry.get("debug") or {})
        if "shape" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- форма: {value}").format(value=debug.get("shape")))
        if "dtype" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- тип данных: {value}").format(value=debug.get("dtype")))
        if "coverage" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- покрытие: {value}").format(value=debug.get("coverage")))
        if "nonzero" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- nonzero: {value}").format(value=debug.get("nonzero")))
        if "count" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- количество: {value}").format(value=debug.get("count")))
        if "length" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- длина: {value}").format(value=debug.get("length")))
        if "point_prompt" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- point prompt: {value}").format(value=debug.get("point_prompt")))
        if "value" in debug:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- значение: {value}").format(value=debug.get("value")))
        if entry.get("preview_qimg") is not None:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- предпросмотр: доступен"))
        if self._runtime_step_index is not None:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- пошаговый просмотр: виден на текущем шаге"))
        return "\n".join(lines)


    def _build_node_details_text(self, node) -> str:
        snapshot = getattr(self, "_analysis_snapshot", None)
        validation = snapshot.validation if snapshot is not None else analyze_graph_spec(self._graph_spec)
        node_report = validation.node_reports.get(node.id)
        lines = [
            QCoreApplication.translate('MethodFlowInspectorTools', "Название: {value}").format(value=node.title),
            QCoreApplication.translate('MethodFlowInspectorTools', "Тип: {value}").format(value=node.node_type),
            QCoreApplication.translate('MethodFlowInspectorTools', "Роль: {value}").format(value=str(getattr(node.role, "value", node.role) or "")),
            QCoreApplication.translate('MethodFlowInspectorTools', "Включён: {value}").format(value=bool(node.enabled)),
            QCoreApplication.translate('MethodFlowInspectorTools', "Позиция: ({x:.1f}, {y:.1f})").format(x=node.position[0], y=node.position[1]),
            "",
            QCoreApplication.translate('MethodFlowInspectorTools', "Входы:"),
        ]
        if node.inputs:
            lines.extend(
                QCoreApplication.translate('MethodFlowInspectorTools', "- {key}: {kind}{optional}").format(
                    key=port.key,
                    kind=port.kind,
                    optional=QCoreApplication.translate('MethodFlowInspectorTools', " (необязательный)") if port.optional else "",
                )
                for port in node.inputs
            )
        else:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- нет"))
        lines.append("")
        lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Выходы:"))
        if node.outputs:
            lines.extend(
                QCoreApplication.translate('MethodFlowInspectorTools', "- {key}: {kind}{optional}").format(
                    key=port.key,
                    kind=port.kind,
                    optional=QCoreApplication.translate('MethodFlowInspectorTools', " (необязательный)") if port.optional else "",
                )
                for port in node.outputs
            )
        else:
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- нет"))
        if node.params:
            lines.append("")
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Параметры:"))
            for key, value in sorted(node.params.items()):
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- {key} = {value!r}").format(key=key, value=value))
        if node_report is not None:
            lines.append("")
            lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Контракт:"))
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- доступные входы: ")
                + (
                    ", ".join(sorted(str(item) for item in (getattr(node_report, "available_inputs", set()) or set())))
                    or QCoreApplication.translate('MethodFlowInspectorTools', "нет")
                )
            )
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- обязательные входы: ")
                + (
                    ", ".join(sorted(str(item) for item in (getattr(node_report, "required_inputs", set()) or set())))
                    or QCoreApplication.translate('MethodFlowInspectorTools', "нет")
                )
            )
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- необязательные входы: ")
                + (
                    ", ".join(sorted(str(item) for item in (getattr(node_report, "optional_inputs", set()) or set())))
                    or QCoreApplication.translate('MethodFlowInspectorTools', "нет")
                )
            )
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools', "- выходы: ")
                + (
                    ", ".join(sorted(str(item) for item in (getattr(node_report, "outputs", set()) or set())))
                    or QCoreApplication.translate('MethodFlowInspectorTools', "нет")
                )
            )
            if getattr(node_report, "stale_inputs", None):
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Устаревающие входы:"))
                lines.extend(
                    QCoreApplication.translate('MethodFlowInspectorTools', "- {kind}").format(kind=kind)
                    for kind in sorted(str(item) for item in (node_report.stale_inputs or set()))
                )
            if getattr(node_report, "invalidates", None):
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Устаревает:"))
                lines.extend(
                    QCoreApplication.translate('MethodFlowInspectorTools', "- {kind}").format(kind=kind)
                    for kind in sorted(str(item) for item in (node_report.invalidates or set()))
                )
            if node_report.issues:
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Проблемы:"))
                lines.extend(QCoreApplication.translate('MethodFlowInspectorTools', "- {issue}").format(issue=issue) for issue in node_report.issues)
            if node_report.warnings:
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Предупреждения:"))
                lines.extend(QCoreApplication.translate('MethodFlowInspectorTools', "- {warning}").format(warning=warning) for warning in node_report.warnings)
            if node_report.notes:
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Заметки:"))
                lines.extend(QCoreApplication.translate('MethodFlowInspectorTools', "- {note}").format(note=note) for note in node_report.notes)
            if getattr(node_report, "adapter_suggestions", None):
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Предложенные исправления:"))
                lines.extend(
                    QCoreApplication.translate('MethodFlowInspectorTools', "- {item}").format(item=item)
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
            QCoreApplication.translate('MethodFlowInspectorTools', "Связь: {source}:{source_port} -> {target}:{target_port}").format(
                source=getattr(source, "title", edge.source_node_id),
                source_port=edge.source_port_key,
                target=getattr(target, "title", edge.target_node_id),
                target_port=edge.target_port_key,
            ),
            QCoreApplication.translate('MethodFlowInspectorTools', "ID: {value}").format(value=edge.id),
            QCoreApplication.translate('MethodFlowInspectorTools', "Включена: {value}").format(value=bool(edge.enabled)),
        ]
        runtime_text = self._build_edge_runtime_text_for_visible_step(str(edge.id or ""))
        if runtime_text:
            lines.append("")
            lines.append(runtime_text)
        return "\n".join(lines)


    def _preview_base_titles(self) -> dict[str, str]:
        cached = getattr(self, "_selection_preview_base_titles", None)
        if isinstance(cached, dict):
            return cached
        titles = {
            "current": str(self.current_preview_title.text() or ""),
            "pinned": str(self.pinned_preview_title.text() or ""),
        }
        self._selection_preview_base_titles = titles
        return titles


    def _restore_selection_preview_titles(self, *, current: bool = True, pinned: bool = True) -> None:
        titles = self._preview_base_titles()
        if current:
            self.current_preview_title.setText(str(titles.get("current") or ""))
        if pinned:
            self.pinned_preview_title.setText(str(titles.get("pinned") or ""))


    def _current_selection_image_pair_preview(self):
        if getattr(self, "_pinned_selection", None) is not None:
            return None
        descriptor = self._current_selection_descriptor()
        kind, item = self._resolve_selection_descriptor(descriptor)
        if kind != "node" or item is None:
            return None
        return get_node_image_payload_preview_pair(self._panel, str(item.id or ""))


    def _apply_current_selection_image_pair_preview(self) -> bool:
        pair = self._current_selection_image_pair_preview()
        if pair is None:
            return False
        input_port = str(getattr(pair, "input_port_key", "") or "image")
        output_port = str(getattr(pair, "output_port_key", "") or "image")
        self.current_preview_title.setText(f"{QCoreApplication.translate('MethodFlowInspectorTools', 'Входы:')} {input_port}")
        self.pinned_preview_title.setText(f"{QCoreApplication.translate('MethodFlowInspectorTools', 'Выходы:')} {output_port}")
        self._set_preview_label_qimage(
            self.selection_preview,
            pair.input_qimg,
            empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Нет предпросмотра для текущего инспектора"),
        )
        self._set_preview_label_qimage(
            self.pinned_preview,
            pair.output_qimg,
            empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Нет предпросмотра для текущего инспектора"),
        )
        browser = getattr(self, "payload_browser", None)
        if isinstance(browser, StructuredPayloadBrowser):
            browser.set_default_preview(pair.input_qimg)
        return True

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
        if getattr(payload_browser, "_inspection_preview_target", None) is not preview_label:
            payload_browser._inspection_preview_target = preview_label
            payload_browser.previewChanged.connect(
                lambda qimg, target=preview_label: self._set_preview_label_qimage(
                    target, qimg,
                    empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Нет предпросмотра для текущего инспектора"),
                )
            )
        kind, item = self._resolve_selection_descriptor(descriptor)
        if not kind or item is None:
            details_edit.setPlainText(str(empty_message or "").strip())
            payload_details_edit.setPlainText(str(missing_message or "").strip())
            payload_browser.clear(QCoreApplication.translate('MethodFlowInspectorTools', "Для этого инспектора нет доступного payload."))
            self._set_preview_label_qimage(preview_label, None, empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Предпросмотр недоступен"))
            return

        qimg = None
        if kind == "node":
            details_edit.setPlainText(self._build_node_details_text(item))
            payload_details_edit.setPlainText(build_node_payload_text(self._panel, str(item.id or "")))
            payload_browser.set_tables(
                get_node_payload_tables(self._panel, str(item.id or "")),
                empty_message=QCoreApplication.translate('MethodFlowInspectorTools', "У этого узла нет структурированных таблиц payload в последнем runtime-снимке."),
            )
            qimg = get_node_payload_preview_qimg(self._panel, str(item.id or ""))
        elif kind == "edge":
            details_edit.setPlainText(self._build_edge_details_text(item))
            payload_details_edit.setPlainText(build_edge_payload_text(self._panel, str(item.id or "")))
            payload_browser.set_tables(
                get_edge_payload_tables(self._panel, str(item.id or "")),
                empty_message=QCoreApplication.translate('MethodFlowInspectorTools', "У этой связи нет структурированных таблиц payload в последнем runtime-снимке."),
            )
            qimg = get_edge_payload_preview_qimg(self._panel, str(item.id or ""))
        elif kind == "frame":
            details_edit.setPlainText(self._build_frame_details_text(item))
            payload_details_edit.setPlainText(
                QCoreApplication.translate('MethodFlowInspectorTools',
                    "Комментарии/группы не несут runtime-payload.\n\nИспользуйте их, чтобы визуально группировать и помечать части схемы обработки."
                )
            )
            payload_browser.clear(QCoreApplication.translate('MethodFlowInspectorTools', "Комментарии/группы не показывают структурированные таблицы payload."))
            self._set_preview_label_qimage(
                preview_label,
                None,
                empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "У комментариев/групп нет предпросмотра payload"),
            )
            return

        payload_browser.set_default_preview(qimg)

    def _set_preview_label_qimage(self, preview_label: QLabel, qimg, *, empty_text: str) -> None:
        if qimg is None:
            preview_label.clear()
            preview_label.setText(str(empty_text or QCoreApplication.translate('MethodFlowInspectorTools', "Предпросмотр недоступен")))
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
            preview_label.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Предпросмотр недоступен"))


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
            empty_message=QCoreApplication.translate('MethodFlowInspectorTools',
                "Нет закреплённого элемента.\n\nИспользуйте «Закрепить текущее», чтобы держать здесь узел, связь или frame комментария для сравнения."
            ),
            missing_message=QCoreApplication.translate('MethodFlowInspectorTools', "Закрепите узел или связь, чтобы просматривать здесь их структурированные payload."),
        )
        if descriptor is None:
            if self._apply_current_selection_image_pair_preview():
                return
            self._restore_selection_preview_titles(pinned=True, current=False)


    def _refresh_pinned_runtime_step_widgets(self) -> None:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        current_entry = dict(trace[normalized] or {}) if normalized is not None and normalized < len(trace) else None
        pinned = dict(self._pinned_runtime_step or {})
        if not pinned:
            self.runtime_pinned_step_label.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг отсутствует"))
            self.runtime_pinned_details.setPlainText(
                QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг отсутствует.\n\n")
                + QCoreApplication.translate('MethodFlowInspectorTools', "Выберите конкретный шаг выполнения и нажмите «Закрепить шаг», чтобы держать его здесь для сравнения.")
            )
            self.runtime_pinned_preview_title.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг"))
            self._set_preview_label_qimage(
                self.runtime_pinned_preview,
                None,
                empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Запустите граф обработки хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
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
                QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг {index}/{total}: {title}").format(
                    index=int(pinned_index) + 1,
                    total=int(pinned_trace_len),
                    title=pinned_title,
                )
            )
            self.runtime_pinned_preview_title.setText(
                QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг {index}: {title}").format(index=int(pinned_index) + 1, title=pinned_title)
            )
        else:
            self.runtime_pinned_step_label.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Закреплено: {title}").format(title=pinned_title))
            self.runtime_pinned_preview_title.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг: {title}").format(title=pinned_title))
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
            empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Запустите граф обработки хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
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
            self.runtime_current_preview_title.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Текущий шаг"))
            self._set_preview_label_qimage(
                self.runtime_current_preview,
                None,
                empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Запустите граф обработки хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
            )
            if self._pinned_runtime_step is None:
                self.runtime_pinned_preview_title.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Закреплённый шаг"))
                self._set_preview_label_qimage(
                    self.runtime_pinned_preview,
                    None,
                    empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Запустите граф обработки хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
                )
            return

        if normalized is None:
            current_index = len(trace) - 1
            current_entry = dict(trace[current_index] or {})
            current_title = str(current_entry.get("title") or current_entry.get("type") or "Latest step")
            self.runtime_current_preview_title.setText(
                QCoreApplication.translate('MethodFlowInspectorTools', "Последний шаг {index}: {title} (полный вид)").format(
                    index=current_index + 1,
                    title=current_title,
                )
            )
        else:
            current_index = normalized
            current_entry = dict(trace[current_index] or {})
            current_title = str(current_entry.get("title") or current_entry.get("type") or QCoreApplication.translate('MethodFlowInspectorTools', "Текущий шаг"))
            self.runtime_current_preview_title.setText(
                QCoreApplication.translate('MethodFlowInspectorTools', "Текущий шаг {index}: {title}").format(index=current_index + 1, title=current_title)
            )
        self._set_preview_label_qimage(
            self.runtime_current_preview,
            extract_runtime_step_preview_qimg(current_entry),
            empty_text=QCoreApplication.translate('MethodFlowInspectorTools', "Запустите граф обработки хотя бы один раз, чтобы просматривать runtime-предпросмотры"),
        )


    def _refresh_selected_node_details(self) -> None:
        self._restore_selection_preview_titles(current=True, pinned=not bool(getattr(self, "_pinned_selection", None)))
        selected_nodes = self.graph_view.get_selected_nodes()
        selected_edges = self.graph_view.get_selected_edges()
        selected_frames = self.graph_view.get_selected_comment_frames()
        selected_fix_candidates = []
        if len(selected_nodes) == 1 and not selected_edges and not selected_frames:
            selected_fix_candidates = self._suggested_fix_candidates_for_node(str(getattr(selected_nodes[0], "id", "") or ""))
        self.apply_suggested_fix_btn.setEnabled(bool(selected_fix_candidates))
        self.apply_suggested_fix_btn.setToolTip(
            (
                QCoreApplication.translate('MethodFlowInspectorTools', "Для выбранного узла доступно {count} типизированных исправлений-адаптеров.").format(
                    count=len(selected_fix_candidates)
                )
                if selected_fix_candidates
                else QCoreApplication.translate('MethodFlowInspectorTools',
                    "Выберите один узел с семантическими предупреждениями об устаревших данных, чтобы применить предложенное исправление."
                )
            )
        )
        if len(selected_nodes) + len(selected_edges) + len(selected_frames) > 1:
            locked_nodes = sum(1 for node in selected_nodes if is_graph_node_locked(node))
            locked_frames = sum(1 for frame in selected_frames if is_comment_frame_locked(frame))
            lines = [
                QCoreApplication.translate('MethodFlowInspectorTools', "Множественный выбор"),
                QCoreApplication.translate('MethodFlowInspectorTools', "- выбранных узлов: {count}").format(count=len(selected_nodes)),
                QCoreApplication.translate('MethodFlowInspectorTools', "- выбранных связей: {count}").format(count=len(selected_edges)),
                QCoreApplication.translate('MethodFlowInspectorTools', "- выбранных групп/комментариев: {count}").format(count=len(selected_frames)),
                QCoreApplication.translate('MethodFlowInspectorTools', "- заблокированных узлов: {count}").format(count=locked_nodes),
                QCoreApplication.translate('MethodFlowInspectorTools', "- заблокированных групп/комментариев: {count}").format(count=locked_frames),
                "",
            ]
            if selected_nodes:
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Узлы:"))
                lines.extend(f"- {node.title} ({node.node_type})" for node in selected_nodes[:10])
                if len(selected_nodes) > 10:
                    lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- ... и ещё {count}").format(count=len(selected_nodes) - 10))
                lines.append("")
            if selected_edges:
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Связи:"))
                node_by_id = {item.id: item for item in (self._graph_spec.nodes or [])}
                for edge in selected_edges[:10]:
                    source = node_by_id.get(edge.source_node_id)
                    target = node_by_id.get(edge.target_node_id)
                    lines.append(
                        f"- {getattr(source, 'title', edge.source_node_id)}:{edge.source_port_key} -> "
                        f"{getattr(target, 'title', edge.target_node_id)}:{edge.target_port_key}"
                    )
                if len(selected_edges) > 10:
                    lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- ... и ещё {count}").format(count=len(selected_edges) - 10))
            if selected_frames:
                lines.append("")
                lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "Группы/комментарии:"))
                lines.extend(f"- {frame.title} ({int(frame.size[0])}x{int(frame.size[1])})" for frame in selected_frames[:10])
                if len(selected_frames) > 10:
                    lines.append(QCoreApplication.translate('MethodFlowInspectorTools', "- ... и ещё {count}").format(count=len(selected_frames) - 10))
            lines.append("")
            lines.append(
                QCoreApplication.translate('MethodFlowInspectorTools',
                    "Используйте меню выделения или шорткаты, чтобы редактировать, группировать, выравнивать, распределять, дублировать или удалять это выделение."
                )
            )
            self.node_details.setPlainText("\n".join(lines).strip())
            self.payload_details.setPlainText(
                QCoreApplication.translate('MethodFlowInspectorTools',
                    "Множественный выбор не показывает единый общий payload-вид.\n\nВыберите один узел или связь, чтобы смотреть структурированные payload."
                )
            )
            self.payload_browser.clear(
                QCoreApplication.translate('MethodFlowInspectorTools', "Выберите один узел или связь в графе обработки, чтобы посмотреть структурированные таблицы данных.")
            )
            self.selection_preview.clear()
            self.selection_preview.setText(QCoreApplication.translate('MethodFlowInspectorTools', "Выберите один элемент, чтобы увидеть его предпросмотр"))
            if getattr(self, "_pinned_selection", None) is None:
                self._refresh_pinned_inspector()
            return
        self._apply_selection_bundle_to_widgets(
            self._current_selection_descriptor(),
            details_edit=self.node_details,
            payload_details_edit=self.payload_details,
            payload_browser=self.payload_browser,
            preview_label=self.selection_preview,
            empty_message=QCoreApplication.translate('MethodFlowInspectorTools',
                "Ничего не выбрано.\n\nВыберите узел, связь или рамку комментария в графе обработки, чтобы посмотреть его."
            ),
            missing_message=QCoreApplication.translate('MethodFlowInspectorTools', "Выберите узел или связь в графе обработки, чтобы посмотреть структурированные данные."),
        )
        if not self._apply_current_selection_image_pair_preview() and getattr(self, "_pinned_selection", None) is None:
            self._refresh_pinned_inspector()


    def _refresh_selected_payload_details(self) -> None:
        self._apply_selection_bundle_to_widgets(
            self._current_selection_descriptor(),
            details_edit=self.node_details,
            payload_details_edit=self.payload_details,
            payload_browser=self.payload_browser,
            preview_label=self.selection_preview,
            empty_message=self.node_details.toPlainText() or QCoreApplication.translate('MethodFlowInspectorTools', "Ничего не выбрано."),
            missing_message=QCoreApplication.translate('MethodFlowInspectorTools', "Выберите узел или связь в графе обработки, чтобы посмотреть структурированные данные."),
        )


    def _refresh_selected_preview(self) -> None:
        self._apply_selection_bundle_to_widgets(
            self._current_selection_descriptor(),
            details_edit=self.node_details,
            payload_details_edit=self.payload_details,
            payload_browser=self.payload_browser,
            preview_label=self.selection_preview,
            empty_message=self.node_details.toPlainText() or QCoreApplication.translate('MethodFlowInspectorTools', "Ничего не выбрано."),
            missing_message=QCoreApplication.translate('MethodFlowInspectorTools', "Выберите узел или связь в графе обработки, чтобы посмотреть структурированные данные."),
        )
