"""Qt bridge for semantic selection commands."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Any, Mapping

from PySide6.QtCore import QObject, Signal, Slot

from .diagnostics import diagnostic
from .intents import (
    SemanticAction,
    SemanticCommandInput,
    SemanticContext,
    SemanticDecisionContext,
    SemanticIntent,
)
from .llm_analyzer import SemanticLlmAnalyzer
from .matcher import match_text
from .rules import default_rules, load_rule_catalog_file, rules_from_catalog
from .settings_view_model import SelectionSemanticsSettingsViewModel
from .visual_context_inputs import normalize_semantic_visual_context_input

logger = logging.getLogger(__name__)

_REVIEW_META_ACTIONS = {
    SemanticAction.CONFIRM_PENDING_REVIEW.value,
    SemanticAction.REJECT_PENDING_REVIEW.value,
}


class SemanticSelectionCommandBridge(QObject):
    intent_detected = Signal(object)
    intent_review_requested = Signal(object)
    no_intent_detected = Signal(object)
    diagnostic = Signal(object)
    text_accepted = Signal(object)
    visual_context_accepted = Signal(object)

    def __init__(
        self,
        *,
        settings_manager=None,
        llm_analyzer: SemanticLlmAnalyzer | None = None,
        parent=None,
    ) -> None:
        if settings_manager is None and llm_analyzer is None:
            raise ValueError(
                "SemanticSelectionCommandBridge requires settings_manager or "
                "an explicit SemanticLlmAnalyzer"
            )
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.llm_analyzer = llm_analyzer or SemanticLlmAnalyzer(
            settings_manager=settings_manager
        )
        self._settings = _load_settings(settings_manager)
        self._rules, self._rule_catalog_diagnostics = _load_rules(self._settings)
        self.last_decision: dict[str, Any] | None = None

    def reload_settings(self) -> None:
        self._settings = _load_settings(self.settings_manager)
        self._rules, self._rule_catalog_diagnostics = _load_rules(self._settings)

    def apply_settings(self, settings: Mapping[str, Any] | None = None) -> None:
        if settings:
            current = self._settings.to_settings_dict()["selection_semantics"]
            merged = _deep_merge(current, dict(settings))
            self._settings = _settings_from_payload(merged)
            self._rules, self._rule_catalog_diagnostics = _load_rules(self._settings)
            return
        self.reload_settings()

    def visual_context_input_enabled(self) -> bool:
        return self._settings.visual_context_input_mode == "llm_visual_context_analysis"

    @Slot(str)
    @Slot(str, object)
    def accept_text(self, text: str, context: object = None) -> None:
        source_text = str(text or "")
        semantic_context = SemanticContext.from_object(context)
        command_input = SemanticCommandInput.from_text(source_text, semantic_context)
        decision_context = SemanticDecisionContext.from_context(semantic_context)
        matcher_context = decision_context.to_semantic_context()
        self.text_accepted.emit(
            {
                "text": command_input.text,
                "context": matcher_context.to_dict(),
                "input": command_input.to_dict(),
                "decision_context": decision_context.to_dict(),
            }
        )
        payload = self._input_processing_blocked_payload(command_input)
        if payload is not None:
            self.no_intent_detected.emit(payload)
            return

        try:
            if self._rule_catalog_unavailable():
                payload = diagnostic(
                    "selection_semantics.rule_catalog_unavailable",
                    "Semantic command rules catalog is unavailable.",
                    severity="error",
                    source_text=command_input.text,
                )
                self.diagnostic.emit(payload)
                self.no_intent_detected.emit(payload)
                return
            match_result = match_text(
                command_input.text,
                matcher_context,
                rules=self._rules,
            )
            for item in match_result.diagnostics:
                self.diagnostic.emit(dict(item))
            if match_result.requires_clarification:
                self.no_intent_detected.emit(match_result.to_dict())
                return
            intent = self._choose_intent(match_result, decision_context)
            if intent is not None:
                self._emit_intent(intent, decision_context)
                return
            if self._should_async_voice_annotation_decision(
                match_result,
                decision_context,
            ):
                self._start_async_voice_annotation_decision(
                    match_result,
                    decision_context,
                )
                self.no_intent_detected.emit(
                    diagnostic(
                        "selection_semantics.voice_annotation_llm_queued",
                        "Voice annotation semantic LLM analysis was queued.",
                        severity="info",
                        source_text=command_input.text,
                        target_kind=decision_context.target_kind,
                        target_id=decision_context.target_id,
                    )
                )
                return
            self.no_intent_detected.emit(match_result.to_dict())
        except Exception as exc:
            logger.exception("selection_semantics.bridge_accept_text_failed")
            payload = diagnostic(
                "selection_semantics.bridge_accept_text_failed",
                str(exc),
                severity="error",
                source_text=command_input.text,
                target_kind=decision_context.target_kind,
                target_id=decision_context.target_id,
            )
            self.diagnostic.emit(payload)

    @Slot(str)
    @Slot(str, object)
    @Slot(str, object, object)
    def accept_visual_context_ref(
        self,
        visual_ref: str,
        context: object = None,
        summary: object = None,
    ) -> None:
        semantic_context = SemanticContext.from_object(context)
        decision_context = SemanticDecisionContext.from_context(semantic_context)
        if not self.visual_context_input_enabled():
            payload = diagnostic(
                "selection_semantics.visual_context_input_disabled",
                "Visual context input for semantic selection commands is disabled.",
                severity="error",
                target_kind=semantic_context.target_kind,
                target_id=semantic_context.target_id,
            )
            self.diagnostic.emit(payload)
            return
        summary_payload = dict(summary or {}) if isinstance(summary, Mapping) else {}
        normalized = normalize_semantic_visual_context_input(
            {
                "visual_context_ref": visual_ref,
                "visual_summary": summary_payload,
            }
        )
        for item in normalized.diagnostics:
            payload = dict(item)
            self.diagnostic.emit(payload)
        if normalized.diagnostics:
            return
        command_input = SemanticCommandInput.from_visual_context(
            normalized.visual_ref,
            normalized.summary,
            semantic_context,
            supplemental_text=str(normalized.summary.get("text") or ""),
        )
        self.visual_context_accepted.emit(
            {
                "visual_context_ref": normalized.visual_ref,
                "summary": dict(normalized.summary),
                "context": decision_context.to_semantic_context().to_dict(),
                "input": command_input.to_dict(),
                "decision_context": decision_context.to_dict(),
            }
        )
        payload = self._input_processing_blocked_payload(command_input)
        if payload is not None:
            self.no_intent_detected.emit(payload)
            return
        try:
            if self._rule_catalog_unavailable():
                payload = diagnostic(
                    "selection_semantics.rule_catalog_unavailable",
                    "Semantic command rules catalog is unavailable.",
                    severity="error",
                    source_text=command_input.text,
                )
                self.diagnostic.emit(payload)
                self.no_intent_detected.emit(payload)
                return
            match_result = None
            if command_input.text.strip():
                match_result = match_text(
                    command_input.text,
                    decision_context.to_semantic_context(),
                    rules=self._rules,
                )
                for item in match_result.diagnostics:
                    self.diagnostic.emit(dict(item))
            intent = self._choose_visual_context_intent(
                match_result,
                decision_context,
                normalized.visual_ref,
                normalized.summary,
            )
        except AttributeError:
            logger.exception("selection_semantics.visual_context_analyzer_missing")
            payload = diagnostic(
                "selection_semantics.visual_context_analyzer_missing",
                "LLM analyzer has no analyze_visual_context method.",
                severity="error",
            )
            self.diagnostic.emit(payload)
            return
        if intent is None:
            payload = diagnostic(
                "selection_semantics.no_visual_context_intent",
                "Visual context did not produce an applicable semantic intent.",
                severity="warning",
                target_kind=semantic_context.target_kind,
                target_id=semantic_context.target_id,
            )
            self.no_intent_detected.emit(payload)
            return
        self._emit_intent(intent, decision_context)

    def _emit_intent(self, intent: SemanticIntent, context: SemanticDecisionContext) -> None:
        if intent.action in {
            SemanticAction.CONFIRM_PENDING_REVIEW.value,
            SemanticAction.REJECT_PENDING_REVIEW.value,
        }:
            # Bind at input acceptance, not when an asynchronous decision arrives.
            review_id = str(context.metadata.get("pending_review_id") or "").strip()
            if not review_id:
                self.diagnostic.emit(diagnostic(
                    "selection_semantics.review_target_missing",
                    "No pending semantic review was selected when this command was received.",
                    severity="warning",
                ))
                return
            intent = replace(
                intent, target_id=review_id,
                slots={**intent.slots, "review_id": review_id},
            )
        payload = intent.to_dict()
        if self._settings.store_last_decision:
            self.last_decision = payload
        else:
            self.last_decision = None
        self.intent_detected.emit(payload)

    def _emit_review_required(self, intent: SemanticIntent) -> dict[str, Any]:
        payload = diagnostic(
            "selection_semantics.review_required",
            "Semantic command requires review before applying.",
            severity="warning",
            intent=intent.to_dict(),
        )
        review_payload = {
            "intent": intent.to_dict(),
            "diagnostic": payload,
        }
        self.diagnostic.emit(payload)
        self.intent_review_requested.emit(review_payload)
        return payload

    def _choose_intent(
        self,
        match_result,
        context: SemanticDecisionContext,
    ) -> SemanticIntent | None:
        settings = self._settings
        voice_policy = self._voice_annotation_policy(context)
        candidates = [candidate.to_dict() for candidate in match_result.candidates]
        best = match_result.best_intent
        if voice_policy == "disabled":
            return None
        if best is not None and best.action in _REVIEW_META_ACTIONS and _auto_appliable(
            best, settings.min_rule_confidence_to_apply, settings,
        ):
            return best
        if (
            settings.decision_mode != "llm_required" or voice_policy == "rules_only"
        ) and _rule_requires_review(best, settings):
            self._emit_review_required(replace(best, requires_review=True))
            return None
        if settings.decision_mode == "rules_only" or voice_policy == "rules_only":
            if _auto_appliable(best, settings.min_rule_confidence_to_apply, settings):
                return best
            return None
        if (
            voice_policy == "fast_skip_non_commands"
            and not match_result.candidates
            and not _looks_like_semantic_command(match_result.source_text)
        ):
            self.diagnostic.emit(
                diagnostic(
                    "selection_semantics.voice_annotation_fast_skip",
                    "Voice annotation does not look like a semantic command; LLM was skipped.",
                    severity="info",
                    source_text=match_result.source_text,
                    target_kind=context.target_kind,
                    target_id=context.target_id,
                )
            )
            return None

        if voice_policy == "async_decision_mode":
            if settings.decision_mode != "llm_required" and _auto_appliable(
                best, settings.min_rule_confidence_to_apply, settings,
            ):
                return best
            return None

        needs_llm = (
            settings.decision_mode == "llm_required"
            or match_result.ambiguous
            or best is None
            or float(best.confidence) < settings.min_rule_confidence_to_apply
        )
        if not needs_llm and _auto_appliable(
            best,
            settings.min_rule_confidence_to_apply,
            settings,
        ):
            return best

        analysis = self.llm_analyzer.analyze_text(
            match_result.source_text,
            context,
            candidates,
            mode_catalog=_mode_catalog_for_candidates(context, candidates),
        )
        for item in analysis.diagnostics:
            self.diagnostic.emit(dict(item))
        llm_intent = analysis.intent
        if llm_intent is None:
            if settings.decision_mode == "llm_required":
                return None
            return best if _auto_appliable(best, 0.95, settings) else None
        return self._finalize_llm_intent(llm_intent, match_result)

    def _voice_annotation_policy(self, context: SemanticDecisionContext) -> str:
        if str(getattr(context, "source", "") or "") != "voice_annotation":
            return ""
        return str(
            getattr(self._settings, "voice_annotation_semantic_policy", "")
            or "fast_skip_non_commands"
        )

    def _should_async_voice_annotation_decision(
        self,
        match_result,
        context: SemanticDecisionContext,
    ) -> bool:
        if self._voice_annotation_policy(context) != "async_decision_mode":
            return False
        if self._settings.decision_mode == "rules_only":
            return False
        best = match_result.best_intent
        if match_result.requires_clarification or (
            self._settings.decision_mode != "llm_required"
            and _rule_requires_review(best, self._settings)
        ):
            return False
        return (
            self._settings.decision_mode == "llm_required"
            or match_result.ambiguous
            or best is None
            or float(best.confidence) < self._settings.min_rule_confidence_to_apply
        )

    def _start_async_voice_annotation_decision(
        self,
        match_result,
        context: SemanticDecisionContext,
    ) -> None:
        candidates = [candidate.to_dict() for candidate in match_result.candidates]
        source_text = str(match_result.source_text or "")
        context_payload = context.to_dict()
        mode_catalog = _mode_catalog_for_candidates(context, candidates)

        def _run() -> None:
            try:
                analysis = self.llm_analyzer.analyze_text(
                    source_text,
                    context_payload,
                    candidates,
                    mode_catalog=mode_catalog,
                )
                for item in analysis.diagnostics:
                    self.diagnostic.emit(dict(item))
                llm_intent = analysis.intent
                if llm_intent is None:
                    self.no_intent_detected.emit(
                        diagnostic(
                            "selection_semantics.voice_annotation_async_no_intent",
                            "Async voice annotation LLM analysis found no semantic intent.",
                            severity="info",
                            source_text=source_text,
                            target_kind=context.target_kind,
                            target_id=context.target_id,
                        )
                    )
                    return
                ready = self._finalize_llm_intent(llm_intent, match_result)
                if ready is not None:
                    self._emit_intent(ready, context)
            except Exception as exc:
                logger.exception("selection_semantics.voice_annotation_async_failed")
                self.diagnostic.emit(
                    diagnostic(
                        "selection_semantics.voice_annotation_async_failed",
                        str(exc),
                        severity="error",
                        source_text=source_text,
                    )
                )

        threading.Thread(
            target=_run,
            name="semantic-voice-annotation-llm",
            daemon=True,
        ).start()

    def _choose_visual_context_intent(
        self,
        match_result,
        context: SemanticDecisionContext,
        visual_ref: str,
        summary: Mapping[str, Any],
    ) -> SemanticIntent | None:
        settings = self._settings
        candidates = (
            [candidate.to_dict() for candidate in match_result.candidates]
            if match_result is not None
            else []
        )
        best = match_result.best_intent if match_result is not None else None
        if match_result is not None and match_result.requires_clarification:
            return None
        if settings.decision_mode != "llm_required" and _rule_requires_review(best, settings):
            self._emit_review_required(replace(best, requires_review=True))
            return None
        if settings.decision_mode == "rules_only":
            if _auto_appliable(best, settings.min_rule_confidence_to_apply, settings):
                return best
            return None

        needs_llm = (
            settings.decision_mode == "llm_required"
            or match_result is None
            or match_result.ambiguous
            or best is None
            or float(best.confidence) < settings.min_rule_confidence_to_apply
        )
        if not needs_llm and _auto_appliable(
            best,
            settings.min_rule_confidence_to_apply,
            settings,
        ):
            return best

        analysis = self.llm_analyzer.analyze_visual_context(
            visual_ref,
            dict(summary or {}),
            context,
            candidates,
            mode_catalog=_mode_catalog_for_candidates(context, candidates),
        )
        for item in analysis.diagnostics:
            self.diagnostic.emit(dict(item))
        llm_intent = analysis.intent
        if llm_intent is None:
            if settings.decision_mode == "llm_required":
                return None
            return best if _auto_appliable(best, 0.95, settings) else None
        return self._finalize_llm_intent(llm_intent, match_result)

    def _finalize_llm_intent(self, intent: SemanticIntent, match_result) -> SemanticIntent | None:
        """One policy for text, visual input, and asynchronous voice decisions."""
        if float(intent.confidence) < self._settings.min_llm_confidence_to_apply:
            self.diagnostic.emit(
                diagnostic(
                    "selection_semantics.llm_confidence_too_low",
                    "LLM semantic command score is below threshold.",
                    severity="warning",
                    confidence=intent.confidence, score_kind=intent.score_kind,
                )
            )
            return None
        best = match_result.best_intent if match_result is not None else None
        if best is not None and best.requires_review:
            intent = replace(
                intent, requires_review=True,
                diagnostics=(*intent.diagnostics, *best.diagnostics),
            )
        if _requires_confirmation(intent, self._settings):
            self._emit_review_required(replace(intent, requires_review=True))
            return None
        return intent

    def _rule_catalog_unavailable(self) -> bool:
        has_error = False
        for item in self._rule_catalog_diagnostics:
            payload = dict(item)
            if payload.get("severity") == "error":
                has_error = True
            self.diagnostic.emit(payload)
        return has_error

    def _input_processing_blocked_payload(
        self,
        command_input: SemanticCommandInput,
    ) -> dict[str, Any] | None:
        if not self._settings.enabled:
            return diagnostic(
                "selection_semantics.disabled",
                "Semantic command module is disabled.",
                severity="info",
                source_text=command_input.text,
            )
        if (
            command_input.source == "voice_annotation"
            and not self._settings.process_voice_annotations
        ):
            return diagnostic(
                "selection_semantics.voice_annotations_disabled",
                "Semantic command processing for voice annotations is disabled.",
                severity="info",
                source_text=command_input.text,
            )
        if (
            command_input.source != "voice_annotation"
            and not self._settings.process_manual_text
        ):
            return diagnostic(
                "selection_semantics.manual_text_disabled",
                "Semantic command processing for manual text is disabled.",
                severity="info",
                source_text=command_input.text,
            )
        return None


def _auto_appliable(
    intent: SemanticIntent | None,
    threshold: float,
    settings: SelectionSemanticsSettingsViewModel,
) -> bool:
    return (
        intent is not None
        and (settings.auto_apply_high_confidence or intent.action in _REVIEW_META_ACTIONS)
        and not intent.requires_review
        and float(intent.confidence) >= float(threshold)
    )


def _requires_confirmation(
    intent: SemanticIntent,
    settings: SelectionSemanticsSettingsViewModel,
) -> bool:
    if (
        intent.requires_review or not settings.auto_apply_high_confidence
        or settings.require_confirmation_for_llm
    ):
        return True
    return settings.require_confirmation_on_conflict and _has_diagnostic(
        intent,
        "selection_semantics.llm_rule_conflict",
    )


def _rule_requires_review(
    intent: SemanticIntent | None,
    settings: SelectionSemanticsSettingsViewModel,
) -> bool:
    return (
        intent is not None
        and float(intent.confidence) >= settings.min_rule_confidence_to_apply
        and (intent.requires_review or (
            not settings.auto_apply_high_confidence and intent.action not in _REVIEW_META_ACTIONS
        ))
    )


def _has_diagnostic(intent: SemanticIntent, code: str) -> bool:
    return any(str(item.get("code") or "") == code for item in intent.diagnostics)


def _mode_catalog(context: SemanticContext | SemanticDecisionContext) -> list[dict[str, Any]]:
    raw = getattr(context, "mode_catalog", None)
    if raw is None:
        semantic_context = SemanticContext.from_object(context)
        raw = (
            semantic_context.metadata.get("mode_catalog")
            if isinstance(semantic_context.metadata, dict)
            else None
        )
    if not isinstance(raw, (list, tuple)):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _mode_catalog_for_candidates(
    context: SemanticContext | SemanticDecisionContext,
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    if not _candidates_need_mode_catalog(candidates):
        return []
    return _mode_catalog(context)


def _candidates_need_mode_catalog(
    candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> bool:
    if not candidates:
        return True
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        if str(candidate.get("action") or "") == SemanticAction.REQUEST_TOOL_MODE.value:
            return True
        if str(candidate.get("tool_mode") or "").strip():
            return True
        slots = candidate.get("slots")
        if isinstance(slots, Mapping) and str(slots.get("llm_tool_mode") or "").strip():
            return True
    return False


_COMMAND_LIKE_TERMS = frozenset(
    {
        "сделай",
        "сделать",
        "создай",
        "создать",
        "добавь",
        "добавить",
        "установи",
        "установить",
        "поставь",
        "поставить",
        "назначь",
        "назначить",
        "выбери",
        "выбрать",
        "переключи",
        "переключить",
        "подтверди",
        "отклони",
        "отменить",
        "отмени",
        "измени",
        "изменить",
        "свяжи",
        "связать",
        "дочерним",
        "родителем",
        "иерарх",
        "тип",
        "режим",
        "признак",
        "команда",
        "command",
        "set",
        "make",
        "create",
        "add",
        "change",
        "switch",
        "select",
        "confirm",
        "reject",
        "type",
        "mode",
        "feature",
    }
)


def _looks_like_semantic_command(text: str) -> bool:
    normalized = " ".join(str(text or "").lower().replace(".", " ").split())
    if not normalized:
        return False
    if "?" in str(text or ""):
        return False
    tokens = tuple(normalized.replace(",", " ").replace(":", " ").split())
    if any(token in _COMMAND_LIKE_TERMS for token in tokens):
        return True
    return any(term in normalized for term in ("сделай ", "создай ", "set ", "make "))


def _load_settings(settings_manager) -> SelectionSemanticsSettingsViewModel:
    if settings_manager is None:
        return SelectionSemanticsSettingsViewModel()
    return SelectionSemanticsSettingsViewModel.load(settings_manager)


def _settings_from_payload(payload: Mapping[str, Any]) -> SelectionSemanticsSettingsViewModel:
    return SelectionSemanticsSettingsViewModel(
        enabled=bool(payload.get("enabled", True)),
        process_voice_annotations=bool(payload.get("process_voice_annotations", True)),
        voice_annotation_semantic_policy=str(
            payload.get("voice_annotation_semantic_policy")
            or "fast_skip_non_commands"
        ),
        process_manual_text=bool(payload.get("process_manual_text", True)),
        decision_mode=str(payload.get("decision_mode") or "rules_then_llm_assistive"),
        auto_apply_high_confidence=bool(payload.get("auto_apply_high_confidence", True)),
        min_rule_confidence_to_apply=float(
            payload.get("min_rule_confidence_to_apply", 0.72)
        ),
        min_llm_confidence_to_apply=float(
            payload.get("min_llm_confidence_to_apply", 0.72)
        ),
        require_confirmation_for_llm=bool(payload.get("require_confirmation_for_llm", True)),
        require_confirmation_on_conflict=bool(
            payload.get("require_confirmation_on_conflict", True)
        ),
        show_diagnostics=bool(payload.get("show_diagnostics", True)),
        visual_context_input_mode=str(
            payload.get("visual_context_input_mode") or "disabled_diagnostic"
        ),
        rules_catalog_path=str(
            (payload.get("rules") or {}).get("catalog_path", "")
            if isinstance(payload.get("rules"), Mapping)
            else ""
        ).strip(),
        context_include_full_map=bool(
            (payload.get("context") or {}).get("include_full_map", False)
            if isinstance(payload.get("context"), Mapping)
            else False
        ),
        context_recent_element_limit=int(
            (payload.get("context") or {}).get("recent_element_limit", 5)
            if isinstance(payload.get("context"), Mapping)
            else 5
        ),
        store_last_decision=bool(
            (payload.get("debug") or {}).get("store_last_decision", True)
            if isinstance(payload.get("debug"), Mapping)
            else True
        ),
    )


def _deep_merge(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(dict(result[key]), value)
        else:
            result[key] = value
    return result


def _load_rules(
    settings: SelectionSemanticsSettingsViewModel,
) -> tuple[tuple[Any, ...], tuple[dict[str, Any], ...]]:
    catalog_path = str(getattr(settings, "rules_catalog_path", "") or "").strip()
    if not catalog_path:
        return default_rules(), ()
    try:
        return rules_from_catalog(load_rule_catalog_file(catalog_path)), ()
    except Exception as exc:
        logger.exception("selection_semantics.rule_catalog_load_failed")
        return (
            (),
            (
                diagnostic(
                    "selection_semantics.rule_catalog_load_failed",
                    str(exc),
                    severity="error",
                    rules_catalog_path=catalog_path,
                ),
            ),
        )
