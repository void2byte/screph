"""Voice agent helper adapter.

This adapter intentionally stays thin: it reads safe voice state and calls
public host methods. Voice recognition/runtime logic remains owned by
``voice_control`` and selector voice integrations.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner
from screph_process.messages import translate

VOICE_EXPLAIN_STATE_ACTION = "voice.explain_state"
VOICE_OPEN_AGENT_WORKSPACE_ACTION = "voice.open_agent_workspace"
VOICE_OPEN_LLM_SETTINGS_ACTION = "voice.open_llm_settings"

logger = logging.getLogger(__name__)


class VoiceAgentAdapter(PlatformActionPreviewOwner):
    key = "voice"
    competence = "voice"

    def __init__(
        self,
        *,
        settings_manager: Any,
        host_main_window: Any | None = None,
        agent_workspace_opener: Any | None = None,
    ) -> None:
        self._init_action_previews()
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window
        self.agent_workspace_opener = agent_workspace_opener

    def attach_host_main_window(self, host_main_window: Any | None) -> None:
        self.host_main_window = host_main_window

    def attach_agent_workspace_opener(self, opener: Any | None) -> None:
        self.agent_workspace_opener = opener

    def _preview_scope(self, request, spec):
        return {"host": id(self.host_main_window), "opener": id(self.agent_workspace_opener),
                "settings_owner": id(self.settings_manager)}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.PREVIEW)

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.APPLIED)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        kind = str(revert_token.get("kind") or "voice.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        if spec.kind == VOICE_EXPLAIN_STATE_ACTION:
            return self._explain_state(request, spec, status=status)
        if spec.kind == VOICE_OPEN_AGENT_WORKSPACE_ACTION:
            return self._open_agent_workspace(request, spec, status=status)
        if spec.kind == VOICE_OPEN_LLM_SETTINGS_ACTION:
            return self._open_llm_settings(request, spec, status=status)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _explain_state(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del request
        payload = {
            "adapter_key": self.key,
            "settings": _voice_settings_payload(self.settings_manager),
            "host": _voice_host_payload(self.host_main_window),
            "guardrails": {
                "starts_recognition": False,
                "executes_command": False,
                "reads_secret_values": False,
            },
        }
        summary = payload["settings"]["summary"]
        message = (
            "Voice state: "
            f"recognizer={summary['recognizer_type'] or 'unknown'} | "
            f"streaming_chunk_ms={summary['streaming_target_chunk_ms']} | "
            f"agent_task_supported={payload['host']['agent_task_supported']}"
        )
        return _result(status, spec, message, payload)


    def _open_agent_workspace(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        opener = self.agent_workspace_opener
        if opener is None:
            opener = getattr(self.host_main_window, "open_agent_workspace", None)
        if not callable(opener):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.voice.workspace_opener_missing",
                message=(
                    translate(
                        "AgentMessages",
                        "Host window не предоставляет open_agent_workspace() для voice "
                        "agent.",
                    )
                ),
                details={"adapter_key": self.key},
            )
        initial_text = str(request.input_payload.get("text") or "").strip()
        if status is ActionStatus.APPLIED:
            try:
                opener(initial_text) if initial_text else opener()
            except Exception as exc:
                logger.exception("agent.voice.open_workspace_failed")
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.voice.open_workspace_failed",
                    message=translate(
                        "AgentMessages",
                        "Не удалось открыть agent workspace: {exc}",
                    ).format(exc=exc),
                    details={"adapter_key": self.key},
                )
        return _result(
            status,
            spec,
            translate("AgentMessages", "Открыть agent workspace для voice command."),
            {"adapter_key": self.key, "initial_text": initial_text},
        )

    def _open_llm_settings(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del request
        opener = getattr(self.host_main_window, "open_llm_settings", None)
        if not callable(opener):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.voice.llm_settings_unavailable",
                message=translate(
                    "AgentMessages",
                    "Host window не предоставляет open_llm_settings().",
                ),
                details={"adapter_key": self.key},
            )
        if status is ActionStatus.APPLIED:
            try:
                opener()
            except Exception as exc:
                logger.exception("agent.voice.open_llm_settings_failed")
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.voice.open_llm_settings_failed",
                    message=translate(
                        "AgentMessages",
                        "Не удалось открыть раздел «Подключения к моделям»: {exc}",
                    ).format(exc=exc),
                    details={"adapter_key": self.key},
                )
        return _result(
            status,
            spec,
            translate("AgentMessages", "Открыть назначения моделей для агента."),
            {"adapter_key": self.key, "role": "agent"},
        )


def _result(
    status: ActionStatus,
    spec: ActionSpec,
    message: str,
    payload: Mapping[str, Any],
) -> ActionResult:
    return ActionResult(
        status=status,
        kind=spec.kind,
        competence=spec.competence,
        message=message,
        preview_payload=dict(payload) if status is ActionStatus.PREVIEW else {},
        output_payload=dict(payload) if status is ActionStatus.APPLIED else {},
    )


def _voice_settings_payload(settings_manager: Any) -> dict[str, Any]:
    recognizer_type = _get_setting(settings_manager, "voice_recognition.recognizer_type", "")
    streaming_chunk_ms = _get_setting(
        settings_manager,
        "voice_recognition.streaming.target_chunk_ms",
        0,
    )
    auto_recognition = _get_setting(
        settings_manager,
        "voice_annotation.auto_recognition",
        False,
    )
    audio_quality = _get_setting(
        settings_manager,
        "voice_annotation.audio_quality",
        "",
    )
    return {
        "summary": {
            "recognizer_type": str(recognizer_type or ""),
            "streaming_target_chunk_ms": int(streaming_chunk_ms or 0),
            "auto_recognition": bool(auto_recognition),
            "audio_quality": str(audio_quality or ""),
        },
        "secret_values_included": False,
    }


def _voice_host_payload(host: Any | None) -> dict[str, Any]:
    settings_tab = getattr(host, "voice_recognition_settings", None)
    recognition_tab = getattr(host, "voice_recognition_test", None)
    return {
        "host_attached": host is not None,
        "settings_tab_attached": settings_tab is not None,
        "recognition_tab_attached": recognition_tab is not None,
        "agent_task_supported": callable(
            getattr(host, "_start_agent_voice_task_safe", None)
        ),
    }


def _get_setting(settings_manager: Any, key: str, default: Any) -> Any:
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        return default
    try:
        return getter(key, default)
    except Exception:
        logger.exception("agent.voice.setting_read_failed key=%s", key)
        return default
