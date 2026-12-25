from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .domain.collection import IndustrialCollectionManifest
from .domain.exports import IndustrialExportManifest
from .domain.manifests import IndustrialCvArtifactLayout
from .domain.promotion_audit import IndustrialPromotionApplyAudit
from .domain.review import IndustrialReviewDecision
from .domain.review_audit import IndustrialReviewDecisionAudit
from .execution.runner import IndustrialCvPlanRunResult
from .export_repository import IndustrialExportRepository
from .review_repository import IndustrialReviewRepository
from .run_repository import IndustrialRunRepository
from .store_contracts import IndustrialCvPersistenceError, IndustrialCvStoredRun


@dataclass(frozen=True)
class IndustrialCvRunStore:
    layout: IndustrialCvArtifactLayout
    session_id: str

    @classmethod
    def at(cls, root: str | Path, *, session_id: str) -> "IndustrialCvRunStore":
        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            raise ValueError("Industrial CV store session_id is required.")
        return cls(
            layout=IndustrialCvArtifactLayout(Path(root)),
            session_id=normalized_session_id,
        )

    @property
    def run(self) -> IndustrialRunRepository:
        return IndustrialRunRepository(self.layout, self.session_id)

    @property
    def review(self) -> IndustrialReviewRepository:
        return IndustrialReviewRepository(self.layout, self.session_id)

    @property
    def export(self) -> IndustrialExportRepository:
        return IndustrialExportRepository(self.layout, self.session_id)

    def persist(self, result: IndustrialCvPlanRunResult) -> IndustrialCvStoredRun:
        return self.run.persist(result)

    def list_runs(self) -> tuple[dict[str, Any], ...]:
        return self.run.list_runs()

    def append_review_decision(
        self, decision: IndustrialReviewDecision
    ) -> IndustrialReviewDecision:
        return self.review.append_review_decision(decision)

    def list_review_decisions(self) -> tuple[IndustrialReviewDecision, ...]:
        return self.review.list_review_decisions()

    def publish_corrected_review_decision(
        self,
        decision: IndustrialReviewDecision,
        corrected_mask_png: bytes,
    ) -> IndustrialReviewDecision:
        return self.review.publish_corrected_review_decision(
            decision,
            corrected_mask_png,
        )

    def append_review_decision_audit(
        self,
        audit: IndustrialReviewDecisionAudit | dict[str, Any],
        *,
        allow_workflow_not_ready: bool = False,
    ) -> IndustrialReviewDecisionAudit:
        return self.review.append_review_decision_audit(
            audit, allow_workflow_not_ready=allow_workflow_not_ready
        )

    def validate_review_decision_audit_authority(
        self,
        audit: IndustrialReviewDecisionAudit | dict[str, Any],
        *,
        decision: IndustrialReviewDecision | None = None,
    ) -> IndustrialReviewDecisionAudit:
        return self.review.validate_review_decision_audit_authority(
            audit, decision=decision
        )

    def list_review_decision_audits(self) -> tuple[IndustrialReviewDecisionAudit, ...]:
        return self.review.list_review_decision_audits()

    def append_promotion_apply_audit(
        self, audit: IndustrialPromotionApplyAudit | dict[str, Any]
    ) -> IndustrialPromotionApplyAudit:
        return self.review.append_promotion_apply_audit(audit)

    def validate_promotion_apply_audit_authority(
        self, audit: IndustrialPromotionApplyAudit | dict[str, Any]
    ) -> IndustrialPromotionApplyAudit:
        return self.review.validate_promotion_apply_audit_authority(audit)

    def list_promotion_apply_audits(self) -> tuple[IndustrialPromotionApplyAudit, ...]:
        return self.review.list_promotion_apply_audits()

    def build_markup_promotion_patch(
        self,
        *,
        run_id: str,
        markup_candidate_id: str,
        target_ref: str = "",
        name: str = "",
        operation: str = "create",
        expected_target_revision: str = "",
    ) -> dict[str, Any]:
        return self.review.build_markup_promotion_patch(
            run_id=run_id,
            markup_candidate_id=markup_candidate_id,
            target_ref=target_ref,
            name=name,
            operation=operation,
            expected_target_revision=expected_target_revision,
        )

    def write_export_manifest(
        self,
        *,
        run_id: str,
        artifact_keys: tuple[str, ...] | list[str] = (),
        require_review: bool = True,
        metadata: dict[str, Any] | None = None,
        allow_workflow_not_ready: bool = False,
    ) -> str:
        return self.export.write_export_manifest(
            run_id=run_id,
            artifact_keys=artifact_keys,
            require_review=require_review,
            metadata=metadata,
            allow_workflow_not_ready=allow_workflow_not_ready,
        )

    def read_export_manifest(self) -> IndustrialExportManifest:
        return self.export.read_export_manifest()

    def write_collection_manifest(
        self,
        *,
        run_id: str,
        label_trust: str = "unreviewed",
        metadata: dict[str, Any] | None = None,
        allow_workflow_not_ready: bool = False,
    ) -> str:
        return self.export.write_collection_manifest(
            run_id=run_id,
            label_trust=label_trust,
            metadata=metadata,
            allow_workflow_not_ready=allow_workflow_not_ready,
        )

    def read_collection_manifest(self) -> IndustrialCollectionManifest:
        return self.export.read_collection_manifest()

    def read_manifest(self):
        return self.run.read_manifest()


__all__ = [
    "IndustrialCvPersistenceError",
    "IndustrialCvRunStore",
    "IndustrialCvStoredRun",
]
