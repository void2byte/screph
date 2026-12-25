"""Deterministic cv tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import ActionStatus
from ai_agent.contracts import AgentResponse
from typing import Mapping
from PySide6.QtCore import QCoreApplication
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.application.task_responses import (
    _response_with_preview_action,
    _semantic_intent_payload_for_request,
)
from ai_agent.intents.cv import (
    _cv_auto_tune_preview_answer,
    _cv_graph_validation_answer,
    _cv_method_answer,
    _cv_method_comparison_answer,
    _cv_method_suggestions_answer,
    _cv_payload_answer,
    _cv_pipeline_answer,
    _cv_pipeline_validation_answer,
    _cv_result_artifacts_answer,
    _cv_runtime_trace_answer,
    _cv_snippets_answer,
    _cv_state_answer,
    _is_cv_cross_mode_param_patch_payload,
    _looks_like_cv_apply_auto_tune_task,
    _looks_like_cv_apply_param_patch_task,
    _looks_like_cv_compare_methods_task,
    _looks_like_cv_create_graph_draft_task,
    _looks_like_cv_create_pipeline_draft_task,
    _looks_like_cv_export_repro_bundle_task,
    _looks_like_cv_graph_validation_task,
    _looks_like_cv_insert_snippet_task,
    _looks_like_cv_list_snippets_task,
    _looks_like_cv_method_explain_task,
    _looks_like_cv_patch_graph_spec_task,
    _looks_like_cv_patch_pipeline_spec_task,
    _looks_like_cv_pipeline_explain_task,
    _looks_like_cv_pipeline_validate_task,
    _looks_like_cv_preview_auto_tune_task,
    _looks_like_cv_repair_graph_task,
    _looks_like_cv_result_artifacts_task,
    _looks_like_cv_runtime_trace_task,
    _looks_like_cv_save_snippet_task,
    _looks_like_cv_state_explain_task,
    _looks_like_cv_suggest_method_task,
    _parse_cv_compare_methods_payload,
    _parse_cv_edge_payload_id,
    _parse_cv_export_repro_bundle_root,
    _parse_cv_graph_draft_payload,
    _parse_cv_insert_snippet_payload,
    _parse_cv_list_snippets_payload,
    _parse_cv_node_payload_id,
    _parse_cv_param_patch_payload,
    _parse_cv_patch_graph_spec_payload,
    _parse_cv_patch_pipeline_spec_payload,
    _parse_cv_pipeline_draft_payload,
    _parse_cv_preview_auto_tune_payload,
    _parse_cv_save_snippet_payload,
    _parse_cv_suggest_method_payload,
)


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
    if "cv" not in routing_keys:
        return None
    if _looks_like_cv_pipeline_validate_task(text):
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.validate_pipeline",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.cv.validate_pipeline",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_cv_pipeline_validation_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_cv_graph_validation_task(text):
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.explain_graph_validation",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.cv.explain_graph_validation",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_cv_graph_validation_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_cv_runtime_trace_task(text):
        node_payload_id = _parse_cv_node_payload_id(text)
        if node_payload_id:
            result = runtime.preview_action(
                ActionRequest(
                    kind="cv.explain_node_payload",
                    input_payload={"node_id": node_payload_id},
                    context=context,
                )
            )
            return AgentResponse(
                answer=_cv_payload_answer(result),
                warnings=tuple(result.warnings or ()),
                diagnostics={
                    "code": "agent.cv.explain_node_payload",
                    "source": source,
                    "action_kind": result.kind,
                    "status": result.status.value,
                    "error_code": result.error_code,
                },
            )
        edge_payload_id = _parse_cv_edge_payload_id(text)
        if edge_payload_id:
            result = runtime.preview_action(
                ActionRequest(
                    kind="cv.explain_edge_payload",
                    input_payload={"edge_id": edge_payload_id},
                    context=context,
                )
            )
            return AgentResponse(
                answer=_cv_payload_answer(result),
                warnings=tuple(result.warnings or ()),
                diagnostics={
                    "code": "agent.cv.explain_edge_payload",
                    "source": source,
                    "action_kind": result.kind,
                    "status": result.status.value,
                    "error_code": result.error_code,
                },
            )
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.summarize_runtime_trace",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.cv.summarize_runtime_trace",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_cv_runtime_trace_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_cv_result_artifacts_task(text):
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.explain_result_artifacts",
                context=context,
            )
        )
        return AgentResponse(
            answer=_cv_result_artifacts_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics={
                "code": "agent.cv.explain_result_artifacts",
                "source": source,
                "action_kind": result.kind,
                "status": result.status.value,
                "error_code": result.error_code,
            },
        )
    if _looks_like_cv_export_repro_bundle_task(text):
        export_root = _parse_cv_export_repro_bundle_root(text)
        if not export_root:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь директорию для CV repro bundle. Укажи путь в "
                        "кавычках: `export cv repro bundle \"C:\\\\tmp\"`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.export_repro_bundle_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.export_repro_bundle",
                input_payload={"export_root": export_root},
                context=context,
            ),
            source=source,
            code="agent.cv.export_repro_bundle_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить metadata-only CV repro bundle.",
            ),
        )
    if _looks_like_cv_create_pipeline_draft_task(text):
        payload = _parse_cv_pipeline_draft_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь шаги для CV pipeline draft. Используй формат "
                        "вроде `canny -> contours_detect`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.create_pipeline_draft_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.create_pipeline_draft",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.create_pipeline_draft_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить draft линейного CV pipeline.",
            ),
        )
    if _looks_like_cv_patch_pipeline_spec_task(text):
        payload = _parse_cv_patch_pipeline_spec_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь CV pipeline patch. Используй формат вроде "
                        "`patch cv pipeline append canny -> contours` или `patch cv "
                        "pipeline remove contours`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.patch_pipeline_spec_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.patch_pipeline_spec",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.patch_pipeline_spec_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить structural patch текущего CV pipeline.",
            ),
        )
    if _looks_like_cv_repair_graph_task(text):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.repair_graph",
                context=context,
            ),
            source=source,
            code="agent.cv.repair_graph_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить preview repair для текущего CV graph.",
            ),
        )
    if _looks_like_cv_create_graph_draft_task(text):
        payload = _parse_cv_graph_draft_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь nodes для CV graph draft. Используй формат "
                        "вроде `create cv graph draft source_image -> canny -> "
                        "result_output`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.create_graph_draft_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.create_graph_draft",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.create_graph_draft_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить черновик графа обработки.",
            ),
        )
    if _looks_like_cv_list_snippets_task(text):
        payload = _parse_cv_list_snippets_payload(text)
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.list_snippets",
                input_payload=payload,
                context=context,
            )
        )
        return AgentResponse(
            answer=_cv_snippets_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics={
                "code": "agent.cv.list_snippets",
                "source": source,
                "action_kind": result.kind,
                "status": result.status.value,
                "error_code": result.error_code,
            },
        )
    if _looks_like_cv_suggest_method_task(text):
        payload = _parse_cv_suggest_method_payload(text)
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.suggest_method",
                input_payload=payload,
                context=context,
            )
        )
        return AgentResponse(
            answer=_cv_method_suggestions_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics={
                "code": "agent.cv.suggest_method",
                "source": source,
                "action_kind": result.kind,
                "status": result.status.value,
                "error_code": result.error_code,
            },
        )
    if _looks_like_cv_compare_methods_task(text):
        payload = _parse_cv_compare_methods_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь методы для сравнения. Используй формат "
                        "`compare cv methods canny vs text_ocr`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.compare_methods_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.compare_methods",
                input_payload=payload,
                context=context,
            )
        )
        return AgentResponse(
            answer=_cv_method_comparison_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics={
                "code": "agent.cv.compare_methods",
                "source": source,
                "action_kind": result.kind,
                "status": result.status.value,
                "error_code": result.error_code,
            },
        )
    if (_looks_like_cv_apply_auto_tune_task(text) or _looks_like_cv_preview_auto_tune_task(text)) and getattr(
        runtime.action_router.adapters.get("cv_auto_tune"), "available", False
    ):
        target = runtime.preview_action(ActionRequest(kind="cv.describe_auto_tune", context=context))
        if target.status != ActionStatus.APPLIED:
            return AgentResponse(answer=target.message or target.error_code)
        parsed = _parse_cv_preview_auto_tune_payload(text)
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="cv.start_auto_tune", context=context, input_payload={
                "expected_revision": target.output_payload["revision"],
                "operation": "method_and_parameters" if parsed.get("delegate_algorithm") else "parameters",
                "user_goal": str(parsed.get("user_goal") or text)[:4000],
            }),
            source=source, code="agent.cv.auto_tune_job_suggested",
            human_summary=QCoreApplication.translate(
                "AgentCVAutoTune", "Запустить автоподбор для ROI. Рекомендация появится для просмотра."
            ),
        )
    if _looks_like_cv_apply_auto_tune_task(text):
        payload = _parse_cv_preview_auto_tune_payload(text)
        preview_request = ActionRequest(
            kind="cv.preview_auto_tune",
            input_payload=payload,
            context=context,
        )
        preview_result = runtime.preview_action(preview_request)
        preview_payload = dict(preview_result.preview_payload or {})
        if preview_result.status is not ActionStatus.PREVIEW:
            return AgentResponse(
                answer=preview_result.message or preview_result.error_code,
                warnings=tuple(preview_result.warnings or ()),
                diagnostics={
                    "code": "agent.cv.auto_tune_apply_preview_failed",
                    "source": source,
                    "action_kind": preview_result.kind,
                    "status": preview_result.status.value,
                    "error_code": preview_result.error_code,
                },
            )
        patch = preview_payload.get("params")
        changed_keys = list(preview_payload.get("changed_keys") or [])
        if not isinstance(patch, Mapping) or not changed_keys:
            return AgentResponse(
                answer=QCoreApplication.translate(
                    "AgentMessages",
                    "CV AutoTune не предложил изменений для применения.",
                ),
                diagnostics={
                    "code": "agent.cv.auto_tune_apply_noop",
                    "source": source,
                    "status": ActionStatus.BLOCKED.value,
                    "action_kind": "cv.preview_auto_tune",
                },
            )
        apply_payload = {"patch": dict(patch)}
        mode = str(
            preview_payload.get("suggested_mode") or preview_payload.get("mode") or ""
        ).strip()
        if mode:
            apply_payload["mode"] = mode
        response = _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.apply_param_patch",
                input_payload=apply_payload,
                context=context,
            ),
            source=source,
            code="agent.cv.auto_tune_apply_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Применить CV AutoTune параметры после подтверждения.",
            ),
        )
        if isinstance(response.diagnostics, Mapping):
            response.diagnostics["auto_tune_preview"] = preview_payload
        return response
    if _looks_like_cv_preview_auto_tune_task(text):
        payload = _parse_cv_preview_auto_tune_payload(text)
        request = ActionRequest(
            kind="cv.preview_auto_tune",
            input_payload=payload,
            context=context,
        )
        result = runtime.preview_action(request)
        diagnostics = {
            "code": "agent.cv.preview_auto_tune",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        semantic_intent_payload = _semantic_intent_payload_for_request(
            request,
            action_kind=result.kind,
            source=source,
            requires_confirmation=bool(result.requires_confirmation),
        )
        if semantic_intent_payload:
            diagnostics["semantic_intent"] = semantic_intent_payload
        return AgentResponse(
            answer=_cv_auto_tune_preview_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_cv_insert_snippet_task(text):
        payload = _parse_cv_insert_snippet_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь CV snippet id. Используй формат `insert cv "
                        "snippet preprocess_stable_contours`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.insert_snippet_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.insert_snippet",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.insert_snippet_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Вставить фрагмент графа обработки.",
            ),
        )
    if _looks_like_cv_save_snippet_task(text):
        payload = _parse_cv_save_snippet_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь параметры сохранения CV snippet. Используй "
                        "формат `save cv snippet snippet_id=stable_edges "
                        "snippets_dir=\"C:/path/snippets\"` или JSON с `snippet_id` и "
                        "`snippets_dir`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.save_snippet_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.save_snippet",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.save_snippet_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Сохранить текущий фрагмент графа обработки после подтверждения.",
            ),
        )
    if _looks_like_cv_patch_graph_spec_task(text):
        payload = _parse_cv_patch_graph_spec_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь CV graph patch. Используй формат вроде `patch "
                        "cv graph add canny` или `patch cv graph remove contours`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.patch_graph_spec_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="cv.patch_graph_spec",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.cv.patch_graph_spec_suggested",
            human_summary=QCoreApplication.translate(
                "AgentMessages",
                "Подготовить structural patch текущего CV graph.",
            ),
        )
    if _looks_like_cv_apply_param_patch_task(text):
        payload = _parse_cv_param_patch_payload(text)
        if payload is None:
            return AgentResponse(
                answer=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось извлечь CV param patch из задачи. Укажи параметры как "
                        "`threshold1=40 threshold2=90` или JSON `{\"patch\": "
                        "{\"threshold1\": 40}}`.",
                    )
                ),
                diagnostics={
                    "code": "agent.cv.apply_param_patch_parse_failed",
                    "source": source,
                    "status": ActionStatus.FAILED.value,
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind=(
                    "cv.apply_cross_mode_param_patch"
                    if _is_cv_cross_mode_param_patch_payload(text, payload)
                    else "cv.apply_param_patch"
                ),
                input_payload=payload,
                context=context,
            ),
            source=source,
            code=(
                "agent.cv.apply_cross_mode_param_patch_suggested"
                if _is_cv_cross_mode_param_patch_payload(text, payload)
                else "agent.cv.apply_param_patch_suggested"
            ),
            human_summary=(
                QCoreApplication.translate(
                    "AgentMessages",
                    "Переключить CV mode и изменить параметры после подтверждения.",
                )
                if _is_cv_cross_mode_param_patch_payload(text, payload)
                else QCoreApplication.translate(
                    "AgentMessages",
                    "Изменить параметры текущего CV mode.",
                )
            ),
        )
    if _looks_like_cv_pipeline_explain_task(text):
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.explain_pipeline",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.cv.explain_pipeline",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_cv_pipeline_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_cv_method_explain_task(text):
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.explain_method",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.cv.explain_method",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=_cv_method_answer(result),
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if not _looks_like_cv_state_explain_task(text):
        return None

    request = ActionRequest(
        kind="cv.explain_current_state",
        context=context,
    )
    result = runtime.preview_action(request)
    diagnostics = {
        "code": "agent.cv.explain_current_state",
        "source": source,
        "action_kind": result.kind,
        "status": result.status.value,
        "error_code": result.error_code,
    }
    if result.status is not ActionStatus.PREVIEW:
        return AgentResponse(
            answer=result.message or result.error_code,
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    return AgentResponse(
        answer=_cv_state_answer(result),
        warnings=tuple(result.warnings or ()),
        diagnostics=diagnostics,
    )
