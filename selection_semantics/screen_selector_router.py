"""Apply semantic command intents to the Screph selector GUI."""

from __future__ import annotations

from ui_common import notifications

import json
import logging
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping
from uuid import uuid4

from PySide6.QtCore import QObject, Signal, Slot

from screen_selector.selector.application.annotation_targets import (
    parse_annotation_target_ref,
)

from .action_handlers import (
    SemanticActionApplyContext,
    BoundSemanticAction,
    build_default_selector_action_registry,
)
from .diagnostics import diagnostic
from .intents import SemanticAction, SemanticContext, SemanticIntent
from .selection_context import SelectionContextProvider, subject_kind_value
from .review_state import SemanticReviewState
from .visual_context_preview import build_visual_context_preview_payload

logger = logging.getLogger(__name__)

SEMANTIC_DIAGNOSTIC_HISTORY_LIMIT = 25
SEMANTIC_PENDING_REVIEW_LIMIT = 25
SEMANTIC_REVIEW_HISTORY_LIMIT = 25
SEMANTIC_DIAGNOSTIC_SHOW_CODES = {
    "selection_semantics.ambiguous_rules",
    "selection_semantics.llm_rule_conflict",
    "selection_semantics.review_required",
}


@dataclass(frozen=True)
class _PendingReview:
    preview: dict[str, Any]
    bound: BoundSemanticAction
    state: SemanticReviewState


