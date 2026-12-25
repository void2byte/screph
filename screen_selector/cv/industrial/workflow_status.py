from __future__ import annotations

from typing import Any

from ..app_mode import AppMode


INDUSTRIAL_WORKFLOW_SURFACE = "industrial_cv_workspace"
INDUSTRIAL_WORKFLOW_MATURITY = "foundation"
INDUSTRIAL_WORKFLOW_READY = False
INDUSTRIAL_WORKFLOW_BLOCKED_REASON = "industrial_core_workflow_not_ready"
INDUSTRIAL_CANDIDATE_DECISION_READY = True
INDUSTRIAL_CANONICAL_MARKUP_APPLY_READY = True
INDUSTRIAL_LEGACY_PRODUCTION_WORKFLOW_READY = False
INDUSTRIAL_WORKFLOW_SAFETY_NOTE = (
    "Industrial CV core task/preview/candidate workflow is incomplete. "
    "Candidate decisions and confirmed canonical markup apply are available; "
    "production review/export/control authority is not."
)


def industrial_workflow_status() -> dict[str, Any]:
    return {
        "cv_mode": AppMode.INDUSTRIAL.value,
        "surface": INDUSTRIAL_WORKFLOW_SURFACE,
        "maturity": INDUSTRIAL_WORKFLOW_MATURITY,
        "workflow_ready": INDUSTRIAL_WORKFLOW_READY,
        "blocked_reason": INDUSTRIAL_WORKFLOW_BLOCKED_REASON,
        "safety_note": INDUSTRIAL_WORKFLOW_SAFETY_NOTE,
        "candidate_decision_ready": INDUSTRIAL_CANDIDATE_DECISION_READY,
        "canonical_markup_apply_ready": (
            INDUSTRIAL_CANONICAL_MARKUP_APPLY_READY
        ),
        "legacy_production_workflow_ready": (
            INDUSTRIAL_LEGACY_PRODUCTION_WORKFLOW_READY
        ),
    }
