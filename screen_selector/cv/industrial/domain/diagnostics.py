from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


IndustrialDiagnosticSeverity = Literal["info", "warning", "error"]


@dataclass(frozen=True)
class IndustrialDiagnostic:
    code: str
    message: str
    severity: IndustrialDiagnosticSeverity = "error"
    plan_id: str = ""
    run_id: str = ""
    action_id: str = ""
    step_id: str = ""
    step_type: str = ""
    required: dict[str, Any] = field(default_factory=dict)
    found: dict[str, Any] = field(default_factory=dict)
    safe_action: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialDiagnostic":
        return cls(
            code=str(payload.get("code", "")),
            message=str(payload.get("message", "")),
            severity=_severity(payload.get("severity", "error")),
            plan_id=str(payload.get("plan_id", "")),
            run_id=str(payload.get("run_id", "")),
            action_id=str(payload.get("action_id", "")),
            step_id=str(payload.get("step_id", "")),
            step_type=str(payload.get("step_type", "")),
            required=dict(payload.get("required", {}) or {}),
            found=dict(payload.get("found", {}) or {}),
            safe_action=str(payload.get("safe_action", "")),
            details=dict(payload.get("details", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": str(self.code or ""),
            "message": str(self.message or ""),
            "severity": _severity(self.severity),
        }
        _add_if(payload, "plan_id", self.plan_id)
        _add_if(payload, "run_id", self.run_id)
        _add_if(payload, "action_id", self.action_id)
        _add_if(payload, "step_id", self.step_id)
        _add_if(payload, "step_type", self.step_type)
        _add_if(payload, "required", self.required)
        _add_if(payload, "found", self.found)
        _add_if(payload, "safe_action", self.safe_action)
        _add_if(payload, "details", self.details)
        return payload


def _severity(value: Any) -> IndustrialDiagnosticSeverity:
    text = str(value or "error").strip().lower()
    if text not in {"info", "warning", "error"}:
        return "error"
    return text  # type: ignore[return-value]


def _add_if(payload: dict[str, Any], key: str, value: Any) -> None:
    if value in (None, "", {}, ()):
        return
    payload[key] = value
