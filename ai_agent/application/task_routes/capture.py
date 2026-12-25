"""Deterministic capture tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import ActionStatus
from ai_agent.contracts import AgentResponse
from pathlib import Path
from typing import Any
from typing import Mapping
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.capture import (
    _capture_state_answer,
    _capture_timeline_mutation_from_context,
    _looks_like_capture_action_cv_artifacts_task,
    _looks_like_capture_action_cv_llm_task,
    _looks_like_capture_action_cv_review_task,
    _looks_like_capture_automation_context_task,
    _looks_like_capture_clear_frames_task,
    _looks_like_capture_create_action_cv_request_task,
    _looks_like_capture_export_frames_png_task,
    _looks_like_capture_export_options_task,
    _looks_like_capture_export_repro_bundle_task,
    _looks_like_capture_frame_statistics_task,
    _looks_like_capture_import_action_cv_graph_task,
    _looks_like_capture_open_action_cv_artifacts_folder_task,
    _looks_like_capture_open_action_cv_exports_folder_task,
    _looks_like_capture_open_action_cv_llm_diagnostics_folder_task,
    _looks_like_capture_open_action_cv_llm_requests_folder_task,
    _looks_like_capture_open_action_cv_llm_responses_folder_task,
    _looks_like_capture_open_action_cv_llm_settings_task,
    _looks_like_capture_open_action_cv_review_task,
    _looks_like_capture_open_automation_context_folder_task,
    _looks_like_capture_open_export_folder_task,
    _looks_like_capture_open_preview_task,
    _looks_like_capture_open_settings_task,
    _looks_like_capture_open_source_manager_task,
    _looks_like_capture_prepare_automation_replay_task,
    _looks_like_capture_repair_source_task,
    _looks_like_capture_select_source_draft_task,
    _looks_like_capture_selection_explain_task,
    _looks_like_capture_send_to_cv_task,
    _looks_like_capture_source_error_task,
    _looks_like_capture_state_explain_task,
    _parse_capture_export_png_directory,
    _parse_capture_fps_target,
    _parse_capture_selection_target,
    _parse_capture_settings_page,
    _parse_capture_source_draft_payload,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from screph_process.messages import translate


def route_task(
    runtime: TaskActionPort,
    text: str,
    *,
    source: str,
    context=None,
) -> AgentResponse | None:
    context_competence = str(getattr(context, "competence", "") or "").strip()
    context_source = str(getattr(context, "source", "") or "").strip()
    routing_keys = {
        str(source or "").strip().lower(),
        context_source.lower(),
        context_competence.lower(),
    }
    if "capture" not in routing_keys:
        return None
    normalized = _normalize_task_text(text)
    timeline_mutation = _capture_timeline_mutation_from_context(normalized, context)
    if timeline_mutation is not None:
        action_kind, mutation_payload = timeline_mutation
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind=action_kind,
                input_payload=mutation_payload,
                context=context,
            ),
            source=source,
            code=f"agent.{action_kind}_suggested",
            human_summary=translate(
                "AgentMessages",
                "Изменить существующее timeline selection capture.",
            ),
        )
    if _looks_like_capture_prepare_automation_replay_task(normalized):
        capture_result = runtime.preview_action(
            ActionRequest(
                kind="capture.explain_automation_context",
                context=context,
            )
        )
        if capture_result.status is not ActionStatus.PREVIEW:
            return AgentResponse(
                answer=capture_result.message or capture_result.error_code,
                diagnostics={
                    "code": "agent.capture.automation_replay_handoff_blocked",
                    "source": source,
                    "action_kind": capture_result.kind,
                    "status": capture_result.status.value,
                    "error_code": capture_result.error_code,
                },
            )
        raw_automation_context = capture_result.preview_payload.get(
            "automation_context"
        )
        automation_context = (
            dict(raw_automation_context)
            if isinstance(raw_automation_context, Mapping)
            else {}
        )
        automation_context_path = str(automation_context.get("path") or "").strip()
        recording_path = (
            str(Path(automation_context_path).parent) if automation_context_path else ""
        )
        metadata = dict(getattr(context, "metadata", {}) or {})
        handoff_payload: dict[str, Any] = {
            "recording_path": recording_path,
            "recording_loop": bool(metadata.get("loop", False)),
        }
        context_project_path = str(getattr(context, "project_path", "") or "").strip()
        for key in ("project_path", "script_path"):
            value = str(
                metadata.get(key)
                or (context_project_path if key == "project_path" else "")
                or ""
            ).strip()
            if value:
                handoff_payload[key] = value
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.prepare_recorded_replay",
                input_payload=handoff_payload,
                context=context,
            ),
            source=source,
            code="agent.capture.automation_replay_handoff_suggested",
            human_summary=translate(
                "AgentMessages",
                "Подготовить capture recording для automation replay.",
            ),
        )
    if _looks_like_capture_source_error_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_source_error", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_source_error",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture source error details are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_open_action_cv_llm_diagnostics_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_action_cv_diagnostics_folder", context=context
            ),
            source=source,
            code="agent.capture.open_action_cv_diagnostics_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку Action CV diagnostics."),
        )
    if _looks_like_capture_open_action_cv_review_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.open_action_cv_review", context=context),
            source=source,
            code="agent.capture.open_action_cv_review_suggested",
            human_summary=translate("AgentMessages", "Открыть Action CV review."),
        )
    if _looks_like_capture_open_action_cv_llm_settings_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.open_action_cv_llm_settings", context=context),
            source=source,
            code="agent.capture.open_action_cv_llm_settings_suggested",
            human_summary=translate("AgentMessages", "Открыть настройки Action CV LLM."),
        )
    if _looks_like_capture_open_action_cv_llm_requests_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_action_cv_llm_requests_folder", context=context
            ),
            source=source,
            code="agent.capture.open_action_cv_llm_requests_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку Action CV LLM requests."),
        )
    if _looks_like_capture_open_action_cv_llm_responses_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_action_cv_llm_responses_folder", context=context
            ),
            source=source,
            code="agent.capture.open_action_cv_llm_responses_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку Action CV LLM responses."),
        )
    if _looks_like_capture_open_action_cv_artifacts_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_action_cv_artifacts_folder", context=context
            ),
            source=source,
            code="agent.capture.open_action_cv_artifacts_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку Action CV artifacts."),
        )
    if _looks_like_capture_open_action_cv_exports_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_action_cv_exports_folder", context=context
            ),
            source=source,
            code="agent.capture.open_action_cv_exports_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку Action CV exports."),
        )
    if _looks_like_capture_open_automation_context_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_automation_context_folder", context=context
            ),
            source=source,
            code="agent.capture.open_automation_context_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку automation context capture."),
        )
    settings_page = _parse_capture_settings_page(normalized)
    if _looks_like_capture_open_settings_task(normalized):
        payload = {"page": settings_page} if settings_page else {}
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.open_capture_settings",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.capture.open_capture_settings_suggested",
            human_summary=translate("AgentMessages", "Открыть настройки capture."),
        )
    if _looks_like_capture_action_cv_llm_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="capture.explain_action_cv_llm_artifacts", context=context
            )
        )
        diagnostics = {
            "code": "agent.capture.explain_action_cv_llm_artifacts",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture Action CV LLM artifacts are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_action_cv_review_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="capture.explain_action_cv_review_state", context=context
            )
        )
        diagnostics = {
            "code": "agent.capture.explain_action_cv_review_state",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture Action CV review state is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_export_options_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_export_options", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_export_options",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture export options are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_automation_context_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_automation_context", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_automation_context",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture automation context is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_action_cv_artifacts_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_action_cv_artifacts", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_action_cv_artifacts",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture Action CV artifacts are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_frame_statistics_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_frame_statistics", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_frame_statistics",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture frame statistics are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_state_explain_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.explain_state", context=context)
        )
        diagnostics = {
            "code": "agent.capture.explain_state",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_capture_state_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_capture_selection_explain_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="capture.summarize_timeline_selection", context=context)
        )
        diagnostics = {
            "code": "agent.capture.summarize_timeline_selection",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Capture selection summary is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    source_draft_payload = _parse_capture_source_draft_payload(normalized)
    if _looks_like_capture_select_source_draft_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.select_source_draft",
                input_payload=source_draft_payload or {},
                context=context,
            ),
            source=source,
            code="agent.capture.select_source_draft_suggested",
            human_summary=translate("AgentMessages", "Обновить draft source capture."),
        )
    if _looks_like_capture_open_source_manager_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.open_source_manager", context=context),
            source=source,
            code="agent.capture.open_source_manager_suggested",
            human_summary=translate("AgentMessages", "Открыть Source Manager capture."),
        )
    if _looks_like_capture_open_export_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.open_export_folder", context=context),
            source=source,
            code="agent.capture.open_export_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку экспорта capture."),
        )
    if _looks_like_capture_open_preview_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.open_preview", context=context),
            source=source,
            code="agent.capture.open_preview_suggested",
            human_summary=translate("AgentMessages", "Открыть preview capture."),
        )
    if _looks_like_capture_send_to_cv_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.send_frames_to_cv", context=context),
            source=source,
            code="agent.capture.send_frames_to_cv_suggested",
            human_summary=translate("AgentMessages", "Передать capture frames в CV."),
        )
    if _looks_like_capture_repair_source_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.repair_source", context=context),
            source=source,
            code="agent.capture.repair_source_suggested",
            human_summary=translate("AgentMessages", "Починить текущий capture source."),
        )
    if _looks_like_capture_export_repro_bundle_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.export_repro_bundle", context=context),
            source=source,
            code="agent.capture.export_repro_bundle_suggested",
            human_summary=translate("AgentMessages", "Подготовить capture repro bundle."),
        )
    export_dir = _parse_capture_export_png_directory(text)
    if _looks_like_capture_export_frames_png_task(normalized):
        payload = {"directory": export_dir} if export_dir else {}
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.export_frames_png",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.capture.export_frames_png_suggested",
            human_summary=translate("AgentMessages", "Запустить PNG export capture."),
        )
    if _looks_like_capture_create_action_cv_request_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.create_action_cv_consumer_request", context=context
            ),
            source=source,
            code="agent.capture.create_action_cv_consumer_request_suggested",
            human_summary=translate("AgentMessages", "Запустить Action CV consumer request."),
        )
    if _looks_like_capture_import_action_cv_graph_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.import_action_cv_project_graph", context=context
            ),
            source=source,
            code="agent.capture.import_action_cv_project_graph_suggested",
            human_summary=translate("AgentMessages", "Импортировать Action CV project graph."),
        )
    if _looks_like_capture_clear_frames_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="capture.clear_frames", context=context),
            source=source,
            code="agent.capture.clear_frames_suggested",
            human_summary=translate("AgentMessages", "Очистить текущий capture timeline."),
        )
    fps_target = _parse_capture_fps_target(normalized)
    if fps_target is not None:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.set_fps",
                input_payload={"fps": fps_target},
                context=context,
            ),
            source=source,
            code="agent.capture.set_fps_suggested",
            human_summary=translate(
                "AgentMessages",
                "Изменить capture FPS на {fps_target}.",
            ).format(fps_target=fps_target),
        )
    selection_target = _parse_capture_selection_target(normalized)
    if selection_target is not None:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="capture.create_timeline_selection",
                input_payload=selection_target,
                context=context,
            ),
            source=source,
            code="agent.capture.timeline_selection_suggested",
            human_summary=(
                translate(
                    "AgentMessages",
                    "Создать capture timeline selection {start_frame}..{end_frame}.",
                ).format(
                    start_frame=selection_target['start_frame'],
                    end_frame=selection_target['end_frame'],
                )
            ),
        )
    return None
