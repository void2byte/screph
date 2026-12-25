from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...app_mode import AppMode, parse_app_mode
from ...pipeline.models import PipelineSpec, StepSpec, canonicalize_pipeline_spec
from .actions import GroundRobotAction


GROUND_ROBOT_CV_PLAN_SCHEMA = "ground-robot-cv-plan.v1"


@dataclass(frozen=True)
class GroundRobotCvPlan:
    plan_id: str
    actions: tuple[GroundRobotAction, ...]
    cv_mode: AppMode = AppMode.GROUND_ROBOTICS
    schema_version: str = GROUND_ROBOT_CV_PLAN_SCHEMA
    mission_id: str = ""
    sensor_bundle_ref: str = ""
    review_policy: str = "required_before_external_export"
    control_policy: str = "no_direct_control"
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRobotCvPlan":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics CV plan payload must be an object.")
        raw_mode = payload.get("cv_mode")
        if raw_mode in (None, ""):
            raise ValueError("Ground robotics CV plan cv_mode is required.")
        return cls(
            plan_id=str(payload.get("plan_id", "")).strip(),
            cv_mode=parse_app_mode(raw_mode),
            schema_version=str(
                payload.get("schema_version") or GROUND_ROBOT_CV_PLAN_SCHEMA
            ),
            mission_id=str(payload.get("mission_id") or "").strip(),
            sensor_bundle_ref=str(payload.get("sensor_bundle_ref") or "").strip(),
            review_policy=str(
                payload.get("review_policy") or "required_before_external_export"
            ).strip(),
            control_policy=str(
                payload.get("control_policy") or "no_direct_control"
            ).strip(),
            metadata=dict(payload.get("metadata", {}) or {}),
            actions=tuple(
                GroundRobotAction.from_dict(dict(item))
                for item in payload.get("actions", []) or []
                if isinstance(item, dict)
            ),
        )

    def to_pipeline_spec(self, action: GroundRobotAction) -> PipelineSpec:
        return canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.GROUND_ROBOTICS,
                metadata={
                    **dict(self.metadata or {}),
                    "ground_robotics": {
                        "mission_id": self.mission_id,
                        "plan_id": self.plan_id,
                        "action_id": action.action_id,
                        "action_type": action.action_type,
                        "sensor_bundle_ref": (
                            action.source_bundle_ref or self.sensor_bundle_ref
                        ),
                        "review_policy": self.review_policy,
                        "control_policy": self.control_policy,
                    },
                    "sensor_bundle_ref": action.source_bundle_ref
                    or self.sensor_bundle_ref,
                },
                steps=[
                    StepSpec(
                        id=step.id,
                        type=step.step_type,
                        enabled=step.enabled,
                        params=dict(step.params or {}),
                    )
                    for step in action.steps
                ],
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cv_mode": self.cv_mode.value,
            "plan_id": self.plan_id,
            "mission_id": self.mission_id,
            "sensor_bundle_ref": self.sensor_bundle_ref,
            "review_policy": self.review_policy,
            "control_policy": self.control_policy,
            "actions": [action.to_dict() for action in self.actions],
            "metadata": dict(self.metadata or {}),
        }
