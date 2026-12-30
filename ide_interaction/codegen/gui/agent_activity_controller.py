from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from PySide6.QtWidgets import QLabel, QListWidget, QTextEdit


_CHECKLIST_RE = re.compile(r"^\s*[-*+]\s+\[(?P<mark>[ xX])\]\s+(?P<body>.+?)\s*$")
_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[-*+]|(?:\d+|[A-Za-zА-Яа-я])[\.\)])\s+(?P<body>.+?)\s*$"
)
_PLAN_HEADING_RE = re.compile(
    r"^\s{0,3}(?:#+\s*)?(?:plan|execution plan|todo|next steps|implementation plan|план|план действий|план работ|шаги)\s*:?\s*$",
    re.IGNORECASE,
)
_FENCED_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)


class AgentActivityController:
    """Owns the agent plan/step state and its two read-only IDE surfaces."""

    def __init__(
        self,
        *,
        plan_list: QListWidget,
        plan_preview: QTextEdit,
        plan_summary_label: QLabel,
        tasks_list: QListWidget,
        task_preview: QTextEdit,
        tasks_summary_label: QLabel,
        translate: Callable[[str], str],
        save_state: Callable[[], None],
        show_plan_tab: Callable[[], None],
        show_tasks_tab: Callable[[], None],
    ) -> None:
        self._plan_list = plan_list
        self._plan_preview = plan_preview
        self._plan_summary_label = plan_summary_label
        self._tasks_list = tasks_list
        self._task_preview = task_preview
        self._tasks_summary_label = tasks_summary_label
        self._translate = translate
        self._save_state = save_state
        self._show_plan_tab = show_plan_tab
        self._show_tasks_tab = show_tasks_tab

        self._plan_item_counter = 0
        self._plan_item_ids: list[str] = []
        self._plan_items: dict[str, dict[str, Any]] = {}
        self._plan_raw_text = ""
        self._plan_source = ""
        self._step_counter = 0
        self._step_ids: list[str] = []
        self._steps: dict[str, dict[str, Any]] = {}

    def initialize(self) -> None:
        self._plan_list.currentRowChanged.connect(self._on_plan_row_changed)
        self._tasks_list.currentRowChanged.connect(self._on_step_row_changed)
        self._refresh_plan_list()
        self._refresh_steps_list()

    def plan_snapshot(self) -> dict[str, Any]:
        return {
            "raw_text": self._plan_raw_text,
            "source": self._plan_source,
            "items": [dict(self._plan_items[item_id]) for item_id in self._plan_item_ids],
        }

    def steps_snapshot(self) -> list[dict[str, Any]]:
        return [dict(self._steps[step_id]) for step_id in self._step_ids]

    def restore(
        self,
        *,
        agent_plan: Mapping[str, Any] | None,
        agent_steps: Iterable[Mapping[str, Any]],
    ) -> None:
        plan = dict(agent_plan or {})
        items = plan.get("items")
        self._set_plan(
            items if isinstance(items, (list, tuple)) else (),
            raw_text=str(plan.get("raw_text") or ""),
            source=str(plan.get("source") or ""),
            persist=False,
            reveal=False,
        )
        self._set_steps(agent_steps, persist=False, reveal=False)

    def replace_plan(
        self,
        items: Iterable[Mapping[str, Any]] | None,
        *,
        raw_text: str = "",
        source: str = "",
        reveal: bool = False,
    ) -> None:
        self._set_plan(
            items or (),
            raw_text=raw_text,
            source=source,
            persist=True,
            reveal=reveal,
        )

    def replace_plan_from_response(
        self,
        text: str,
        *,
        steps: Iterable[Mapping[str, Any]] | None = None,
        reveal: bool = False,
    ) -> None:
        items, raw_text, source = self._extract_plan_from_message(text)
        if not items:
            items, raw_text, source = self._derive_plan_from_steps(steps)
        self.replace_plan(
            items,
            raw_text=raw_text,
            source=source,
            reveal=reveal,
        )

    def replace_steps(
        self,
        steps: Iterable[Mapping[str, Any]] | None,
        *,
        reveal: bool = False,
    ) -> None:
        self._set_steps(steps or (), persist=True, reveal=reveal)

    def _set_plan(
        self,
        items: Iterable[Mapping[str, Any]],
        *,
        raw_text: str,
        source: str,
        persist: bool,
        reveal: bool,
    ) -> None:
        self._plan_item_counter = 0
        self._plan_item_ids = []
        self._plan_items = {}
        self._plan_raw_text = str(raw_text or "").strip()
        self._plan_source = str(source or "").strip()
        for raw in items:
            if not isinstance(raw, Mapping):
                continue
            text = self._normalize_plan_item_text(str(raw.get("text") or ""))
            if not text:
                continue
            self._plan_item_counter += 1
            plan_id = f"p{self._plan_item_counter}"
            self._plan_items[plan_id] = {
                "id": plan_id,
                "index": self._plan_item_counter,
                "text": text,
                "done": bool(raw.get("done")),
            }
            self._plan_item_ids.append(plan_id)
        first_id = self._plan_item_ids[0] if self._plan_item_ids else None
        self._refresh_plan_list(select_id=first_id)
        if persist:
            self._save_state()
        if reveal and self._plan_item_ids:
            self._show_plan_tab()

    def _set_steps(
        self,
        steps: Iterable[Mapping[str, Any]],
        *,
        persist: bool,
        reveal: bool,
    ) -> None:
        self._step_counter = 0
        self._step_ids = []
        self._steps = {}
        for raw in steps:
            if not isinstance(raw, Mapping):
                continue
            self._step_counter += 1
            step_id = f"s{self._step_counter}"
            self._steps[step_id] = {
                "id": step_id,
                "index": self._step_counter,
                "kind": str(raw.get("kind") or "").strip(),
                "tool_name": str(raw.get("tool_name") or "").strip(),
                "summary": str(raw.get("summary") or "").strip(),
                "status": str(raw.get("status") or "done").strip(),
                "notes": str(raw.get("notes") or "").strip(),
                "source": str(raw.get("source") or "").strip(),
            }
            self._step_ids.append(step_id)
        first_id = self._step_ids[0] if self._step_ids else None
        self._refresh_steps_list(select_id=first_id)
        if persist:
            self._save_state()
        if reveal and self._step_ids:
            self._show_tasks_tab()

    def _refresh_plan_list(self, *, select_id: str | None = None) -> None:
        visible_ids = list(self._plan_item_ids)
        selected = select_id
        self._plan_list.blockSignals(True)
        try:
            self._plan_list.clear()
            for plan_id in visible_ids:
                self._plan_list.addItem(self._plan_row_title(self._plan_items[plan_id]))
            if select_id is not None and select_id in visible_ids:
                self._plan_list.setCurrentRow(visible_ids.index(select_id))
            elif visible_ids:
                selected = visible_ids[0]
        finally:
            self._plan_list.blockSignals(False)
        if not visible_ids:
            self._set_plan_summary_label("")
            self._plan_preview.setPlainText("")
            return
        if selected is not None and selected in visible_ids:
            self._show_plan_item(selected)

    def _refresh_steps_list(self, *, select_id: str | None = None) -> None:
        visible_ids = list(self._step_ids)
        selected = select_id
        self._tasks_list.blockSignals(True)
        try:
            self._tasks_list.clear()
            for step_id in visible_ids:
                self._tasks_list.addItem(self._step_row_title(self._steps[step_id]))
            if select_id is not None and select_id in visible_ids:
                self._tasks_list.setCurrentRow(visible_ids.index(select_id))
            elif visible_ids:
                selected = visible_ids[0]
        finally:
            self._tasks_list.blockSignals(False)
        if not visible_ids:
            self._set_steps_summary_label("")
            self._task_preview.setPlainText("")
            return
        if selected is not None and selected in visible_ids:
            self._show_step(selected)

    def _on_plan_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._plan_item_ids):
            self._set_plan_summary_label("")
            self._plan_preview.setPlainText("")
            return
        self._show_plan_item(self._plan_item_ids[row])

    def _on_step_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._step_ids):
            self._set_steps_summary_label("")
            self._task_preview.setPlainText("")
            return
        self._show_step(self._step_ids[row])

    def _show_plan_item(self, plan_id: str) -> None:
        item = self._plan_items[plan_id]
        item_text = str(item.get("text") or "").strip()
        sections = [item_text] if item_text else []
        if self._plan_raw_text and self._plan_raw_text != item_text:
            sections.append(self._plan_raw_text)
        self._plan_preview.setPlainText("\n\n".join(sections))
        chips = [
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Пунктов плана: {count}')).format(count=len(self._plan_item_ids))
        ]
        if self._plan_source == "response":
            chips.append(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'из ответа')))
        elif self._plan_source == "steps":
            chips.append(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'из шагов выполнения')))
        self._set_plan_summary_label(" | ".join(chips))

    def _show_step(self, step_id: str) -> None:
        self._task_preview.setPlainText(self._format_step_preview(self._steps[step_id]))
        chips = [
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Шагов плана: {count}')).format(count=len(self._step_ids))
        ]
        statuses = {"todo": 0, "in_progress": 0, "done": 0}
        for step in self._steps.values():
            status = str(step.get("status") or "").strip()
            if status in statuses:
                statuses[status] += 1
        for status in ("todo", "in_progress", "done"):
            if statuses[status] > 0:
                chips.append(f"{status}={statuses[status]}")
        self._set_steps_summary_label(" | ".join(chips))

    def _plan_row_title(self, item: Mapping[str, Any]) -> str:
        index = int(item.get("index") or 0)
        text = str(item.get("text") or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Пункт'))).strip()
        return (f"{index}. " if index > 0 else "") + text

    def _step_row_title(self, step: Mapping[str, Any]) -> str:
        index = int(step.get("index") or 0)
        summary = str(
            step.get("summary") or step.get("tool_name") or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Шаг'))
        ).strip()
        chips = [
            value
            for value in (
                str(step.get("kind") or "").strip(),
                str(step.get("status") or "").strip(),
            )
            if value
        ]
        title = (f"{index}. " if index > 0 else "") + summary
        return f"{title} [{' | '.join(chips)}]" if chips else title

    def _format_step_preview(self, step: Mapping[str, Any]) -> str:
        lines: list[str] = []
        index = int(step.get("index") or 0)
        if index > 0:
            lines.append(f"{self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Шаг'))} {index}")
        for key, label in (
            ("kind", QT_TRANSLATE_NOOP("CodegenWidget", "Тип")),
            ("tool_name", QT_TRANSLATE_NOOP("CodegenWidget", "Инструмент")),
            ("summary", QT_TRANSLATE_NOOP("CodegenWidget", "Сводка")),
            ("status", QT_TRANSLATE_NOOP("CodegenWidget", "Статус")),
            ("notes", QT_TRANSLATE_NOOP("CodegenWidget", "Заметки")),
            ("source", QT_TRANSLATE_NOOP("CodegenWidget", "Источник")),
        ):
            value = str(step.get(key) or "").strip()
            if value:
                lines.append(f"{self._translate(label)}: {value}")
        return "\n".join(lines).strip()

    def _set_plan_summary_label(self, text: str) -> None:
        current = str(text or "").strip()
        self._plan_summary_label.setText(
            current or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Пока нет плана.'))
        )
        self._plan_summary_label.setStyleSheet("color: #888;")

    def _set_steps_summary_label(self, text: str) -> None:
        current = str(text or "").strip()
        self._tasks_summary_label.setText(
            current or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Пока нет шагов плана.'))
        )
        self._tasks_summary_label.setStyleSheet("color: #888;")

    @staticmethod
    def _normalize_plan_item_text(text: str) -> str:
        value = str(text or "").strip()
        value = re.sub(r"`([^`]+)`", r"\1", value)
        value = re.sub(r"\*\*(.+?)\*\*", r"\1", value)
        value = re.sub(r"\*(.+?)\*", r"\1", value)
        value = re.sub(r"^[-*+]\s+", "", value)
        return " ".join(value.split())

    def _collect_plan_block(
        self,
        lines: list[str],
        *,
        start_index: int,
    ) -> tuple[list[dict[str, Any]], str]:
        items: list[dict[str, Any]] = []
        raw_lines: list[str] = []
        started = False
        for line in lines[start_index:]:
            stripped = str(line or "").rstrip()
            if not stripped.strip():
                if started:
                    break
                continue
            checklist_match = _CHECKLIST_RE.match(stripped)
            list_match = _LIST_ITEM_RE.match(stripped)
            if checklist_match or list_match:
                body = (
                    checklist_match.group("body")
                    if checklist_match is not None
                    else list_match.group("body")
                )
                text = self._normalize_plan_item_text(body)
                if not text:
                    continue
                started = True
                raw_lines.append(stripped)
                items.append(
                    {
                        "text": text,
                        "done": bool(
                            checklist_match is not None
                            and str(checklist_match.group("mark") or "").lower() == "x"
                        ),
                    }
                )
                if len(items) >= 12:
                    break
                continue
            if started and (line.startswith("  ") or line.startswith("\t")) and items:
                continuation = self._normalize_plan_item_text(stripped)
                if continuation:
                    items[-1]["text"] = (
                        str(items[-1].get("text") or "").rstrip() + " " + continuation
                    ).strip()
                    raw_lines.append(stripped)
                continue
            if started:
                break
        return items, "\n".join(raw_lines).strip()

    def _extract_plan_from_message(
        self,
        text: str,
    ) -> tuple[list[dict[str, Any]], str, str]:
        source_text = str(text or "").strip()
        if not source_text:
            return [], "", ""
        lines = _FENCED_BLOCK_RE.sub("", source_text).splitlines()
        for index, line in enumerate(lines):
            if _PLAN_HEADING_RE.match(str(line or "").strip()):
                items, raw = self._collect_plan_block(lines, start_index=index + 1)
                if len(items) >= 2:
                    return items, raw, "response"
        for index in range(min(len(lines), 40)):
            items, raw = self._collect_plan_block(lines, start_index=index)
            if len(items) >= 2:
                return items, raw, "response"
        return [], "", ""

    def _derive_plan_from_steps(
        self,
        steps: Iterable[Mapping[str, Any]] | None,
    ) -> tuple[list[dict[str, Any]], str, str]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for step in steps or ():
            if not isinstance(step, Mapping):
                continue
            summary = self._normalize_plan_item_text(
                str(step.get("summary") or step.get("tool_name") or "")
            )
            if not summary or summary in seen:
                continue
            seen.add(summary)
            items.append({"text": summary, "done": True})
            if len(items) >= 8:
                break
        if not items:
            return [], "", ""
        raw_text = "\n".join(f"- {item['text']}" for item in items)
        return items, raw_text, "steps"
