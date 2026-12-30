from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtWidgets import QWidget
from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, Slot
from ide_interaction.project_handoff_choice import ProjectHandoffCancelled, choose_project_file_policy
from runtime.agent_hosts.general_stop import general_stop

from ..agent_core import CodegenChatHistoryMessage, CodegenChatRequest
from ..agent_ide import CodegenWorkerResult
from .agent_request_builder import AgentRequestBuildInput

logger = logging.getLogger(__name__)


@dataclass
class AgentChatState:
    worker: Any = None
    pending_request_meta: dict[str, object] = field(default_factory=dict)
    streamed_response_text: str = ""
    last_progress_text: str = ""
    last_progress_emit_ts: float = 0.0


@dataclass(frozen=True)
class AgentChatPorts:
    save_project_state: Callable[[], None]
    set_status: Callable[..., None]
    get_project_json: Callable[[], Path | None]
    get_output_dir: Callable[[], Path | None]
    get_current_code_file: Callable[[], str]
    get_active_snapshot: Callable[[], Any]
    get_active_file_path: Callable[[], Path | None]
    get_active_text: Callable[[], str]
    get_open_snapshots: Callable[[], tuple[Any, ...]]
    get_selected_code: Callable[[], str]
    get_guide_paths: Callable[[], tuple[Path, ...]]
    include_project_json: Callable[[], bool]
    get_task_controller: Callable[[], Any]


