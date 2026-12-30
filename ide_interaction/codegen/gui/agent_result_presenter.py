from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

import logging
from collections.abc import Callable
from typing import Any

from .agent_activity_controller import AgentActivityController


logger = logging.getLogger(__name__)


class CodegenAgentResultPresenter:
    """Projects an OpenHands turn payload onto Codegen's agent IDE surfaces."""

    def __init__(
        self,
        *,
        activity: AgentActivityController,
        translate: Callable[[str], str],
        append_chat: Callable[..., None],
        refresh_action_requests: Callable[[], None],
        append_runtime_metrics: Callable[[object], None],
        record_workspace_changes: Callable[[object], None],
        add_assistant_message: Callable[[str], None],
        store_large_response: Callable[[str, str], str],
    ) -> None:
        self._activity = activity
        self._translate = translate
        self._append_chat = append_chat
        self._refresh_action_requests = refresh_action_requests
        self._append_runtime_metrics = append_runtime_metrics
        self._record_workspace_changes = record_workspace_changes
        self._add_assistant_message = add_assistant_message
        self._store_large_response = store_large_response

    def present(self, payload: dict[str, Any]) -> None:
        self._present_action_requests(payload.get("pending_action_requests"))
        self._append_runtime_metrics(payload.get("llm_metrics"))
        self._record_workspace_changes(payload)

        message = str(payload.get("text") or "")
        timeline = payload.get("timeline")
        raw_steps = payload.get("steps")
        effective_steps = self.task_steps_from_timeline(timeline) or (
            raw_steps if isinstance(raw_steps, list) else []
        )
        self._activity.replace_plan_from_response(message, steps=effective_steps)
        self._activity.replace_steps(effective_steps)
        self._present_timeline(timeline)

        if not message:
            self._append_chat(
                "Error",
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Screph Code вернул пустой ответ.")),
            )
            return
        mode = str(payload.get("mode") or "").strip() or "agent"
        if "```" in message or len(message) >= 2200:
            title = self._store_large_response(message, mode)
            self._append_chat(
                "Builder",
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "Подробный ответ сохранён в материалы: ",
                )) + title,
                kind="code_detail",
            )
        self._add_assistant_message(message)
        self._append_chat("Builder", message, kind="final_answer")

    @staticmethod
    def task_steps_from_timeline(timeline: object) -> list[dict[str, object]]:
        updates = [
            dict(item)
            for item in list(timeline or [])
            if isinstance(item, dict)
            and str(item.get("kind") or "").strip() == "task_update"
        ]
        if not updates:
            return []
        last_update = updates[-1]
        steps: list[dict[str, object]] = []
        for item in list(last_update.get("tasks") or []):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            steps.append(
                {
                    "kind": "task",
                    "tool_name": str(
                        last_update.get("tool_name") or "task_tracker"
                    ).strip(),
                    "summary": title,
                    "status": str(item.get("status") or "todo").strip(),
                    "notes": str(item.get("notes") or "").strip(),
                    "source": "task_tracker",
                }
            )
        return steps

    def _present_action_requests(self, records: object) -> None:
        pending = [dict(item) for item in list(records or []) if isinstance(item, dict)]
        if not pending:
            return
        self._refresh_action_requests()
        for record in pending:
            request = record.get("request")
            if not isinstance(request, dict):
                continue
            self._append_chat(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Запрос действия")),
                self._translate("{title} → {target}\n{prompt}").format(
                    title=str(request.get("title") or ""),
                    target=str(request.get("target") or ""),
                    prompt=str(request.get("prompt") or ""),
                ),
                kind="action_request",
                meta={
                    "request_id": str(request.get("request_id") or ""),
                    "target": str(request.get("target") or ""),
                },
            )

    def _present_timeline(self, timeline: object) -> None:
        for entry in list(timeline or []):
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("kind") or "").strip()
            if kind == "task_update":
                self._present_task_update(entry)
            elif kind == "agent_error":
                self._append_chat(
                    "Error",
                    str(entry.get("summary") or "").strip(),
                    kind="agent_error",
                    meta={
                        "tool_name": str(
                            entry.get("tool_name") or "agent_error"
                        ).strip()
                    },
                )
            elif kind == "tool_result" and bool(entry.get("is_error")):
                self._append_chat(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Инструмент")),
                    str(entry.get("summary") or "").strip(),
                    kind="tool_result_error",
                    meta={"tool_name": str(entry.get("tool_name") or "").strip()},
                )

    def _present_task_update(self, entry: dict[str, Any]) -> None:
        tasks = [
            dict(item)
            for item in list(entry.get("tasks") or [])
            if isinstance(item, dict)
        ]
        tool_name = str(entry.get("tool_name") or "task_tracker")
        if not tasks:
            self._append_chat(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Шаги плана")),
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Список шагов плана пуст.")),
                kind="task_update",
                meta={"tool_name": tool_name},
            )
            return

        counts = {"todo": 0, "in_progress": 0, "done": 0}
        for item in tasks:
            status = str(item.get("status") or "todo").strip()
            if status in counts:
                counts[status] += 1
        summary = (
            self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Обновлён список шагов плана: {count}",
            )).format(count=len(tasks))
            if str(entry.get("command") or "").strip() == "plan"
            else self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Показан список шагов плана: {count}")).format(
                count=len(tasks)
            )
        )
        labels = {
            "todo": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "к выполнению")),
            "in_progress": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "в работе")),
            "done": self._translate("готово"),
        }
        chips = [
            f"{labels[status]}={count}"
            for status, count in counts.items()
            if count > 0
        ]
        if chips:
            summary += " | " + " | ".join(chips)
        self._append_chat(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Шаги плана")),
            summary,
            kind="task_update",
            meta={"tool_name": tool_name},
        )
