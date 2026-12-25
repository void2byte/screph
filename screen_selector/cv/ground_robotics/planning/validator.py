from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.plans import GroundRobotCvPlan
from ...app_mode import AppMode
from ...methods.core.registry import get_method_descriptor_by_step_type


_PROHIBITED_SIDE_EFFECT_TOKENS = (
    "cmd_vel",
    "motor",
    "actuator",
    "nav_goal",
    "navigation",
    "path_execution",
    "execute_path",
    "clear_costmap",
    "change_costmap",
    "active_map",
    "emergency_stop",
    "safety_reset",
    "ros_publish",
    "publish",
)


@dataclass(frozen=True)
class GroundRobotPlanDiagnostic:
    code: str
    message: str
    severity: str = "error"
    details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
        }
        if self.details:
            payload["details"] = dict(self.details)
        return payload


def validate_ground_robot_plan(
    plan: GroundRobotCvPlan,
) -> list[GroundRobotPlanDiagnostic]:
    diagnostics: list[GroundRobotPlanDiagnostic] = []
    if plan.cv_mode is not AppMode.GROUND_ROBOTICS:
        diagnostics.append(
            GroundRobotPlanDiagnostic(
                code="agent.cv.ground_robotics.plan_invalid",
                message="Ground robotics plan cv_mode must be ground_robotics.",
                details={"cv_mode": plan.cv_mode.value},
            )
        )
    if not plan.plan_id:
        diagnostics.append(
            GroundRobotPlanDiagnostic(
                code="agent.cv.ground_robotics.plan_invalid",
                message="Ground robotics plan_id is required.",
                details={"missing_field": "plan_id"},
            )
        )
    if str(plan.control_policy or "").strip() != "no_direct_control":
        diagnostics.append(
            GroundRobotPlanDiagnostic(
                code="agent.cv.ground_robotics.control_action_prohibited",
                message="Ground robotics plan control_policy must be no_direct_control.",
                details={"control_policy": plan.control_policy},
            )
        )
    if not plan.actions:
        diagnostics.append(
            GroundRobotPlanDiagnostic(
                code="agent.cv.ground_robotics.plan_invalid",
                message="Ground robotics plan must contain at least one action.",
                details={"missing_field": "actions"},
            )
        )
        return diagnostics
    seen_action_ids: set[str] = set()
    for action_index, action in enumerate(plan.actions, start=1):
        action_id = action.action_id or f"action_{action_index:03d}"
        if not action.action_id:
            diagnostics.append(
                GroundRobotPlanDiagnostic(
                    code="agent.cv.ground_robotics.plan_invalid",
                    message="Ground robotics action_id is required.",
                    details={"action_index": action_index},
                )
            )
        elif action.action_id in seen_action_ids:
            diagnostics.append(
                GroundRobotPlanDiagnostic(
                    code="agent.cv.ground_robotics.plan_invalid",
                    message="Ground robotics action_id must be unique.",
                    details={"action_id": action.action_id},
                )
            )
        seen_action_ids.add(action.action_id)
        if not action.action_type:
            diagnostics.append(
                GroundRobotPlanDiagnostic(
                    code="agent.cv.ground_robotics.plan_invalid",
                    message="Ground robotics action_type is required.",
                    details={"action_id": action_id},
                )
            )
        diagnostics.extend(_side_effect_diagnostics(action.side_effects, action_id))
        if not action.steps:
            diagnostics.append(
                GroundRobotPlanDiagnostic(
                    code="agent.cv.ground_robotics.plan_invalid",
                    message="Ground robotics action must contain at least one step.",
                    details={"action_id": action_id, "missing_field": "steps"},
                )
            )
            continue
        seen_step_ids: set[str] = set()
        for step_index, step in enumerate(action.steps, start=1):
            step_id = step.id or f"step_{step_index:03d}"
            if not step.id:
                diagnostics.append(
                    GroundRobotPlanDiagnostic(
                        code="agent.cv.ground_robotics.plan_invalid",
                        message="Ground robotics step_id is required.",
                        details={"action_id": action_id, "step_index": step_index},
                    )
                )
            elif step.id in seen_step_ids:
                diagnostics.append(
                    GroundRobotPlanDiagnostic(
                        code="agent.cv.ground_robotics.plan_invalid",
                        message="Ground robotics step_id must be unique per action.",
                        details={"action_id": action_id, "step_id": step.id},
                    )
                )
            seen_step_ids.add(step.id)
            if not step.step_type:
                diagnostics.append(
                    GroundRobotPlanDiagnostic(
                        code="agent.cv.ground_robotics.plan_invalid",
                        message="Ground robotics step_type is required.",
                        details={"action_id": action_id, "step_id": step_id},
                    )
                )
                continue
            descriptor = get_method_descriptor_by_step_type(
                step.step_type,
                cv_mode=AppMode.GROUND_ROBOTICS,
            )
            if descriptor is None:
                diagnostics.append(
                    GroundRobotPlanDiagnostic(
                        code="agent.cv.ground_robotics.plan_invalid",
                        message=(
                            "Ground robotics step_type is not registered for "
                            "ground_robotics mode."
                        ),
                        details={
                            "action_id": action_id,
                            "step_id": step_id,
                            "step_type": step.step_type,
                        },
                    )
                )
    return diagnostics


def _side_effect_diagnostics(
    side_effects: tuple[str, ...],
    action_id: str,
) -> list[GroundRobotPlanDiagnostic]:
    diagnostics: list[GroundRobotPlanDiagnostic] = []
    for effect in side_effects:
        text = str(effect or "").strip().lower()
        if not text:
            continue
        if any(token in text for token in _PROHIBITED_SIDE_EFFECT_TOKENS):
            diagnostics.append(
                GroundRobotPlanDiagnostic(
                    code="agent.cv.ground_robotics.control_action_prohibited",
                    message=(
                        "Ground robotics plan contains a prohibited control "
                        "or publication side effect."
                    ),
                    details={"action_id": action_id, "side_effect": effect},
                )
            )
    return diagnostics