class CodegenAgentChatController(QObject):
    """Owns a single OpenHands turn from composer input through final presentation."""

    def __init__(
        self,
        *,
        parent: QWidget,
        translate: Callable[[str], str],
        ports: AgentChatPorts,
        chat_transcript: Any,
        chat_view: Any,
        chat_input: Any,
        tool_policy_combo: Any,
        backend_combo: Any = None,
        model_combo: Any = None,
        skills_controller: Any = None,
        history_controller: Any = None,
        terminal_approval_checkbox: Any,
        action_requests_panel: Any,
        settings_manager: Any,
        request_builder: Any,
        turn_dispatcher: Any,
        attachment_controller: Any,
        external_handoff_controller: Any,
        runtime_diagnostics_controller: Any,
        agent_activity_controller: Any,
        task_manager: Any,
        task_ui: Any,
        result_presenter: Any,
        workspace_change_presenter: Any,
        materials_controller: Any,
        progress_emit_interval_s: float = 1.5,
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._translate = translate
        self._ports = ports
        self._chat = chat_transcript
        self._chat_view = chat_view
        self._chat_input = chat_input
        self._tool_policy_combo = tool_policy_combo
        self._backend_combo = backend_combo
        self._model_combo = model_combo
        self._skills_controller = skills_controller
        self._history_controller = history_controller
        self._terminal_approval_checkbox = terminal_approval_checkbox
        self._action_requests_panel = action_requests_panel
        self._settings_manager = settings_manager
        self._request_builder = request_builder
        self._turn_dispatcher = turn_dispatcher
        self._attachments = attachment_controller
        self._external_handoff = external_handoff_controller
        self._runtime_diagnostics = runtime_diagnostics_controller
        self._agent_activity = agent_activity_controller
        self._task_manager = task_manager
        self._task_ui = task_ui
        self._result_presenter = result_presenter
        self._workspace_change_presenter = workspace_change_presenter
        self._materials = materials_controller
        self._progress_emit_interval_s = float(progress_emit_interval_s)
        self.state = AgentChatState()
        self._next_native_capture_sink = None

    def capture_next_native_request(self, sink: Callable[[dict], None]) -> None:
        """Opt in to one exact native input record before submitting the composer."""
        if not callable(sink) or self.state.worker is not None or self._next_native_capture_sink is not None:
            raise RuntimeError("Native capture requires one idle, unarmed Code request")
        self._next_native_capture_sink = sink

    @property
    def worker(self) -> Any:
        return self.state.worker

    @property
    def streamed_response_text(self) -> str:
        return self.state.streamed_response_text

    def append_chat(
        self,
        role: str,
        text: str,
        *,
        kind: str = "",
        meta: dict[str, object] | None = None,
    ) -> None:
        self._chat.append_to_view(
            self._chat_view,
            label=role,
            text=text,
            kind=kind,
            meta=meta,
        )
        self._ports.save_project_state()

    def clear_chat(self) -> None:
        self._chat.clear()
        self._chat_view.clear()
        self._ports.save_project_state()

    def set_input_message(
        self, message: str, *, only_if_empty: bool = False
    ) -> None:
        value = str(message or "").strip()
        if not value:
            return
        existing = str(self._chat_input.toPlainText() or "").strip()
        if only_if_empty and existing:
            return
        self._chat_input.setPlainText(value)
        self._chat_input.setFocus()

    def build_request(
        self,
        *,
        user_message: str,
        extra_paths: Optional[list[Path]] = None,
    ) -> CodegenChatRequest:
        if self._history_controller is not None:
            self._parent._refresh_codegen_conversation_identity()
        active_snapshot = self._ports.get_active_snapshot()
        active_file_path = self._ports.get_active_file_path()
        current_code_file = (
            str(active_file_path)
            if active_file_path is not None
            else self._ports.get_current_code_file()
        )
        handoff_state = self._external_handoff.state
        if not isinstance(handoff_state.payload, dict):
            raise TypeError("external agent handoff payload must be a mapping")
        project_file_policy = None
        if (not handoff_state.payload and self._ports.get_project_json() is not None
                and str(self._tool_policy_combo.currentData() or "").strip() != "full"):
            project_file_policy = choose_project_file_policy(self._settings_manager, self._parent)
            if project_file_policy is None:
                raise ProjectHandoffCancelled()
        runtime_debug, diagnostics_bundle = self._runtime_diagnostics.request_context()
        request = self._request_builder.build(
            AgentRequestBuildInput(
                user_message=user_message,
                project_file_policy=project_file_policy,
                project_json=self._ports.get_project_json(),
                output_dir=self._ports.get_output_dir(),
                current_code_file=current_code_file,
                current_code=self._ports.get_active_text(),
                active_file_path=active_file_path,
                active_snapshot=active_snapshot,
                open_snapshots=self._ports.get_open_snapshots(),
                selected_code=self._ports.get_selected_code(),
                history_messages=tuple(
                    CodegenChatHistoryMessage(
                        role=str(item.get("role") or ""),
                        content=str(item.get("content") or ""),
                    )
                    for item in list(self._chat.messages)
                    if isinstance(item, dict)
                ),
                attachment_paths=tuple(extra_paths or ()),
                stale_attachment_paths=self._attachments.last_consumed_stale_paths,
                expected_attachment_sha256=self._attachments.expected_hashes_for(extra_paths or ()),
                guide_paths=self._ports.get_guide_paths(),
                tool_policy=str(self._tool_policy_combo.currentData() or "").strip(),
                terminal_access_approved=bool(
                    self._terminal_approval_checkbox.isChecked()
                ),
                runtime_debug=runtime_debug,
                diagnostics_bundle=diagnostics_bundle,
                settings_manager=self._settings_manager,
                external_handoff_schema=str(handoff_state.schema or "").strip(),
                external_handoff_payload=dict(handoff_state.payload),
                external_handoff_attachment_paths=tuple(handoff_state.attachment_paths),
                include_project_json=self._ports.include_project_json(),
                preferred_backend=str(
                    self._backend_combo.currentData() if self._backend_combo is not None else "auto"
                ).strip(),
                selected_skill_paths=(
                    self._skills_controller.selected_paths(user_message)
                    if self._skills_controller is not None else ()
                ),
                conversation_identity=(self._history_controller.identity
                    if self._history_controller is not None else None),
            )
        )
        self._external_handoff.clear()
        self._runtime_diagnostics.consume_request_context()
        logger.info(
            "chat.request backend=%s source=%s",
            request.preferred_backend,
            request.context_source,
        )
        sink, self._next_native_capture_sink = self._next_native_capture_sink, None
        return replace(request, native_capture_sink=sink) if sink is not None else request

    def send(self) -> None:
        if self.state.worker is not None and self.state.worker.isRunning():
            if self._external_handoff.state.auto_pending:
                self._external_handoff.clear()
            return
        text = self._chat_input.toPlainText().strip()
        if not text:
            if self._external_handoff.state.auto_pending:
                self._external_handoff.clear()
            return
        if general_stop().active():
            self._ports.set_status(
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Все агенты остановлены. Текст остался в поле: отправьте его, когда разрешите продолжить.",
                    )
                ),
                color="orange",
            )
            return
        tool_policy = str(self._tool_policy_combo.currentData() or "").strip()
        if tool_policy == "full" and not self._terminal_approval_checkbox.isChecked():
            self._ports.set_status(
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Для полного агента явно разрешите терминал для этого запроса.",
                    )
                ),
                color="orange",
            )
            return
        logger.info(
            "chat.send message_chars=%s dropped_attachments=%s",
            len(text),
            self._attachments.pending_count,
        )
        extra_paths = self._attachments.consume()
        try:
            request = self.build_request(user_message=text, extra_paths=extra_paths)
        except ProjectHandoffCancelled:
            self._attachments.add_paths(extra_paths)
            return
        except Exception as exc:
            logger.exception("Failed to prepare the agent handoff request")
            self._attachments.add_paths(extra_paths)
            self.append_chat(
                "System",
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Не удалось подготовить проверенный контекст задачи. "
                        "Сообщение не отправлено; исправьте проект или вложения "
                        "и повторите попытку.",
                    )
                ),
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Контекст задачи не подготовлен: ")) + str(exc),
                color="red",
            )
            return
        chips = [
            f"backend={request.preferred_backend}",
            f"context_source={str(request.context_source or '')}",
        ]
        stale_attachments = list(self._attachments.last_consumed_stale_paths)
        if stale_attachments:
            names = [path.name for path in stale_attachments[:8]]
            self.append_chat(
                "Attachments", self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "Нужно перепроверить: ",
                )) + ", ".join(names)
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "⚠️ Нужно перепроверить вложения: "))
                + ", ".join(names),
                color="orange",
            )
        self.state.pending_request_meta = {
            "context_chips": chips,
            "prompt_chips": [],
            "context_source": str(request.context_source or ""),
        }
        self._agent_activity.replace_plan([])
        self._agent_activity.replace_steps([])
        self.state.streamed_response_text = ""
        self._chat_view.set_streaming_text("")
        try:
            if self._history_controller is not None:
                self._history_controller.set_busy(True)
            self.state.worker = self._turn_dispatcher.start(
                request=request,
                parent=self._parent,
                task_controller=self._ports.get_task_controller(),
                task_manager=self._task_manager,
                task_ui=self._task_ui,
                on_progress=self.on_progress,
                on_token=self.on_token,
                on_finished=self.on_finished,
            )
            worker = self.state.worker
            worker.destroyed.connect(lambda: self._worker_destroyed(worker))
        except Exception as exc:
            if self._history_controller is not None:
                self._history_controller.set_busy(False)
            logger.exception("Failed to start the chat worker")
            self._attachments.add_paths(extra_paths)
            self._chat_view.clear_streaming()
            self.state.pending_request_meta = {}
            task_controller = self._ports.get_task_controller()
            if task_controller is not None:
                task_controller.end("chat", hide_progress=False)
            else:
                self._task_manager.clear_worker("chat")
                self._task_ui.set_busy(False)
            self.append_chat("Error", self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Сообщение не отправлено: ",
            )) + str(exc))
            return
        self._chat_input.clear()
        self._chat.add(role="user", content=text)
        self.append_chat("User", text)
        if self._backend_combo is not None:
            self._backend_combo.setEnabled(False)
        if self._model_combo is not None:
            self._model_combo.setEnabled(False)

    @Slot(str)
    def on_progress(self, status: str) -> None:
        text = str(status or "").strip()
        if not text:
            return
        from ..agent_core.command_confirmation import COMMAND_CONFIRMATION_PROGRESS
        if text.startswith(COMMAND_CONFIRMATION_PROGRESS):
            self.refresh_action_requests()
            text = self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Screph Code ждёт подтверждения команды в панели запросов.",
            ))
        self._ports.set_status(text, color="gray")
        now = time.monotonic()
        if (
            text != self.state.last_progress_text
            and now - self.state.last_progress_emit_ts >= self._progress_emit_interval_s
        ):
            self.state.last_progress_text = text
            self.state.last_progress_emit_ts = now
            self.append_chat("Builder", text, kind="tool_call")

    @Slot(str)
    def on_token(self, delta: str) -> None:
        text = str(delta or "")
        if not text:
            return
        self.state.streamed_response_text = (
            self.state.streamed_response_text + text
        )[-128_000:]
        self._chat_view.set_streaming_text(self.state.streamed_response_text)

    def refresh_action_requests(self) -> None:
        self._action_requests_panel.refresh()

    def on_action_request_resolved(self, record_payload: object) -> None:
        if not isinstance(record_payload, dict):
            return
        request = record_payload.get("request")
        resolution = record_payload.get("resolution")
        if not isinstance(request, dict) or not isinstance(resolution, dict):
            return
        self.append_chat(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Ответ на запрос")),
            self._translate("{title}: {status}\n{message}").format(
                title=str(request.get("title") or request.get("request_id") or ""),
                status=str(resolution.get("status") or ""),
                message=str(resolution.get("message") or ""),
            ),
            kind="action_resolution",
            meta={
                "request_id": str(request.get("request_id") or ""),
                "responder": str(resolution.get("responder") or ""),
            },
        )
        from ..agent_core.command_confirmation import COMMAND_CONFIRMATION_KIND
        message = (self._translate(QT_TRANSLATE_NOOP(
            "CodegenWidget",
            "Решение сохранено для текущего запуска команды.",
        ))
            if request.get("action_kind") == COMMAND_CONFIRMATION_KIND else
            self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Ответ сохранён; агент получит его в следующем ходе.",
            )))
        self._ports.set_status(
            message,
            color="gray",
        )

    def append_code_spoiler(
        self, *, title: str, code_text: str, max_chars: int = 18_000
    ) -> None:
        text = str(code_text or "")
        if not text.strip():
            return
        body = text[: int(max_chars)]
        if len(text) > int(max_chars):
            body += "\n..."
        self.append_chat(
            "Builder",
            f"{title}\n\n{body}",
            kind="code_detail",
        )

    def append_runtime_metrics(self, metrics: object) -> None:
        if not isinstance(metrics, dict):
            return
        usage = metrics.get("usage") if isinstance(metrics.get("usage"), dict) else {}
        cost = metrics.get("cost") if isinstance(metrics.get("cost"), dict) else {}
        chips: list[str] = []
        profile_label = str(
            metrics.get("profile_label") or metrics.get("provider") or ""
        ).strip()
        profile_id = str(metrics.get("profile_id") or "").strip()
        model = str(metrics.get("model") or "").strip()
        canonical_model = str(metrics.get("model_canonical_name") or "").strip()
        if profile_label:
            chips.append(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "источник={value}",
            )).format(value=profile_label))
        elif profile_id:
            chips.append(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "профиль={value}",
            )).format(value=profile_id))
        if model:
            chips.append(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "модель={value}")).format(value=model))
        if canonical_model and canonical_model != model:
            chips.append(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "базовая модель={value}",
                )).format(value=canonical_model)
            )
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or 0)
        if prompt_tokens:
            chips.append(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "вход={value}",
            )).format(value=prompt_tokens))
        if completion_tokens:
            chips.append(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "выход={value}",
            )).format(value=completion_tokens))
        if total_tokens:
            chips.append(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "всего={value}",
            )).format(value=total_tokens))
        usd = cost.get("usd")
        if isinstance(usd, (int, float)):
            chips.append(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "стоимость≈${value:.6f}",
                )).format(value=float(usd))
            )
        if cost.get("usd_estimated"):
            chips.append(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "стоимость оценочная")))
        if chips:
            self.append_chat("LLM", " | ".join(chips))
        logger.info(
            "llm.usage source=%s profile_id=%s model=%s canonical=%s prompt=%s completion=%s total=%s usd=%s estimated=%s",
            profile_label,
            profile_id,
            model,
            canonical_model,
            prompt_tokens,
            completion_tokens,
            total_tokens,
            cost.get("usd"),
            bool(cost.get("usd_estimated")),
        )

    def record_assistant_message(self, message: str) -> None:
        self._chat.add(role="assistant", content=str(message or ""))

    def store_response_material(self, message: str, mode: str) -> str:
        material_id = self._materials.add(
            title=self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Ответ Screph Code",
            )) + f" ({str(mode or 'agent')})",
            kind="chat",
            text=str(message or ""),
            op="chat",
        )
        return self._materials.material_title(material_id)

    @Slot(object)
    def on_finished(self, result: CodegenWorkerResult) -> None:
        # The result ends this logical turn; native retirement remains owned
        # by the application barrier. Never retain its soon-deleted wrapper.
        self.state.worker = None
        if self._history_controller is not None:
            self._history_controller.set_busy(False)
        partial_text = self.state.streamed_response_text
        if self._backend_combo is not None:
            self._backend_combo.setEnabled(True)
        if self._model_combo is not None:
            self._model_combo.setEnabled(True)
        self.state.streamed_response_text = ""
        self._chat_view.clear_streaming()
        task_controller = self._ports.get_task_controller()
        if task_controller is not None:
            task_controller.end("chat", hide_progress=False)
        else:
            self._task_manager.clear_worker("chat")
            self._task_ui.set_busy(False)
        meta = dict(self.state.pending_request_meta)
        self.state.pending_request_meta = {}
        if not isinstance(result, CodegenWorkerResult):
            logger.error(
                "codegen worker returned an unsupported result type: %s",
                type(result).__name__,
            )
            result = CodegenWorkerResult.failed(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "Screph Code вернул некорректный внутренний результат.",
                ))
            )
        success = bool(result.success)
        payload = dict(result.payload or {})
        self.refresh_action_requests()
        details = str(result.error or payload.get("error") or "")
        text = str(payload.get("text") or "")
        progress_text = partial_text.strip().removesuffix(text.strip()).strip() if partial_text else ""
        if progress_text:
            self.append_chat("Builder", progress_text, kind="tool_call")
        if not success and isinstance(payload.get("workspace_changes"), list):
            self._workspace_change_presenter.present(payload)
        context_chips = list(meta.get("context_chips") or [])
        prompt_chips = list(meta.get("prompt_chips") or [])
        if payload:
            payload_context = payload.get("context_chips")
            if isinstance(payload_context, list) and payload_context:
                context_chips = list(payload_context)
            payload_prompt = payload.get("prompt_chips")
            if isinstance(payload_prompt, list) and payload_prompt:
                prompt_chips = list(payload_prompt)
        logger.info(
            "llm.response finish success=%s text_chars=%s details_chars=%s",
            success,
            len(text),
            len(details),
        )
        if success:
            if context_chips:
                self.append_chat("Context", " | ".join(context_chips))
                dropped = [chip for chip in context_chips if "(dropped)" in str(chip)]
                truncated = [chip for chip in context_chips if "(trunc" in str(chip)]
                if dropped or truncated:
                    self._ports.set_status(
                        self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "⚠️ Контекст усечён: "))
                        + self._translate(
                            QT_TRANSLATE_NOOP("CodegenWidget", "пропущено={dropped}, укорочено={truncated}")
                        ).format(
                            dropped=len(dropped), truncated=len(truncated)
                        ),
                        color="orange",
                    )
            if prompt_chips:
                self.append_chat("Prompt", " | ".join(prompt_chips))
                dropped_history = [
                    chip for chip in prompt_chips if "history_dropped=" in str(chip)
                ]
                compacted_history = [
                    chip for chip in prompt_chips if "history_compacted=" in str(chip)
                ]
                if dropped_history or compacted_history:
                    self._ports.set_status(
                        self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "⚠️ История диалога сокращена: "))
                        + self._translate(
                            QT_TRANSLATE_NOOP("CodegenWidget", "пропущено={dropped}, сжато={compacted}")
                        ).format(
                            dropped=len(dropped_history),
                            compacted=len(compacted_history),
                        ),
                        color="orange",
                    )
            self._result_presenter.present(payload)
            return
        error = details.strip() or self._translate(
            QT_TRANSLATE_NOOP("CodegenWidget", "Не удалось получить ответ от Screph Code.")
        )
        if "Отменено пользователем" in error:
            logger.info("llm.response canceled by user")
            if text or partial_text:
                partial = text or partial_text
                self.record_assistant_message(partial)
                self.append_chat("Builder", partial, kind="final_answer")
            # The worker reports a cancellation with this source text; translate it only here.
            shown = QCoreApplication.translate("CodeIntegrationMessages", error)
            self.append_chat("Builder", shown, kind="final_answer")
            self._ports.set_status(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Запрос отменён",
            )), color="gray")
        else:
            logger.error(
                "llm.response failed details_chars=%s text_chars=%s",
                len(details),
                len(text),
            )
            if text:
                self.record_assistant_message(text)
                self.append_chat("Builder", text, kind="final_answer")
            self.append_chat("Error", error, kind="final_answer")

    def release_worker_if_idle(self) -> None:
        if not self._task_manager.is_running("chat"):
            self.state.worker = None

    def _worker_destroyed(self, worker) -> None:
        if self.state.worker is worker:
            self.state.worker = None
            self._task_manager.clear_worker("chat")


__all__ = ["AgentChatPorts", "AgentChatState", "CodegenAgentChatController"]
