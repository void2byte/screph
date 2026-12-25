from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from screen_selector.cv.candidate_to_markup import (
    canonical_markup_apply_transaction,
    prepare_candidate_to_markup_apply,
    raise_for_candidate_to_markup_rollback_failure,
    rollback_candidate_to_markup_apply,
)

from .promotion_audit_builder import (
    build_applied_promotion_audit,
    build_failed_promotion_audit,
)
from .promotion_audit_service import (
    persist_promotion_apply_audit,
    preflight_promotion_apply_audit_persistence,
)

logger = logging.getLogger(__name__)


class IndustrialCanonicalMutationPort(Protocol):
    def add_element(self, value: object) -> object: ...

    def update_element(self, value: object) -> object: ...

    def add_feature(self, value: object) -> object: ...

    def update_feature(self, value: object) -> object: ...


def execute_industrial_canonical_apply(
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    audit_context: Mapping[str, Any],
    workflow_status: Mapping[str, Any],
    current_run_id: str,
    markup_refs_ref: str,
    canvas: IndustrialCanonicalMutationPort,
    apply_preview: Mapping[str, Any],
    audit_store_config: tuple[Path, str] | None,
    refresh_target: Callable[[str, str], None],
    publish_audit: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    apply_plan = prepare_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label="Industrial canonical markup apply",
    )
    target_kind = apply_plan.target_kind
    target_ref = apply_plan.target_ref
    applied_audit = build_applied_promotion_audit(
        patch=patch,
        review=review,
        audit=audit_context,
        target_kind=target_kind,
        target_ref=target_ref,
        operation=apply_plan.operation,
        expected_target_revision=apply_plan.expected_target_revision,
        actual_target_revision=apply_plan.actual_target_revision,
        run_id=current_run_id,
        markup_refs_ref=markup_refs_ref,
        workflow_status=workflow_status,
    )
    preflight_promotion_apply_audit_persistence(
        audit_store_config,
        applied_audit,
    )
    mutation_name = (
        f"add_{target_kind}"
        if apply_plan.operation == "create"
        else f"update_{target_kind}"
    )
    mutation = getattr(canvas, mutation_name, None)
    if not callable(mutation):
        raise ValueError(
            f"CanvasController.{mutation_name} is required for Industrial "
            "canonical markup apply."
        )

    def failed_audit(error: Exception, rollback: object) -> dict[str, Any]:
        payload = build_failed_promotion_audit(
            patch=patch,
            review=review,
            audit=audit_context,
            target_kind=target_kind,
            target_ref=target_ref,
            operation=apply_plan.operation,
            expected_target_revision=apply_plan.expected_target_revision,
            actual_target_revision=apply_plan.actual_target_revision,
            error=error,
            rollback=rollback,
            run_id=str(
                audit_context.get("run_id") or review.get("run_id") or ""
            ),
            markup_refs_ref=str(audit_context.get("markup_refs_ref") or ""),
            workflow_status=workflow_status,
        )
        payload = persist_promotion_apply_audit(
            audit_store_config,
            payload,
            required_after_mutation=False,
        )
        publish_audit(payload)
        return payload

    def mutate_refresh_and_persist() -> dict[str, Any]:
        try:
            mutation(apply_plan.target)
            refresh_target(target_kind, target_ref)
        except Exception as exc:
            rollback = rollback_candidate_to_markup_apply(apply_plan, canvas=canvas)
            failed_audit(exc, rollback)
            logger.exception("industrial.canonical_apply.mutation_failed")
            raise_for_candidate_to_markup_rollback_failure(
                rollback,
                original_error=exc,
            )
            raise
        try:
            return persist_promotion_apply_audit(
                audit_store_config,
                applied_audit,
                required_after_mutation=True,
            )
        except Exception as exc:
            rollback = rollback_candidate_to_markup_apply(apply_plan, canvas=canvas)
            failed_audit(exc, rollback)
            logger.exception("industrial.canonical_apply.audit_persistence_failed")
            raise_for_candidate_to_markup_rollback_failure(
                rollback,
                original_error=exc,
            )
            raise

    with canonical_markup_apply_transaction(canvas):
        persisted_audit = mutate_refresh_and_persist()
    return {
        "schema_version": str(
            patch.get("schema_version") or "industrial-markup-promotion.v2"
        ),
        "target_kind": target_kind,
        "target_ref": target_ref,
        "operation": apply_plan.operation,
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "markup_candidate_id": str(patch.get("markup_candidate_id") or ""),
        "decision_id": str(patch.get("decision_id") or ""),
        "applied": True,
        "audit": persisted_audit,
        "apply_preview": dict(apply_preview),
    }
