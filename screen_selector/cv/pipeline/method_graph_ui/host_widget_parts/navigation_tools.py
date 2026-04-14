from __future__ import annotations

from PySide6.QtCore import Qt

from ..compiler import compile_graph_spec
from ..graph_runtime import analyze_method_flow_runtime
from ..graph_search import build_graph_search_matches
from ..models import GraphSpec
from ..comment_frames import get_comment_frames
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..validation import analyze_graph_spec
from ..validation_navigator import (
    build_validation_findings,
    count_validation_findings,
    find_next_validation_finding,
)
from .support import bind_methods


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
        self.tr("Следующий блокер ({count})").format(count=blocker_count)
        if blocker_count
        else self.tr("Следующий блокер")
    )
    self.validation_next_warning_btn.setText(
        self.tr("Следующее предупреждение ({count})").format(count=warning_count)
        if warning_count
        else self.tr("Следующее предупреждение")
    )
    self.validation_next_note_btn.setText(
        self.tr("Следующая заметка ({count})").format(count=note_count)
        if note_count
        else self.tr("Следующая заметка")
    )
    if not findings:
        self.validation_focus_label.setText(self.tr("Нет findings проверки"))
        self.validation_focus_details.setPlainText(
            self.tr("Нет findings проверки.\n\nТекущий граф не содержит блокеров, предупреждений или заметок в типизированном отчёте проверки.")
        )
        return
    current = next(
        (item for item in findings if str(item.key or "").strip() == str(self._validation_focus_key or "").strip()),
        None,
    )
    if current is None:
        self.validation_focus_label.setText(
            self.tr("Найденные элементы проверки: blocker={blockers}, warning={warnings}, note={notes}").format(
                blockers=blocker_count,
                warnings=warning_count,
                notes=note_count,
            )
        )
        self.validation_focus_details.setPlainText(
            "\n".join(
                [
                    self.tr("Навигатор проверки"),
                    self.tr("- блокер: {count}").format(count=blocker_count),
                    self.tr("- предупреждение: {count}").format(count=warning_count),
                    self.tr("- заметка: {count}").format(count=note_count),
                    "",
                    self.tr("Используйте кнопки выше, чтобы переходить между типизированными findings проверки."),
                ]
            )
        )
        return
    self._apply_validation_finding_to_widgets(current)


