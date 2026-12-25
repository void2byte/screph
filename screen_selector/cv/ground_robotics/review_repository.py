from __future__ import annotations

import json
from typing import Any

from ..candidate_to_markup import require_single_canonical_markup_operation
from .domain.promotion import promote_ground_robotics_markup_ref_to_screen_element
from .domain.review import GroundRoboticsReviewDecision
from .store_helpers import (
    _append_jsonl,
    _latest_accepted_review_for_candidate,
)
from ..review_targets import enrich_metadata_with_review_target


class GroundRoboticsReviewMixin:
    def append_review_decision(
        self,
        decision: GroundRoboticsReviewDecision,
    ) -> GroundRoboticsReviewDecision:
        if not isinstance(decision, GroundRoboticsReviewDecision):
            raise TypeError(
                "append_review_decision requires a GroundRoboticsReviewDecision."
            )
        self._ensure()
        package = self.read_markup_refs(source_id=decision.source_id)
        known_artifacts = {self._markup_refs_ref_for_source(decision.source_id)}
        known_artifacts.update(
            ref.source_artifact_ref
            for ref in package.refs
            if str(ref.source_artifact_ref or "").strip()
        )
        if decision.artifact_ref not in known_artifacts:
            raise ValueError(
                "Ground robotics review artifact_ref does not belong to the "
                "referenced source_id."
            )
        rows = self.list_review_decisions()
        if any(row.decision_id == decision.decision_id for row in rows):
            raise FileExistsError(
                f"Ground robotics review decision {decision.decision_id!r} already exists."
            )
        resolved = GroundRoboticsReviewDecision(
            decision_id=decision.decision_id,
            source_id=decision.source_id,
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
            metadata=enrich_metadata_with_review_target(
                decision.metadata,
                element_id=decision.element_id,
                region_id=decision.region_id,
                feature_id=decision.feature_id,
                markup_candidate_id=decision.markup_candidate_id,
                artifact_ref=decision.artifact_ref,
                source_ref=decision.source_id,
            ),
        )
        _append_jsonl(
            self._review_decisions_path(),
            resolved.to_dict(),
        )
        return resolved

    def list_review_decisions(self) -> tuple[GroundRoboticsReviewDecision, ...]:
        path = self._review_decisions_path()
        if not path.exists():
            return ()
        rows: list[GroundRoboticsReviewDecision] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError(
                    "Ground robotics review decision row must be an object."
                )
            rows.append(GroundRoboticsReviewDecision.from_dict(payload))
        return tuple(rows)

    def build_markup_promotion_patch(
        self,
        *,
        source_id: str,
        markup_candidate_id: str,
        element_id: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        package = self.read_markup_refs(source_id=source_id)
        candidate_id = str(markup_candidate_id or "").strip()
        if not candidate_id:
            raise ValueError(
                "Ground robotics markup promotion requires markup_candidate_id."
            )
        ref = next(
            (item for item in package.refs if item.markup_candidate_id == candidate_id),
            None,
        )
        if ref is None:
            raise ValueError(
                "Ground robotics markup promotion references unknown markup_candidate_id."
            )
        decision = _latest_accepted_review_for_candidate(
            self.list_review_decisions(),
            source_id=package.source_id,
            markup_candidate_id=candidate_id,
        )
        if decision is None:
            raise ValueError(
                "Ground robotics markup promotion requires an accepted review "
                "decision for markup_candidate_id."
            )
        patch = promote_ground_robotics_markup_ref_to_screen_element(
            ref,
            decision,
            element_id=element_id,
            name=name,
        ).to_project_patch()
        markup_refs_ref = self._markup_refs_ref_for_source(source_id)
        patch["markup_refs_ref"] = markup_refs_ref
        operation = require_single_canonical_markup_operation(
            patch,
            operation_label="Ground robotics promotion",
            expected_target_kind="element",
        )
        element = operation["payload"]
        properties = element.setdefault("properties", {})
        if not isinstance(properties, dict):
            raise ValueError(
                "Ground robotics promotion patch element properties must be an object."
            )
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = markup_refs_ref
        return patch
