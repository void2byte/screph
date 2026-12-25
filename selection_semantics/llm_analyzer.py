"""LLM-assisted semantic command analyzer using existing llm.core runtime."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from llm.core.contracts import LLMInvokeRequest, LLMRoleSelection
from llm.core.errors import LLMNotConfiguredError
from llm.core.router import LLMRuntimeRouter
from llm.core.profiles import LLMProfileService

from .diagnostics import diagnostic
from .intents import SemanticContext, SemanticDecisionSource, SemanticIntent
from .llm_prompts import (
    build_semantic_selection_user_prompt,
    build_semantic_selection_visual_context_user_prompt,
    get_semantic_selection_system_prompt,
)
from .llm_schema import (
    SemanticLlmParseError,
    parse_semantic_intent_response,
    semantic_intent_response_format,
)
from .normalization import normalize_text

logger = logging.getLogger(__name__)

RULE_LLM_MERGE_CONFIDENCE_THRESHOLD = 0.85


@dataclass(frozen=True)
class SemanticLlmAnalysisResult:
    intent: SemanticIntent | None = None
    diagnostics: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    request: LLMInvokeRequest | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent.to_dict() if self.intent is not None else None,
            "diagnostics": [dict(item) for item in self.diagnostics],
            "request_feature": self.request.feature if self.request is not None else "",
        }


class SemanticLlmAnalyzer:
    def __init__(
        self,
        settings_manager=None,
        runtime: LLMRuntimeRouter | None = None,
        profile_service: LLMProfileService | None = None,
    ) -> None:
        if settings_manager is None and profile_service is None:
            raise ValueError(
                "SemanticLlmAnalyzer requires settings_manager or an explicit "
                "LLMProfileService"
            )
        self.settings_manager = settings_manager
        self.profile_service = profile_service or LLMProfileService(
            settings_manager=settings_manager
        )
        self.runtime = runtime or LLMRuntimeRouter(self.profile_service)

    def is_configured(self) -> bool:
        try:
            selection = self.profile_service.get_role_selection("semantic_selection")
            return bool(str(selection.profile_id or "").strip())
        except Exception:
            logger.exception("selection_semantics.llm_config_check_failed")
            return False

    def analyze_text(
        self,
        text: str,
        context: SemanticContext | dict | object | None,
        candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        *,
        mode_catalog: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        cancel_requested: Callable[[], bool] | None = None,
    ) -> SemanticLlmAnalysisResult:
        semantic_context = SemanticContext.from_object(context)
        source_text = str(text or "")
        normalized_text = normalize_text(source_text)
        try:
            role_selection = self.profile_service.get_role_selection(
                "semantic_selection"
            )
        except Exception as exc:
            logger.exception("selection_semantics.llm_not_configured")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        str(exc),
                        severity="error",
                    ),
                )
            )
        if not str(role_selection.profile_id or "").strip():
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        "LLM role semantic_selection is not configured.",
                        severity="error",
                    ),
                )
            )

        request = _build_semantic_selection_request(
            role_selection=role_selection,
            user_prompt=build_semantic_selection_user_prompt(
                text=source_text,
                normalized_text=normalized_text,
                context=semantic_context.to_dict(),
                deterministic_candidates=candidates,
                mode_catalog=mode_catalog,
            ),
            mode_catalog=mode_catalog,
            cancel_requested=cancel_requested,
        )
        try:
            response = self.runtime.invoke(request)
        except LLMNotConfiguredError as exc:
            logger.exception("selection_semantics.llm_not_configured")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        str(exc),
                        severity="error",
                    ),
                ),
                request=request,
            )
        except Exception as exc:
            logger.exception("selection_semantics.llm_request_failed")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_request_failed",
                        str(exc),
                        severity="error",
                    ),
                ),
                request=request,
            )

        try:
            intent = parse_semantic_intent_response(
                response.text,
                context=semantic_context,
                source_text=source_text,
                normalized_text=normalized_text,
                llm_profile_id=response.profile_id,
                llm_model_id=response.model,
                llm_request_id=response.request_id or "",
            )
        except SemanticLlmParseError as exc:
            logger.exception("selection_semantics.llm_invalid_json")
            response_preview = _response_preview(response.text)
            logger.error(
                "selection_semantics.llm_invalid_json_response: request_id=%s "
                "model=%s preview=%s",
                response.request_id or "",
                response.model,
                response_preview,
            )
            code = (
                "selection_semantics.llm_value_not_allowed"
                if "llm_value_not_allowed" in str(exc)
                else "selection_semantics.llm_invalid_json"
            )
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        code,
                        str(exc),
                        severity="error",
                        llm_request_id=response.request_id or "",
                        llm_model_id=response.model,
                        response_preview=response_preview,
                    ),
                ),
                request=request,
            )

        merged = _merge_with_deterministic_candidates(intent, candidates)
        return SemanticLlmAnalysisResult(
            intent=merged,
            diagnostics=tuple(merged.diagnostics) if merged is not None else (),
            request=request,
        )

    def analyze_visual_context(
        self,
        visual_ref: str,
        summary: dict[str, Any] | None,
        context: SemanticContext | dict | object | None,
        candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        *,
        mode_catalog: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        cancel_requested: Callable[[], bool] | None = None,
    ) -> SemanticLlmAnalysisResult:
        semantic_context = SemanticContext.from_object(context)
        resolved_ref = str(visual_ref or "").strip()
        summary_payload = dict(summary or {})
        if not resolved_ref and not summary_payload:
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.visual_context_ref_required",
                        "Visual semantic analysis requires a ref or summary.",
                        severity="error",
                    ),
                )
            )
        supplemental_text = _summary_text(summary_payload)
        source_text = supplemental_text or f"[visual_context_ref:{resolved_ref}]"
        normalized_text = normalize_text(source_text)
        try:
            role_selection = self.profile_service.get_role_selection(
                "semantic_selection"
            )
        except Exception as exc:
            logger.exception("selection_semantics.llm_not_configured")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        str(exc),
                        severity="error",
                    ),
                )
            )
        if not str(role_selection.profile_id or "").strip():
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        "LLM role semantic_selection is not configured.",
                        severity="error",
                    ),
                )
            )

        request = _build_semantic_selection_request(
            role_selection=role_selection,
            user_prompt=build_semantic_selection_visual_context_user_prompt(
                visual_ref=resolved_ref,
                summary=summary_payload,
                normalized_text=normalized_text,
                context=semantic_context.to_dict(),
                deterministic_candidates=candidates,
                mode_catalog=mode_catalog,
            ),
            mode_catalog=mode_catalog,
            cancel_requested=cancel_requested,
        )
        try:
            response = self.runtime.invoke(request)
        except LLMNotConfiguredError as exc:
            logger.exception("selection_semantics.llm_not_configured")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_not_configured",
                        str(exc),
                        severity="error",
                    ),
                ),
                request=request,
            )
        except Exception as exc:
            logger.exception("selection_semantics.llm_request_failed")
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.llm_request_failed",
                        str(exc),
                        severity="error",
                    ),
                ),
                request=request,
            )

        try:
            intent = parse_semantic_intent_response(
                response.text,
                context=semantic_context,
                source_text=source_text,
                normalized_text=normalized_text,
                llm_profile_id=response.profile_id,
                llm_model_id=response.model,
                llm_request_id=response.request_id or "",
            )
        except SemanticLlmParseError as exc:
            logger.exception("selection_semantics.llm_invalid_json")
            response_preview = _response_preview(response.text)
            logger.error(
                "selection_semantics.llm_invalid_json_response: request_id=%s "
                "model=%s preview=%s",
                response.request_id or "",
                response.model,
                response_preview,
            )
            code = (
                "selection_semantics.llm_value_not_allowed"
                if "llm_value_not_allowed" in str(exc)
                else "selection_semantics.llm_invalid_json"
            )
            return SemanticLlmAnalysisResult(
                diagnostics=(
                    diagnostic(
                        code,
                        str(exc),
                        severity="error",
                        llm_request_id=response.request_id or "",
                        llm_model_id=response.model,
                        response_preview=response_preview,
                    ),
                ),
                request=request,
            )

        merged = _merge_with_deterministic_candidates(intent, candidates)
        return SemanticLlmAnalysisResult(
            intent=merged,
            diagnostics=tuple(merged.diagnostics) if merged is not None else (),
            request=request,
        )


def _build_semantic_selection_request(
    *,
    role_selection: LLMRoleSelection,
    user_prompt: str,
    mode_catalog: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    cancel_requested: Callable[[], bool] | None,
) -> LLMInvokeRequest:
    return LLMInvokeRequest(
        profile_id=role_selection.profile_id,
        feature="semantic_selection",
        model_id=role_selection.model_id,
        system_prompt=get_semantic_selection_system_prompt(),
        user_prompt=user_prompt,
        response_format=semantic_intent_response_format(mode_catalog),
        cancel_requested=cancel_requested,
    )


def _merge_with_deterministic_candidates(
    intent: SemanticIntent | None,
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> SemanticIntent | None:
    if intent is None:
        return None
    top = candidates[0] if candidates else None
    if not isinstance(top, dict):
        return intent
    top_confidence = float(top.get("confidence") or 0.0)
    if top_confidence < RULE_LLM_MERGE_CONFIDENCE_THRESHOLD:
        return intent
    same = (
        str(top.get("action") or "") == intent.action
        and str(top.get("target_state") or "") == intent.target_state
        and str(top.get("feature_kind") or "") == intent.feature_kind
        and str(top.get("edge_type") or "") == intent.edge_type
        and str(top.get("tool_purpose") or "") == intent.tool_purpose
        and str(top.get("tool_shape") or "") == intent.tool_shape
    )
    if same:
        return SemanticIntent(
            **{
                **intent.to_dict(),
                "decision_source": SemanticDecisionSource.RULES_AND_LLM.value,
                "diagnostics": list(intent.diagnostics),
            }
        )
    diagnostics = list(intent.diagnostics)
    diagnostics.append(
        diagnostic(
            "selection_semantics.llm_rule_conflict",
            "LLM decision conflicts with a high-confidence deterministic rule.",
            severity="warning",
            rule_intent=top,
            llm_intent=intent.to_dict(),
        )
    )
    payload = intent.to_dict()
    payload["requires_review"] = True
    payload["diagnostics"] = diagnostics
    return SemanticIntent.from_mapping(payload)


def _summary_text(summary: dict[str, Any]) -> str:
    for key in ("text", "description", "summary", "supplemental_text"):
        value = summary.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _response_preview(text: str, *, limit: int = 2000) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."
