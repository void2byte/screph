from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class GroundRobotActionStep:
    id: str
    step_type: str
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    @classmethod
    def from_dict(
        cls,
        payload: dict[str, Any],
        *,
        index: int = 0,
    ) -> "GroundRobotActionStep":
        del index
        step_id = str(payload.get("step_id") or payload.get("id") or "").strip()
        return cls(
            id=step_id,
            step_type=str(payload.get("step_type") or payload.get("type") or "").strip(),
            params=dict(payload.get("params", {}) or {}),
            enabled=bool(payload.get("enabled", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.id,
            "step_type": self.step_type,
            "enabled": bool(self.enabled),
            "params": dict(self.params or {}),
        }


@dataclass(frozen=True)
class GroundRobotAction:
    action_id: str
    action_type: str
    source_bundle_ref: str = ""
    source_ref: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    preconditions: tuple[str, ...] = ()
    side_effects: tuple[str, ...] = ()
    steps: tuple[GroundRobotActionStep, ...] = ()

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRobotAction":
        return cls(
            action_id=str(payload.get("action_id", "")).strip(),
            action_type=str(payload.get("action_type", "")).strip(),
            source_bundle_ref=str(
                payload.get("source_bundle_ref") or payload.get("source_ref") or ""
            ).strip(),
            source_ref=str(payload.get("source_ref") or "").strip(),
            params=dict(payload.get("params", {}) or {}),
            preconditions=tuple(
                str(item).strip()
                for item in payload.get("preconditions", []) or []
                if str(item).strip()
            ),
            side_effects=tuple(
                str(item).strip()
                for item in payload.get("side_effects", []) or []
                if str(item).strip()
            ),
            steps=tuple(
                GroundRobotActionStep.from_dict(dict(item), index=index)
                for index, item in enumerate(payload.get("steps", []) or [], start=1)
                if isinstance(item, dict)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "source_bundle_ref": self.source_bundle_ref,
            "source_ref": self.source_ref,
            "steps": [step.to_dict() for step in self.steps],
            "params": dict(self.params or {}),
            "preconditions": list(self.preconditions),
            "side_effects": list(self.side_effects),
        }