def _apply_validation_finding_to_widgets(self, finding) -> None:
    severity = str(finding.severity or "warning").strip().lower() or "warning"
    severity_title = {
        "blocker": self.tr("Блокер"),
        "warning": self.tr("Предупреждение"),
        "note": self.tr("Заметка"),
    }.get(severity, severity.capitalize())
    target_label = str(finding.title or self.tr("Граф")).strip() or self.tr("Граф")
    if str(finding.target_type or "") == "node" and str(finding.target_id or "").strip():
        self.validation_focus_label.setText(self.tr("{severity}: {title}").format(severity=severity_title, title=target_label))
    else:
        self.validation_focus_label.setText(self.tr("{severity}: finding уровня графа").format(severity=severity_title))
    lines = [
        self.tr("Фокус проверки"),
        self.tr("- severity: {severity}").format(severity=severity),
        self.tr("- target: {target}").format(target=target_label),
        self.tr("- target type: {type}").format(type=finding.target_type or self.tr("graph")),
    ]
    if str(finding.target_id or "").strip():
        lines.append(self.tr("- target id: {id}").format(id=finding.target_id))
    lines.extend(
        [
            "",
            self.tr("Сообщение:"),
            str(finding.message or "").strip() or self.tr("н/д"),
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
        self.set_status_message(self.tr("Нет более поздних findings типа {severity}").format(severity=normalized_severity))
        return
    self._validation_focus_key = str(finding.key or "").strip() or None
    if str(finding.target_type or "") == "node" and str(finding.target_id or "").strip():
        self.graph_view.select_node(str(finding.target_id or ""))
        self.inspectors_tabs.setCurrentIndex(0)
    else:
        self.graph_view.select_items()
    self._apply_validation_finding_to_widgets(finding)
    self.set_status_message(
        self.tr("Сфокусировано на {severity}: {title}").format(severity=normalized_severity, title=finding.title)
        if str(finding.title or "").strip()
        else self.tr("Сфокусировано: {severity}").format(severity=normalized_severity)
    )


def _focus_graph_search_input(self) -> None:
    self.graph_search_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
    self.graph_search_input.selectAll()


def _refresh_graph_search(self, *, validation=None) -> None:
    query = str(self.graph_search_input.text() or "").strip()
    if validation is None:
        validation = self._last_validation_report or analyze_graph_spec(self._graph_spec)
    snapshot = self._runtime_snapshot()
    matches = build_graph_search_matches(self._graph_spec, validation, snapshot, query)
    self._graph_search_matches = matches
    if not query:
        self._graph_search_index = None
        self.graph_search_prev_btn.setEnabled(False)
        self.graph_search_next_btn.setEnabled(False)
        self.graph_search_count_label.setText(self.tr("Поиск не выполнен"))
        self.graph_search_details.setPlainText(
            "Graph Search\n\n"
            "Use free text or filters like:\n"
            "- kind:mask\n"
            "- state:error\n"
            "- severity:blocker\n"
            "- warning:fallback\n"
            "- role:control\n"
            "- exec:point_prompt"
        )
        return
    if not matches:
        self._graph_search_index = None
        self.graph_search_prev_btn.setEnabled(False)
        self.graph_search_next_btn.setEnabled(False)
        self.graph_search_count_label.setText(self.tr("0 совпадений"))
        self.graph_search_details.setPlainText(
            self.tr("Совпадений по графу не найдено для:\n{query}\n\n").format(query=query)
            + self.tr("Попробуйте свободный текст, фрагменты названия/типа или фильтры вроде `kind:mask` и `severity:warning`.")
        )
        return
    if self._graph_search_index is None or self._graph_search_index >= len(matches):
        self._graph_search_index = 0
    self.graph_search_prev_btn.setEnabled(len(matches) > 1)
    self.graph_search_next_btn.setEnabled(True)
    self._apply_graph_search_match_to_widgets(matches[self._graph_search_index])
    self.graph_search_count_label.setText(f"{self._graph_search_index + 1}/{len(matches)} matches")


def _apply_graph_search_match_to_widgets(self, match) -> None:
    self.graph_search_details.setPlainText(
        "\n".join(
            [
                "Graph Search Match",
                f"- node: {match.title}",
                f"- type: {match.node_type}",
                f"- node id: {match.node_id}",
                "",
                "Reasons:",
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
        self.tr("{current}/{total} совпадений").format(
            current=normalized_index + 1,
            total=len(self._graph_search_matches),
        )
    )
    self.set_status_message(self.tr("Поиск по графу сфокусирован на {title}").format(title=match.title))


def _focus_next_graph_search_match(self) -> None:
    if not self._graph_search_matches:
        self.set_status_message(self.tr("Совпадений по графу не найдено"))
        return
    if self._graph_search_index is None:
        self._focus_graph_search_match(0)
        return
    self._focus_graph_search_match((self._graph_search_index + 1) % len(self._graph_search_matches))


def _focus_previous_graph_search_match(self) -> None:
    if not self._graph_search_matches:
        self.set_status_message(self.tr("Совпадений по графу не найдено"))
        return
    if self._graph_search_index is None:
        self._focus_graph_search_match(len(self._graph_search_matches) - 1)
        return
    self._focus_graph_search_match((self._graph_search_index - 1) % len(self._graph_search_matches))


def _on_graph_search_changed(self, _text: str) -> None:
    self._graph_search_index = None
    self._refresh_graph_search(validation=self._last_validation_report)


def _apply_history_snapshot(self, spec: GraphSpec | None, *, status_message: str) -> None:
    if spec is None:
        return
    self._graph_spec = spec
    self._apply_node_layout_defaults_to_graph()
    self.graph_view.set_graph_spec(self._graph_spec)
    self.set_status_message(status_message)
    self.refresh_view()
    self.changed.emit()


def _refresh_state_label(self, *, validation=None, plan=None) -> None:
    if validation is None:
        validation = analyze_graph_spec(self._graph_spec)
    if plan is None:
        plan = compile_graph_spec(self._graph_spec)
    runtime = analyze_method_flow_runtime(self._graph_spec)
    locked_nodes = sum(1 for node in (self._graph_spec.nodes or []) if is_graph_node_locked(node))
    locked_frames = sum(1 for frame in get_comment_frames(self._graph_spec) if is_comment_frame_locked(frame))
    chunks = [
        self.tr("узлы={count}").format(count=len(self._graph_spec.nodes or [])),
        self.tr("связи={count}").format(count=len(self._graph_spec.edges or [])),
        self.tr("группы={count}").format(count=len(get_comment_frames(self._graph_spec))),
        self.tr("в порядке") if validation.compatible else self.tr("есть проблемы"),
    ]
    if locked_nodes or locked_frames:
        chunks.append(self.tr("заблокировано={count}").format(count=locked_nodes + locked_frames))
    if runtime.executable:
        chunks.append(self.tr("готов к runtime"))
    elif runtime.requires_point_prompt:
        chunks.append(self.tr("ожидает point-prompt"))
    if plan.linear_pipeline_exportable:
        chunks.append(self.tr("экспортируем в линейный"))
    if self._status_message:
        chunks.append(self._status_message)
    self.state_label.setText(" | ".join(chunks))


NAVIGATION_METHOD_NAMES = [
    "_refresh_validation_navigator",
    "_apply_validation_finding_to_widgets",
    "_jump_to_next_validation_finding",
    "_focus_graph_search_input",
    "_refresh_graph_search",
    "_apply_graph_search_match_to_widgets",
    "_focus_graph_search_match",
    "_focus_next_graph_search_match",
    "_focus_previous_graph_search_match",
    "_on_graph_search_changed",
    "_apply_history_snapshot",
    "_refresh_state_label",
]


def bind_navigation_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), NAVIGATION_METHOD_NAMES)
