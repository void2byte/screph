from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...app_mode import AppMode, parse_app_mode
from ...pipeline.models import PipelineSpec, StepSpec, canonicalize_pipeline_spec
from .actions import UavMissionAction
from .sources import UavSourceBundle


UAV_CV_PLAN_SCHEMA = "uav-cv-plan.v1"


@dataclass(frozen=True)
class UavCvPlan:
    plan_id: str
    actions: tuple[UavMissionAction, ...]
    cv_mode: AppMode = AppMode.UAV
    schema_version: str = UAV_CV_PLAN_SCHEMA
    mission_id: str = ""
    source_bundle: UavSourceBundle = field(
        default_factory=lambda: UavSourceBundle(source_id="")
    )
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavCvPlan":
        if not isinstance(payload, dict):
            raise ValueError("UAV CV plan payload must be an object.")
        raw_mode = payload.get("cv_mode")
        if raw_mode in (None, ""):
            raise ValueError("UAV CV plan cv_mode is required.")
        return cls(
            plan_id=str(payload.get("plan_id", "")),
            cv_mode=parse_app_mode(raw_mode),
            schema_version=str(payload.get("schema_version") or UAV_CV_PLAN_SCHEMA),
            mission_id=str(payload.get("mission_id") or ""),
            source_bundle=UavSourceBundle.from_dict(payload.get("source_bundle")),
            metadata=dict(payload.get("metadata", {}) or {}),
            actions=tuple(
                UavMissionAction.from_dict(dict(item))
                for item in payload.get("actions", []) or []
                if isinstance(item, dict)
            ),
        )

    def to_pipeline_spec(self, action: UavMissionAction) -> PipelineSpec:
        source_bundle_payload = self.source_bundle.to_dict()
        return canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.UAV,
                metadata={
                    **dict(self.metadata or {}),
                    "uav": {
                        "mission_id": self.mission_id,
                        "plan_id": self.plan_id,
                        "action_id": action.action_id,
                        "action_type": action.action_type,
                        "source_bundle": source_bundle_payload,
                    },
                    "source_bundle": source_bundle_payload,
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
            "source_bundle": self.source_bundle.to_dict(),
            "actions": [action.to_dict() for action in self.actions],
            "metadata": dict(self.metadata or {}),
        }

