from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any

from screen_selector.cv.region_correction import decode_binary_mask_png

from .domain.promotion import (
    industrial_canonical_target_kind,
    promote_industrial_markup_ref_to_canonical_markup,
)
from .domain.promotion_audit import IndustrialPromotionApplyAudit
from .domain.review import IndustrialReviewDecision
from .domain.review_audit import (
    IndustrialReviewDecisionAudit,
)
from .store_artifacts import (
    _run_artifact_refs,
    _read_json_object,
)
from .workflow_status import industrial_workflow_status
from ..review_targets import (
    enrich_metadata_with_review_target,
)
from .store_helpers import (
    _append_jsonl,
    _read_jsonl,
    _side_effect_workflow_status,
    _review_decision_audit_from_metadata,
    _normalized_artifact_ref_for_run,
    _markup_ref_package_for_run,
    _latest_accepted_review_for_candidate,
    _accepted_review_for_promotion_audit,
    _run_artifact_root_ref,
    _restore_file,
)

from .store_context import IndustrialStoreContext


@dataclass(frozen=True)
class IndustrialReviewRepository(IndustrialStoreContext):
    def append_review_decision(
        self,
        decision: IndustrialReviewDecision,
    ) -> IndustrialReviewDecision:
        return self._append_review_decision(decision, allow_correction=False)

    def _append_review_decision(
        self,
        decision: IndustrialReviewDecision,
        *,
        allow_correction: bool,
    ) -> IndustrialReviewDecision:
        if not isinstance(decision, IndustrialReviewDecision):
            raise TypeError(
                "append_review_decision requires an IndustrialReviewDecision."
            )
        if decision.region_correction is not None and not allow_correction:
            raise ValueError(
                "Corrected Industrial decisions must be published with "
                "publish_corrected_review_decision()."
            )
        self.layout.ensure()
        manifest = self.read_manifest()
        run_refs_by_id = {
            str(
                _read_json_object(self.layout.root / run_ref).get("run_id") or ""
            ): run_ref
            for run_ref in manifest.run_refs
        }
        run_ref = decision.run_ref or run_refs_by_id.get(decision.run_id, "")
        if (
            not run_ref
            or run_ref not in manifest.run_refs
            or run_ref != run_refs_by_id.get(decision.run_id)
        ):
            raise ValueError(
                f"Industrial review references unknown run_id {decision.run_id!r}."
            )
        run_payload = _read_json_object(self.layout.root / run_ref)
        artifact_refs = dict(run_payload.get("artifact_refs", {}) or {})
        known_artifacts = set(str(value) for value in artifact_refs.values())
        known_artifacts.update(
            str(value)
            for output in dict(run_payload.get("outputs", {}) or {}).values()
            for value in dict(dict(output or {}).get("artifacts", {}) or {})
        )
        known_artifacts.update(
            str(artifact.get("path") or "")
            for output in dict(run_payload.get("outputs", {}) or {}).values()
            for artifact in dict(dict(output or {}).get("artifacts", {}) or {}).values()
            if isinstance(artifact, dict)
        )
        if decision.artifact_ref not in known_artifacts:
            raise ValueError(
                "Industrial review artifact_ref does not belong to the referenced run."
            )
        workflow = industrial_workflow_status()
        metadata = enrich_metadata_with_review_target(
            decision.metadata,
            element_id=decision.element_id,
            region_id=decision.region_id,
            feature_id=decision.feature_id,
            markup_candidate_id=decision.markup_candidate_id,
            artifact_ref=decision.artifact_ref,
            run_ref=run_ref,
        )
        metadata["workflow_status"] = dict(workflow)
        metadata["workflow_bypass"] = False
        metadata["decision_scope"] = "candidate_evidence"
        resolved = IndustrialReviewDecision(
            decision_id=decision.decision_id,
            run_id=decision.run_id,
            run_ref=run_ref,
            artifact_ref=decision.artifact_ref,
            decision=decision.decision,
            markup_candidate_id=decision.markup_candidate_id,
            element_id=decision.element_id,
            region_id=decision.region_id,
            feature_id=decision.feature_id,
            edited_geometry=decision.edited_geometry,
            notes=decision.notes,
            reviewer=decision.reviewer,
            created_at=decision.created_at,
            metadata=metadata,
            region_correction=decision.region_correction,
        )
        review_audit = _review_decision_audit_from_metadata(
            resolved,
            run_payload=run_payload,
        )
        if review_audit is not None:
            self.validate_review_decision_audit_authority(
                review_audit,
                decision=resolved,
            )
        path = self._review_decisions_path()
        rows = self.list_review_decisions()
        if any(row.decision_id == resolved.decision_id for row in rows):
            raise FileExistsError(
                f"Industrial review decision {resolved.decision_id!r} already exists."
            )
        if review_audit is not None and any(
            row.audit_id == review_audit.audit_id
            for row in self.list_review_decision_audits()
        ):
            raise FileExistsError(
                f"Industrial review decision audit {review_audit.audit_id!r} "
                "already exists."
            )
        if review_audit is None:
            _append_jsonl(path, resolved.to_dict())
            return resolved
        review_audit = IndustrialReviewDecisionAudit(
            audit_id=review_audit.audit_id,
            decision_id=review_audit.decision_id,
            decision=review_audit.decision,
            run_id=review_audit.run_id,
            run_ref=review_audit.run_ref,
            plan_id=review_audit.plan_id,
            plan_ref=review_audit.plan_ref,
            artifact_ref=review_audit.artifact_ref,
            markup_candidate_id=review_audit.markup_candidate_id,
            markup_refs_ref=review_audit.markup_refs_ref,
            actor=review_audit.actor,
            confirmed_at=review_audit.confirmed_at,
            context_revision=review_audit.context_revision,
            confirmation_id=review_audit.confirmation_id,
            confirmed=True,
            source=review_audit.source,
            workflow_status=dict(workflow),
            metadata={
                **dict(review_audit.metadata or {}),
                "workflow_status": dict(workflow),
                "workflow_bypass": metadata["workflow_bypass"],
            },
        )
        # A failed audited review must not become authority for a later apply.
        audits_path = self._review_audits_path()
        decisions_before = path.read_bytes() if path.exists() else None
        audits_before = audits_path.read_bytes() if audits_path.exists() else None
        try:
            _append_jsonl(path, resolved.to_dict())
            _append_jsonl(audits_path, review_audit.to_dict())
        except Exception:
            try:
                _restore_file(path, decisions_before)
            finally:
                _restore_file(audits_path, audits_before)
            raise
        return resolved

    def publish_corrected_review_decision(
        self,
        decision: IndustrialReviewDecision,
        corrected_mask_png: bytes,
    ) -> IndustrialReviewDecision:
        """Failure-atomically publish a corrected mask in the Industrial owner."""

        if not isinstance(decision, IndustrialReviewDecision):
            raise TypeError(
                "publish_corrected_review_decision requires "
                "IndustrialReviewDecision."
            )
        correction = decision.region_correction
        if correction is None:
            raise ValueError(
                "Corrected Industrial review decision requires region_correction."
            )
        if not isinstance(corrected_mask_png, (bytes, bytearray)):
            raise TypeError("Corrected mask artifact must be PNG bytes.")
        payload = bytes(corrected_mask_png)
        if hashlib.sha256(payload).hexdigest() != correction.corrected_sha256:
            raise ValueError("Corrected mask artifact hash does not match decision.")
        mask = decode_binary_mask_png(payload)
        if mask.shape != (correction.height, correction.width):
            raise ValueError("Corrected mask dimensions do not match decision.")
        relative = Path(correction.corrected_artifact_ref)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or tuple(relative.parts[:2]) != ("review", "artifacts")
            or relative.suffix.lower() != ".png"
        ):
            raise ValueError(
                "Corrected mask artifact_ref must be a PNG under review/artifacts."
            )

        self.layout.ensure()
        target = self.layout.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        decisions_path = self._review_decisions_path()
        audits_path = self._review_audits_path()
        decisions_before = (
            decisions_path.read_bytes() if decisions_path.exists() else None
        )
        audits_before = audits_path.read_bytes() if audits_path.exists() else None
        created = False
        if target.exists():
            if target.read_bytes() != payload:
                raise FileExistsError(
                    "Corrected mask artifact already exists with different content."
                )
        else:
            temporary = target.with_name(f".{target.name}.tmp")
            try:
                temporary.write_bytes(payload)
                temporary.replace(target)
                created = True
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
        try:
            return self._append_review_decision(decision, allow_correction=True)
        except Exception:
            _restore_file(decisions_path, decisions_before)
            _restore_file(audits_path, audits_before)
            if created:
                target.unlink(missing_ok=True)
            raise

    def list_review_decisions(self) -> tuple[IndustrialReviewDecision, ...]:
        return tuple(
            IndustrialReviewDecision.from_dict(payload)
            for payload in _read_jsonl(
                self._review_decisions_path(),
                row_description="Industrial review decision row",
            )
        )

    def append_review_decision_audit(
        self,
        audit: IndustrialReviewDecisionAudit | dict[str, Any],
        *,
        allow_workflow_not_ready: bool = False,
    ) -> IndustrialReviewDecisionAudit:
        audit = self.validate_review_decision_audit_authority(audit)
        workflow = _side_effect_workflow_status(
            operation="review decision audit append",
            allow_workflow_not_ready=allow_workflow_not_ready,
        )
        metadata = dict(audit.metadata or {})
        metadata["workflow_status"] = dict(workflow)
        metadata["workflow_bypass"] = bool(
            allow_workflow_not_ready and not bool(workflow.get("workflow_ready"))
        )
        resolved = IndustrialReviewDecisionAudit(
            audit_id=audit.audit_id,
            decision_id=audit.decision_id,
            decision=audit.decision,
            run_id=audit.run_id,
            run_ref=audit.run_ref,
            plan_id=audit.plan_id,
            plan_ref=audit.plan_ref,
            artifact_ref=audit.artifact_ref,
            markup_candidate_id=audit.markup_candidate_id,
            markup_refs_ref=audit.markup_refs_ref,
            actor=audit.actor,
            confirmed_at=audit.confirmed_at,
            context_revision=audit.context_revision,
            confirmation_id=audit.confirmation_id,
            confirmed=True,
            source=audit.source,
            workflow_status=dict(workflow),
            metadata=metadata,
        )
        if any(
            row.audit_id == resolved.audit_id
            for row in self.list_review_decision_audits()
        ):
            raise FileExistsError(
                f"Industrial review decision audit {resolved.audit_id!r} "
                "already exists."
            )
        _append_jsonl(self._review_audits_path(), resolved.to_dict())
        return resolved

    def validate_review_decision_audit_authority(
        self,
        audit: IndustrialReviewDecisionAudit | dict[str, Any],
        *,
        decision: IndustrialReviewDecision | None = None,
    ) -> IndustrialReviewDecisionAudit:
        if isinstance(audit, dict):
            audit = IndustrialReviewDecisionAudit.from_dict(audit)
        if not isinstance(audit, IndustrialReviewDecisionAudit):
            raise TypeError(
                "validate_review_decision_audit_authority requires an "
                "IndustrialReviewDecisionAudit."
            )
        self.layout.ensure()
        run_ref, run_payload = self._find_run_payload(audit.run_id)
        if audit.run_ref != run_ref:
            raise ValueError(
                "Industrial review decision audit run_ref does not match run_id."
            )
        plan_id = str(run_payload.get("plan_id") or "").strip()
        if audit.plan_id != plan_id:
            raise ValueError(
                "Industrial review decision audit plan_id does not match run."
            )
        normalized_artifact_ref = _normalized_artifact_ref_for_run(
            audit.artifact_ref,
            run_ref=run_ref,
            root=self.layout.root,
        )
        known_artifact_refs = {
            _normalized_artifact_ref_for_run(
                item,
                run_ref=run_ref,
                root=self.layout.root,
            )
            for item in _run_artifact_refs(run_payload)
            if str(item or "").strip()
        }
        if normalized_artifact_ref not in known_artifact_refs:
            raise ValueError(
                "Industrial review decision audit artifact_ref does not belong "
                "to the referenced run."
            )
        if decision is None:
            decision = next(
                (
                    item
                    for item in self.list_review_decisions()
                    if item.decision_id == audit.decision_id
                    and item.run_id == audit.run_id
                    and (not item.run_ref or item.run_ref == run_ref)
                ),
                None,
            )
            if decision is None:
                raise ValueError(
                    "Industrial review decision audit requires a persisted "
                    "review decision."
                )
        if decision is not None:
            if audit.decision_id != decision.decision_id:
                raise ValueError(
                    "Industrial review decision audit decision_id mismatch."
                )
            if audit.decision != decision.decision:
                raise ValueError("Industrial review decision audit decision mismatch.")
            if audit.markup_candidate_id != decision.markup_candidate_id:
                raise ValueError(
                    "Industrial review decision audit markup_candidate_id mismatch."
                )
            decision_artifact_ref = _normalized_artifact_ref_for_run(
                decision.artifact_ref,
                run_ref=run_ref,
                root=self.layout.root,
            )
            if normalized_artifact_ref != decision_artifact_ref:
                raise ValueError(
                    "Industrial review decision audit artifact_ref mismatch."
                )
        if audit.markup_candidate_id:
            package = _markup_ref_package_for_run(
                run_payload,
                run_ref=run_ref,
                root=self.layout.root,
            )
            if package.run_id != audit.run_id or package.plan_id != audit.plan_id:
                raise ValueError(
                    "Industrial review decision audit markup refs do not "
                    "match run/plan."
                )
            candidate = next(
                (
                    item
                    for item in package.refs
                    if item.markup_candidate_id == audit.markup_candidate_id
                ),
                None,
            )
            if candidate is None:
                raise ValueError(
                    "Industrial review decision audit references an unknown "
                    "markup candidate."
                )
            expected_markup_refs_ref = _normalized_artifact_ref_for_run(
                str(
                    dict(run_payload.get("artifact_refs", {}) or {}).get("markup_refs")
                    or ""
                ),
                run_ref=run_ref,
                root=self.layout.root,
            )
            actual_markup_refs_ref = _normalized_artifact_ref_for_run(
                audit.markup_refs_ref,
                run_ref=run_ref,
                root=self.layout.root,
            )
            if actual_markup_refs_ref != expected_markup_refs_ref:
                raise ValueError(
                    "Industrial review decision audit markup_refs_ref does "
                    "not match persisted run markup refs."
                )
            candidate_artifact_refs = {expected_markup_refs_ref}
            if candidate.source_artifact_ref:
                candidate_artifact_refs.add(
                    _normalized_artifact_ref_for_run(
                        candidate.source_artifact_ref,
                        run_ref=run_ref,
                        root=self.layout.root,
                    )
                )
            if normalized_artifact_ref not in candidate_artifact_refs:
                raise ValueError(
                    "Industrial review decision audit artifact_ref does "
                    "not match the persisted markup candidate."
                )
        return audit

    def list_review_decision_audits(self) -> tuple[IndustrialReviewDecisionAudit, ...]:
        return tuple(
            IndustrialReviewDecisionAudit.from_dict(payload)
            for payload in _read_jsonl(
                self._review_audits_path(),
                row_description="Industrial review decision audit row",
            )
        )

    def append_promotion_apply_audit(
        self,
        audit: IndustrialPromotionApplyAudit | dict[str, Any],
    ) -> IndustrialPromotionApplyAudit:
        audit = self.validate_promotion_apply_audit_authority(audit)
        self.layout.ensure()
        run_ref, run_payload = self._find_run_payload(audit.run_id)
        workflow = industrial_workflow_status()
        metadata = dict(audit.metadata or {})
        metadata["workflow_status"] = dict(workflow)
        metadata["workflow_bypass"] = False
        metadata["audit_scope"] = "canonical_markup_apply_evidence"
        resolved = IndustrialPromotionApplyAudit(
            audit_id=audit.audit_id,
            status=audit.status,
            run_id=audit.run_id,
            run_ref=run_ref,
            plan_id=audit.plan_id or str(run_payload.get("plan_id") or ""),
            markup_refs_ref=audit.markup_refs_ref,
            evidence_ref=audit.evidence_ref,
            target_kind=audit.target_kind,
            target_ref=audit.target_ref,
            element_id=audit.element_id,
            feature_id=audit.feature_id,
            candidate_id=audit.candidate_id,
            decision_id=audit.decision_id,
            patch_revision=audit.patch_revision,
            context_revision=audit.context_revision,
            confirmation_id=audit.confirmation_id,
            operation=audit.operation,
            expected_target_revision=audit.expected_target_revision,
            actual_target_revision=audit.actual_target_revision,
            actor=audit.actor,
            confirmed_at=audit.confirmed_at,
            applied_at=audit.applied_at,
            failed_at=audit.failed_at,
            rollback=audit.rollback,
            source=audit.source,
            repair_note=audit.repair_note,
            workflow_status=dict(workflow),
            metadata=metadata,
        )
        _append_jsonl(self._promotion_apply_audits_path(), resolved.to_dict())
        return resolved

    def validate_promotion_apply_audit_authority(
        self,
        audit: IndustrialPromotionApplyAudit | dict[str, Any],
    ) -> IndustrialPromotionApplyAudit:
        if isinstance(audit, dict):
            audit = IndustrialPromotionApplyAudit.from_dict(audit)
        if not isinstance(audit, IndustrialPromotionApplyAudit):
            raise TypeError(
                "validate_promotion_apply_audit_authority requires an "
                "IndustrialPromotionApplyAudit."
            )
        self.layout.ensure()
        run_ref, run_payload = self._find_run_payload(audit.run_id)
        if audit.run_ref != run_ref:
            raise ValueError(
                "Industrial promotion apply audit run_ref does not match run_id."
            )
        run_id = str(run_payload.get("run_id") or "").strip()
        plan_id = str(run_payload.get("plan_id") or "").strip()
        if audit.plan_id != plan_id:
            raise ValueError(
                "Industrial promotion apply audit plan_id does not match run."
            )
        package = _markup_ref_package_for_run(
            run_payload,
            run_ref=run_ref,
            root=self.layout.root,
        )
        if package.run_id != run_id or package.plan_id != plan_id:
            raise ValueError(
                "Industrial promotion apply audit markup refs do not match run/plan."
            )
        candidate = next(
            (
                item
                for item in package.refs
                if item.markup_candidate_id == audit.candidate_id
            ),
            None,
        )
        if candidate is None:
            raise ValueError(
                "Industrial promotion apply audit references an unknown "
                "markup candidate."
            )
        expected_target_kind = industrial_canonical_target_kind(candidate.type_id)
        if audit.target_kind != expected_target_kind:
            raise ValueError(
                "Industrial promotion apply audit target_kind does not match "
                f"candidate type {candidate.type_id!r}."
            )
        expected_markup_refs_ref = _normalized_artifact_ref_for_run(
            str(
                dict(run_payload.get("artifact_refs", {}) or {}).get("markup_refs")
                or ""
            ),
            run_ref=run_ref,
            root=self.layout.root,
        )
        actual_markup_refs_ref = _normalized_artifact_ref_for_run(
            audit.markup_refs_ref,
            run_ref=run_ref,
            root=self.layout.root,
        )
        if actual_markup_refs_ref != expected_markup_refs_ref:
            raise ValueError(
                "Industrial promotion apply audit markup_refs_ref does not "
                "match persisted run markup refs."
            )
        expected_evidence_ref = _normalized_artifact_ref_for_run(
            candidate.source_artifact_ref or expected_markup_refs_ref,
            run_ref=run_ref,
            root=self.layout.root,
        )
        actual_evidence_ref = _normalized_artifact_ref_for_run(
            audit.evidence_ref,
            run_ref=run_ref,
            root=self.layout.root,
        )
        if actual_evidence_ref != expected_evidence_ref:
            raise ValueError(
                "Industrial promotion apply audit evidence_ref does not match "
                "the persisted markup candidate."
            )
        review = _accepted_review_for_promotion_audit(
            self.list_review_decisions(),
            run_id=run_id,
            run_ref=run_ref,
            markup_candidate_id=audit.candidate_id,
            decision_id=audit.decision_id,
        )
        if review is None:
            raise ValueError(
                "Industrial promotion apply audit requires an accepted review "
                "decision for the same candidate and decision_id."
            )
        if any(
            row.audit_id == audit.audit_id for row in self.list_promotion_apply_audits()
        ):
            raise FileExistsError(
                f"Industrial promotion apply audit {audit.audit_id!r} "
                "already exists."
            )
        return audit

    def list_promotion_apply_audits(self) -> tuple[IndustrialPromotionApplyAudit, ...]:
        return tuple(
            IndustrialPromotionApplyAudit.from_dict(payload)
            for payload in _read_jsonl(
                self._promotion_apply_audits_path(),
                row_description="Industrial canonical markup apply audit row",
            )
        )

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
        run_ref, run_payload = self._find_run_payload(run_id)
        candidate_id = str(markup_candidate_id or "").strip()
        if not candidate_id:
            raise ValueError(
                "Industrial canonical markup apply requires markup_candidate_id."
            )
        package = _markup_ref_package_for_run(
            run_payload,
            run_ref=run_ref,
            root=self.layout.root,
        )
        ref = next(
            (item for item in package.refs if item.markup_candidate_id == candidate_id),
            None,
        )
        if ref is None:
            raise ValueError(
                "Industrial canonical markup apply references unknown markup_candidate_id."
            )
        decision = _latest_accepted_review_for_candidate(
            self.list_review_decisions(),
            run_id=str(run_payload.get("run_id") or ""),
            run_ref=run_ref,
            markup_candidate_id=candidate_id,
        )
        if decision is None:
            raise ValueError(
                "Industrial canonical markup apply requires an accepted review decision "
                "for markup_candidate_id."
            )
        patch = promote_industrial_markup_ref_to_canonical_markup(
            ref,
            decision,
            target_ref=target_ref,
            name=name,
            operation=operation,
            expected_target_revision=expected_target_revision,
        ).to_project_patch()
        markup_refs_ref = _run_artifact_root_ref(
            run_payload,
            run_ref,
            "markup_refs",
            self.layout.root,
        )
        patch["markup_refs_ref"] = markup_refs_ref
        for operation in patch.get("operations", []):
            if not isinstance(operation, dict):
                raise ValueError(
                    "Industrial canonical markup apply draft contains invalid operation."
                )
            target = operation.get("payload")
            if not isinstance(target, dict):
                raise ValueError(
                    "Industrial canonical markup apply operation payload must be an object."
                )
            properties = target.setdefault("properties", {})
            if not isinstance(properties, dict):
                raise ValueError(
                    "Industrial canonical markup apply target properties must be an object."
                )
            properties["markup_refs_ref"] = markup_refs_ref
            properties["mode_package_ref"] = markup_refs_ref
        return patch
