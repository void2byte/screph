from __future__ import annotations

from typing import Any

from ..app_mode import AppMode


UAV_WORKFLOW_SURFACE = "uav_cv_workspace"
UAV_WORKFLOW_MATURITY = "domain_workspace"
UAV_WORKFLOW_READY = False
UAV_CANDIDATE_DECISION_READY = True
UAV_CANONICAL_MARKUP_APPLY_READY = True
UAV_LEGACY_PRODUCTION_WORKFLOW_READY = False
UAV_WORKFLOW_BLOCKED_REASON = "uav_core_workflow_not_ready"
UAV_WORKFLOW_SAFETY_NOTE = (
    "UAV CV exposes source/preflight/run, focused candidate decision, and "
    "transactional canonical markup apply; do not treat it as mission control, "
    "GIS, dataset production, or an export workflow."
)


def uav_workflow_status() -> dict[str, Any]:
    return {
        "cv_mode": AppMode.UAV.value,
        "surface": UAV_WORKFLOW_SURFACE,
        "maturity": UAV_WORKFLOW_MATURITY,
        "workflow_ready": UAV_WORKFLOW_READY,
        "candidate_decision_ready": UAV_CANDIDATE_DECISION_READY,
        "canonical_markup_apply_ready": UAV_CANONICAL_MARKUP_APPLY_READY,
        "legacy_production_workflow_ready": UAV_LEGACY_PRODUCTION_WORKFLOW_READY,
        "blocked_reason": UAV_WORKFLOW_BLOCKED_REASON,
        "safety_note": UAV_WORKFLOW_SAFETY_NOTE,
    }
