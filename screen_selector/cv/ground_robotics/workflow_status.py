from __future__ import annotations

import os
from typing import Any

from ..app_mode import AppMode


GROUND_ROBOTICS_WORKFLOW_SURFACE = "ground_robotics_cv_workspace"
GROUND_ROBOTICS_WORKFLOW_MATURITY = "deferred"
GROUND_ROBOTICS_WORKFLOW_READY = False
GROUND_ROBOTICS_WORKFLOW_BLOCKED_REASON = "ground_robotics_mode_deferred"
GROUND_ROBOTICS_DEV_WORKSPACE_ENV = "SCREPH_GROUND_ROBOTICS_ENABLE_DEV_WORKSPACE"
GROUND_ROBOTICS_WORKFLOW_SAFETY_NOTE = (
    "Ground Robotics CV is an internal scaffold only; do not expose it as a "
    "robotics workflow, ROS/Nav2 surface, or control runtime."
)
_TRUE_ENV_VALUES = {"1", "true", "yes", "on"}


def ground_robotics_workflow_status() -> dict[str, Any]:
    return {
        "cv_mode": AppMode.GROUND_ROBOTICS.value,
        "surface": GROUND_ROBOTICS_WORKFLOW_SURFACE,
        "maturity": GROUND_ROBOTICS_WORKFLOW_MATURITY,
        "workflow_ready": GROUND_ROBOTICS_WORKFLOW_READY,
        "blocked_reason": GROUND_ROBOTICS_WORKFLOW_BLOCKED_REASON,
        "safety_note": GROUND_ROBOTICS_WORKFLOW_SAFETY_NOTE,
    }


def ground_robotics_dev_workspace_enabled() -> bool:
    return (
        str(os.environ.get(GROUND_ROBOTICS_DEV_WORKSPACE_ENV, "") or "")
        .strip()
        .lower()
        in _TRUE_ENV_VALUES
    )