class ScreenSelectorSemanticCommandRouter(QObject):
    intent_preview_ready = Signal(object)
    intent_review_queued = Signal(object)
    intent_review_resolved = Signal(object)

    def __init__(
        self,
        *,
        main_window,
        bridge,
        parent=None,
        context_provider=None,
        action_registry=None,
    ) -> None:
        qt_parent = parent if isinstance(parent, QObject) else None
        if qt_parent is None and isinstance(main_window, QObject):
            qt_parent = main_window
        super().__init__(qt_parent)
        self.main_window = main_window
        self.bridge = bridge
        self.context_provider = context_provider or SelectionContextProvider(
            main_window=main_window
        )
        self.action_registry = action_registry or build_default_selector_action_registry()
        self.last_preview: dict[str, Any] | None = None
        self._pending_reviews: list[_PendingReview] = []
        self._applying_reviews: dict[str, _PendingReview] = {}
        self._review_history: list[dict[str, Any]] = []
        self._diagnostic_history: list[dict[str, Any]] = []
        self.bridge.intent_detected.connect(self.apply_intent)
        review_signal = getattr(self.bridge, "intent_review_requested", None)
        if review_signal is not None:
            review_signal.connect(self.preview_intent)
        self.bridge.diagnostic.connect(self.show_diagnostic)
        self.bridge.no_intent_detected.connect(self._on_no_intent)

    def reload_settings(self) -> None:
        reloader = getattr(self.bridge, "reload_settings", None)
        if callable(reloader):
            reloader()

    def apply_settings(self, settings: Mapping[str, Any] | None = None) -> None:
        applier = getattr(self.bridge, "apply_settings", None)
        if callable(applier):
            applier(settings)

    def build_context(
        self,
        target_id: str = "",
        *,
        source: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> SemanticContext:
        target_kind, resolved_target_id = self._resolve_target(target_id)
        subject = self._selection_subject()
        mode = self._current_mode()
        merged_metadata = dict(metadata or {})
        merged_metadata["pending_review_id"] = (
            self._pending_reviews[-1].preview["review_id"] if self._pending_reviews else ""
        )
        selector_context = self._selector_context()
        merged_metadata.setdefault("mode_catalog", self._mode_catalog())
        merged_metadata.setdefault("selector_context", selector_context)
        merged_metadata.setdefault(
            "selection_vision_context",
            self._selection_vision_context_payload(selector_context),
        )
        return SemanticContext(
            target_kind=target_kind,
            target_id=resolved_target_id,
            selection_subject_kind=subject_kind_value(subject),
            selection_subject_id=str(getattr(subject, "id", "") or ""),
            current_mode=mode,
            source=source,
            metadata=merged_metadata,
        )

    def current_visual_context_payload(
        self,
        target_id: str = "",
        *,
        source: str = "visual_context_preview",
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        context = self.build_context(
            str(target_id or ""),
            source=str(source or "visual_context_preview"),
            metadata=metadata,
        )
        payload = context.metadata.get("selection_vision_context")
        if not isinstance(payload, Mapping):
            logger.error("selection_semantics.visual_context_payload_missing")
            return {
                "diagnostics": [
                    diagnostic(
                        "selection_semantics.visual_context_payload_invalid",
                        "Current selection visual context payload is missing.",
                        severity="error",
                    )
                ]
            }
        return dict(payload)

    def current_visual_context_preview(
        self,
        target_id: str = "",
        *,
        source: str = "visual_context_preview",
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return build_visual_context_preview_payload(
            self.current_visual_context_payload(
                str(target_id or ""),
                source=str(source or "visual_context_preview"),
                metadata=metadata,
            )
        )

    def accept_voice_annotation(self, target_id: str, text: str) -> None:
        context = self.build_context(target_id, source="voice_annotation")
        self.bridge.accept_text(str(text or ""), context.to_dict())

    def accept_manual_text_command(self, text: str) -> None:
        context = self.build_context("", source="voice_command")
        self.bridge.accept_text(str(text or ""), context.to_dict())

    def accept_voice_text_command(self, text: str) -> bool:
        if self._visual_context_input_enabled():
            return self.accept_current_visual_context_command(
                str(text or ""),
                source="voice_command",
            )
        self.accept_manual_text_command(str(text or ""))
        return True

    def accept_current_visual_context_command(
        self,
        supplemental_text: str = "",
        *,
        target_id: str = "",
        source: str = "visual_context_command",
    ) -> bool:
        context = self.build_context(str(target_id or ""), source=source)
        visual_payload = context.metadata.get("selection_vision_context")
        if not isinstance(visual_payload, Mapping):
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.visual_context_payload_invalid",
                    "Current selection visual context payload is missing.",
                    severity="error",
                )
            )
            return False
        diagnostics = [
            dict(item)
            for item in list(visual_payload.get("diagnostics") or [])
            if isinstance(item, Mapping)
        ]
        for item in diagnostics:
            self.show_diagnostic(item)
        if any(str(item.get("severity") or "") == "error" for item in diagnostics):
            return False
        visual_ref = str(visual_payload.get("visual_context_ref") or "").strip()
        summary = (
            dict(visual_payload.get("visual_summary") or {})
            if isinstance(visual_payload.get("visual_summary"), Mapping)
            else {}
        )
        summary = _summary_with_supplemental_text(summary, supplemental_text)
        if not visual_ref and not summary:
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.visual_context_ref_required",
                    "Current selection visual context requires a ref or summary.",
                    severity="error",
                )
            )
            return False
        accepter = getattr(self.bridge, "accept_visual_context_ref", None)
        if not callable(accepter):
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.visual_context_bridge_missing",
                    "Semantic bridge has no accept_visual_context_ref method.",
                    severity="error",
                )
            )
            return False
        accepter(visual_ref, context.to_dict(), summary)
        return True

    @Slot(object)
    def apply_intent(self, payload: object) -> bool:
        try:
            if isinstance(payload, SemanticIntent):
                intent = payload
            elif isinstance(payload, Mapping):
                intent = SemanticIntent.from_mapping(payload)
            else:
                raise TypeError(f"Unsupported intent payload: {type(payload).__name__}")
            if intent.requires_review:
                self.preview_intent(intent)
                return False
            router_result = self._apply_router_intent(intent)
            if router_result is not None:
                return bool(router_result)
            result = self._apply_intent(intent)
            if result:
                self._status(
                    self.tr("Semantic command applied: {action}").format(
                        action=intent.action
                    )
                )
            else:
                self.show_diagnostic(
                    diagnostic(
                        "selection_semantics.apply_failed",
                        "Semantic command was not applied. See logs for details.",
                        severity="warning",
                        intent=intent.to_dict(),
                    )
                )
            return result
        except Exception as exc:
            logger.exception("selection_semantics.apply_failed")
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.apply_failed",
                    str(exc),
                    severity="error",
                )
            )
            return False

    @Slot(object)
    def show_diagnostic(self, payload: object) -> None:
        item = dict(payload) if isinstance(payload, Mapping) else {}
        code = str(item.get("code") or "selection_semantics.diagnostic")
        message = str(item.get("message") or code)
        severity = str(item.get("severity") or "warning")
        if severity == "error":
            logger.error("%s: %s", code, message)
        elif severity == "warning":
            logger.warning("%s: %s", code, message)
        else:
            logger.info("%s: %s", code, message)
        self._status(f"{code}: {message}")
        self._record_diagnostic(item)
        if severity == "error":
            notifications.warning(
                self.main_window,
                self.tr("Semantic command error"),
                f"{code}\n\n{message}",
            )

    @Slot(object)
    def _on_no_intent(self, payload: object) -> None:
        item = payload if isinstance(payload, Mapping) else {}
        diagnostics = item.get("diagnostics") if isinstance(item, Mapping) else None
        if diagnostics:
            logger.debug("selection_semantics.no_intent: %s", diagnostics)
            self._status("selection_semantics.no_intent")
        elif item:
            if not item.get("code") and self._pending_reviews:
                logger.debug(
                    "selection_semantics.no_intent_after_review_queued: %s",
                    item,
                )
                return
            self._record_diagnostic(dict(item))
            self._status(
                f"{item.get('code') or 'selection_semantics.no_intent'}: "
                f"{item.get('message') or ''}"
            )

    def _record_diagnostic(self, item: Mapping[str, Any]) -> None:
        normalized = dict(item)
        normalized["code"] = str(
            normalized.get("code") or "selection_semantics.diagnostic"
        )
        normalized["severity"] = str(normalized.get("severity") or "warning")
        normalized["message"] = str(normalized.get("message") or normalized["code"])
        self._diagnostic_history.append(normalized)
        if len(self._diagnostic_history) > SEMANTIC_DIAGNOSTIC_HISTORY_LIMIT:
            self._diagnostic_history = self._diagnostic_history[
                -SEMANTIC_DIAGNOSTIC_HISTORY_LIMIT:
            ]
        updater = getattr(
            getattr(self.main_window, "info_panel_controller", None),
            "update_project_diagnostics",
            None,
        )
        if not callable(updater):
            return
        severities = {
            str(item.get("severity") or "warning") for item in self._diagnostic_history
        }
        status = "error" if "error" in severities else "partial"
        updater(
            self._diagnostic_history_text(),
            status=status,
            issue_count=len(self._diagnostic_history),
            show=(
                normalized["severity"] == "error"
                or normalized["code"] in SEMANTIC_DIAGNOSTIC_SHOW_CODES
            ),
        )

    def _diagnostic_history_text(self) -> str:
        blocks: list[str] = []
        for item in self._diagnostic_history:
            code = str(item.get("code") or "selection_semantics.diagnostic")
            severity = str(item.get("severity") or "warning")
            message = str(item.get("message") or code)
            details = {
                key: value
                for key, value in item.items()
                if key not in {"code", "severity", "message"}
            }
            block = f"[{severity}] {code}: {message}"
            if details:
                block = (
                    f"{block}\n"
                    f"{json.dumps(details, ensure_ascii=False, indent=2, default=str)}"
                )
            blocks.append(block)
        return "\n\n".join(blocks)

    def _apply_intent(self, intent: SemanticIntent) -> bool:
        return self.action_registry.apply(
            intent,
            self._action_context(),
        )

    def _apply_router_intent(self, intent: SemanticIntent) -> bool | None:
        action = str(intent.action or "")
        if action in {
            SemanticAction.CONFIRM_PENDING_REVIEW.value,
            SemanticAction.REJECT_PENDING_REVIEW.value,
        } and not str((intent.slots or {}).get("review_id") or intent.target_id or "").strip():
            self._show_review_not_found()
            return False
        if action == SemanticAction.CONFIRM_PENDING_REVIEW.value:
            review_id = str((intent.slots or {}).get("review_id") or intent.target_id or "")
            return self.confirm_review(review_id)
        if action == SemanticAction.REJECT_PENDING_REVIEW.value:
            review_id = str((intent.slots or {}).get("review_id") or intent.target_id or "")
            return self.reject_review(review_id, reason=intent.source_text)
        return None

    @Slot(object)
    def preview_intent(self, payload: object) -> dict[str, Any]:
        try:
            bound = self.action_registry.bind(
                self._intent_from_payload(payload), self._action_context(),
            )
            validation = self.action_registry.validate_bound(bound, self._action_context())
            preview_payload = {
                "intent": deepcopy(bound.intent.to_dict()),
                "validation": deepcopy(validation.to_dict()),
                "decision_explanation": _decision_explanation(bound.intent),
            }
            if validation.can_apply and self._should_queue_review(payload, bound.intent):
                try:
                    if len(self._pending_reviews) >= SEMANTIC_PENDING_REVIEW_LIMIT:
                        raise ValueError("Resolve pending semantic reviews before adding another")
                    state = self.context_provider.capture_review_state(bound)
                except Exception as exc:
                    item = diagnostic(
                        "selection_semantics.review_context_unavailable", str(exc),
                        severity="warning",
                    )
                    preview_payload["validation"]["can_apply"] = False
                    preview_payload["validation"]["diagnostics"].append(item)
                    self.show_diagnostic(item)
                else:
                    preview_payload.update(
                        review_id=self._next_review_id(), review_status="pending",
                        preconditions=state.to_dict(),
                    )
                    self._pending_reviews.append(_PendingReview(
                        deepcopy(preview_payload), bound, state,
                    ))
                    self.intent_review_queued.emit(deepcopy(preview_payload))
            self.last_preview = deepcopy(preview_payload)
            self.intent_preview_ready.emit(deepcopy(preview_payload))
            self._show_preview_status(preview_payload)
            for item in validation.diagnostics:
                self.show_diagnostic(dict(item))
            return deepcopy(preview_payload)
        except Exception as exc:
            logger.exception("selection_semantics.preview_failed")
            self.show_diagnostic(diagnostic(
                "selection_semantics.preview_failed", str(exc), severity="warning",
            ))
            return {}

    def pending_review_previews(self) -> list[dict[str, Any]]:
        return [deepcopy(item.preview) for item in self._pending_reviews]

    def pending_review_count(self) -> int:
        return len(self._pending_reviews)

    def review_history(self) -> list[dict[str, Any]]:
        """Bounded terminal receipts; a failed receipt is never an executable retry."""
        return deepcopy(self._review_history)

    def _finish_review(self, review: _PendingReview, **outcome) -> None:
        identity = review.preview["review_id"]
        self._applying_reviews.pop(identity)
        receipt = deepcopy(review.preview)
        receipt.update(deepcopy(outcome))
        receipt["review_status"] = receipt["status"]
        self._review_history.append(receipt)
        del self._review_history[:-SEMANTIC_REVIEW_HISTORY_LIMIT]
        self.intent_review_resolved.emit(deepcopy(receipt))

    def confirm_review(self, review_id: str = "") -> bool:
        review = self._claim_pending_review(review_id)
        if review is None:
            self._show_review_not_found(review_id)
            return False
        attempted = False
        applied = False
        status = "stale"
        error = ""
        current_validation = None
        try:
            current_state = self.context_provider.capture_review_state(review.bound)
            if not review.state.matches(current_state):
                error = "The project, source, or reviewed objects changed; create a new preview."
            else:
                validation = self.action_registry.validate_bound(
                    review.bound, self._action_context(),
                )
                current_validation = validation.to_dict()
                if not validation.can_apply:
                    error = "The reviewed action no longer passes validation; create a new preview."
                else:
                    attempted = True
                    applied = bool(self.action_registry.apply_bound(
                        review.bound, self._action_context(),
                    ))
                    status = "confirmed" if applied else "failed"
                    if not applied:
                        error = "The owner did not report successful application; inspect the state before a new preview."
        except Exception as exc:
            logger.exception("selection_semantics.review_confirm_failed")
            status = "failed" if attempted else "stale"
            error = str(exc)
        # Record the terminal outcome before notifying UI, including partially applied failures.
        self._finish_review(
            review, status=status, applied=applied, execution_attempted=attempted,
            error=error, current_validation=current_validation,
            requires_new_preview=not applied,
        )
        if applied:
            self._status(f"selection_semantics.review.confirmed: {review.bound.intent.action}")
        else:
            self.show_diagnostic(diagnostic(
                "selection_semantics.review_stale" if status == "stale"
                else "selection_semantics.review_confirm_failed",
                error, severity="warning", review_id=review.preview["review_id"],
                execution_attempted=attempted, requires_new_preview=True,
            ))
        return applied

    def reject_review(self, review_id: str = "", reason: str = "") -> bool:
        review = self._claim_pending_review(review_id)
        if review is None:
            self._show_review_not_found(review_id)
            return False
        self._finish_review(
            review, status="rejected", applied=False, execution_attempted=False,
            reason=str(reason or ""),
        )
        self._status(f"selection_semantics.review.rejected: {review.bound.intent.action}")
        return True

    def clear_pending_reviews(self) -> None:
        if self._applying_reviews:
            return
        count = len(self._pending_reviews)
        for review in list(self._pending_reviews):
            claimed = self._claim_pending_review(review.preview["review_id"])
            if claimed is not None:
                self._finish_review(
                    claimed, status="cleared", applied=False, execution_attempted=False,
                )
        self.intent_review_resolved.emit({
            "status": "cleared", "applied": False, "cleared_count": count,
        })

    def _intent_from_payload(self, payload: object) -> SemanticIntent:
        if isinstance(payload, SemanticIntent):
            return payload
        if isinstance(payload, Mapping):
            raw_intent = payload.get("intent")
            if isinstance(raw_intent, Mapping):
                return SemanticIntent.from_mapping(raw_intent)
            return SemanticIntent.from_mapping(payload)
        raise TypeError(f"Unsupported intent preview payload: {type(payload).__name__}")

    def _show_preview_status(self, payload: Mapping[str, Any]) -> None:
        validation = payload.get("validation") if isinstance(payload, Mapping) else {}
        preview = validation.get("preview") if isinstance(validation, Mapping) else {}
        intent = payload.get("intent") if isinstance(payload, Mapping) else {}
        action = str(intent.get("action") or preview.get("action") or "")
        target_kind = str(preview.get("target_kind") or "")
        target_id = str(preview.get("target_id") or "")
        can_apply = (
            bool(validation.get("can_apply"))
            if isinstance(validation, Mapping)
            else False
        )
        state = "ready" if can_apply else "blocked"
        self._status(
            f"selection_semantics.preview.{state}: {action} -> {target_kind}:{target_id}"
        )

    def _action_context(self) -> SemanticActionApplyContext:
        info_panel = getattr(self.main_window, "info_panel_controller", None)
        return SemanticActionApplyContext(
            main_window=self.main_window,
            info_panel=info_panel,
            target_id_or_current=self._target_id_or_current,
            previous_element_id=self._previous_element_id,
            request_tool_mode=self._request_tool_mode,
            show_diagnostic=self.show_diagnostic,
        )

    def _should_queue_review(self, payload: object, intent: SemanticIntent) -> bool:
        if intent.requires_review:
            return True
        if not isinstance(payload, Mapping):
            return False
        diagnostic_payload = payload.get("diagnostic")
        if isinstance(diagnostic_payload, Mapping):
            return (
                str(diagnostic_payload.get("code") or "")
                == "selection_semantics.review_required"
            )
        return False

    def _next_review_id(self) -> str:
        return f"semantic_review_{uuid4().hex}"

    def _claim_pending_review(self, review_id: str = "") -> _PendingReview | None:
        if self._applying_reviews:
            return None
        normalized_id = str(review_id or "").strip()
        if not self._pending_reviews:
            return None
        if not normalized_id:
            normalized_id = self._pending_reviews[-1].preview["review_id"]
        for index, item in enumerate(self._pending_reviews):
            if item.preview["review_id"] == normalized_id:
                review = self._pending_reviews.pop(index)
                self._applying_reviews[normalized_id] = review
                return review
        return None

    def _show_review_not_found(self, review_id: str = "") -> None:
        previous = next((
            item for item in reversed(self._review_history)
            if item["review_id"] == str(review_id or "").strip()
        ), None)
        self.show_diagnostic(
            diagnostic(
                "selection_semantics.review_not_found",
                "Semantic command review is absent, in progress, or already resolved.",
                severity="warning",
                review_id=str(review_id or ""),
                previous_status=previous["status"] if previous else "",
            )
        )

    def _request_tool_mode(self, intent: SemanticIntent) -> bool:
        tools_panel = getattr(self.main_window, "tools_panel", None)
        if tools_panel is None:
            raise RuntimeError("ToolsPanel is not available")
        setter = getattr(tools_panel, "set_mode_by_semantics", None)
        if not callable(setter):
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.tool_mode_not_found",
                    "ToolsPanel cannot apply semantic tool mode directly.",
                    severity="warning",
                    tool_purpose=intent.tool_purpose,
                    tool_shape=intent.tool_shape,
                    feature_kind=intent.feature_kind,
                )
            )
            return False
        if setter(
            purpose=intent.tool_purpose,
            shape=intent.tool_shape,
            feature_kind=intent.feature_kind,
        ):
            return True
        self.show_diagnostic(
            diagnostic(
                "selection_semantics.tool_mode_not_found",
                "Semantic tool mode was not found.",
                severity="warning",
                tool_purpose=intent.tool_purpose,
                tool_shape=intent.tool_shape,
                feature_kind=intent.feature_kind,
            )
        )
        return False

    def _resolve_target(self, target_id: str) -> tuple[str, str]:
        raw = str(target_id or "").strip()
        ref = parse_annotation_target_ref(raw)
        if ref is not None:
            return str(ref.target_kind or ""), str(ref.target_id or "")
        return self.context_provider.resolve_target(raw)

    def _selection_subject(self):
        return self.context_provider.selection_subject()

    def _target_id_or_current(self, intent: SemanticIntent, kind: str) -> str:
        target_id = str(intent.target_id or "").strip()
        if target_id:
            return target_id
        subject = self._selection_subject()
        if subject_kind_value(subject) == kind:
            return str(subject.id or "")
        return ""

    def _current_mode(self) -> str:
        return self.context_provider.current_mode()

    def _mode_catalog(self) -> list[dict[str, Any]]:
        return self.context_provider.mode_catalog()

    def _selector_context(self) -> dict[str, Any]:
        return self.context_provider.selector_context()

    def _selection_vision_context_payload(
        self,
        selector_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        provider = getattr(self.context_provider, "selection_vision_context", None)
        if not callable(provider):
            return {}
        try:
            visual_context = provider(selector_context)
        except Exception as exc:
            logger.exception("selection_semantics.visual_context_build_failed")
            return {
                "diagnostics": [
                    diagnostic(
                        "selection_semantics.visual_context_build_failed",
                        str(exc),
                        severity="error",
                    )
                ]
            }
        converter = getattr(visual_context, "to_semantic_visual_context", None)
        if not callable(converter):
            logger.error("selection_semantics.visual_context_payload_missing_converter")
            return {
                "diagnostics": [
                    diagnostic(
                        "selection_semantics.visual_context_payload_invalid",
                        (
                            "Selection vision context object has no "
                            "to_semantic_visual_context() converter."
                        ),
                        severity="error",
                    )
                ]
            }
        payload = converter()
        if not isinstance(payload, Mapping):
            logger.error("selection_semantics.visual_context_payload_invalid")
            return {
                "diagnostics": [
                    diagnostic(
                        "selection_semantics.visual_context_payload_invalid",
                        "Selection vision context converter returned a non-mapping payload.",
                        severity="error",
                    )
                ]
            }
        return dict(payload)

    def _previous_element_id(self, child_id: str) -> str:
        return self.context_provider.previous_element_id(child_id)

    def _visual_context_input_enabled(self) -> bool:
        checker = getattr(self.bridge, "visual_context_input_enabled", None)
        if not callable(checker):
            return False
        try:
            return bool(checker())
        except Exception as exc:
            logger.exception("selection_semantics.visual_context_settings_failed")
            self.show_diagnostic(
                diagnostic(
                    "selection_semantics.visual_context_settings_failed",
                    str(exc),
                    severity="error",
                )
            )
            return False

    def _status(self, message: str) -> None:
        updater = getattr(self.main_window, "update_status_bar", None)
        if callable(updater):
            updater(str(message or ""))


def _decision_explanation(intent: SemanticIntent) -> dict[str, Any]:
    alternatives = []
    reasons = []
    for item in intent.diagnostics:
        if item.get("code") == "selection_semantics.rule_input_requires_review":
            reasons.append(str(item.get("message") or ""))
            alternatives.extend(item.get("alternatives") or [])
        elif item.get("code") == "selection_semantics.llm_rule_conflict":
            reasons.append(str(item.get("message") or ""))
            alternatives.append(item.get("rule_intent"))
    fields = ("action", "target_kind", "target_id", "target_state", "feature_kind", "edge_type", "tool_purpose", "tool_shape")
    return {
        "source": intent.decision_source, "score": intent.confidence,
        "score_kind": intent.score_kind, "rule_id": intent.rule_id,
        "matched_phrase": intent.matched_phrase, "rationale": intent.llm_rationale,
        "reasons": reasons,
        "alternatives": [
            {key: candidate.get(key, "") for key in fields}
            for candidate in alternatives[:3] if isinstance(candidate, Mapping)
        ],
    }


def _summary_with_supplemental_text(
    summary: Mapping[str, Any],
    supplemental_text: str,
) -> dict[str, Any]:
    result = dict(summary or {})
    text = str(supplemental_text or "").strip()
    if not text:
        return result
    previous = str(result.get("text") or "").strip()
    if previous and previous != text:
        result.setdefault("selector_context_text", previous)
    result["text"] = text
    return result
