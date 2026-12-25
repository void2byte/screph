"""Parse and validate action-labeling LLM responses into ActionCvPlan."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from ..domain.coordinates import CAPTURE_FRAME_PX, Rect
from ..domain.models import ActionCvDiagnostic, ActionCvPlan
from ...app_mode import AppMode, parse_app_mode
from ...pipeline.models import PipelineSpec, StepSpec, canonicalize_pipeline_spec
from ...pipeline.registry import get_step_definitions, remap_step_param_aliases
from .catalog import ActionCvMethodCatalog, build_action_cv_method_catalog

ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR = "object_descriptor"
ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN = "cv_plan"
ACTION_LLM_RESPONSE_CONTRACT_HYBRID = "hybrid_plan_and_descriptor"


@dataclass(frozen=True)
class ActionLlmPlanParseResult:
    plan: ActionCvPlan | None
    diagnostics: tuple[ActionCvDiagnostic, ...]
    raw_payload: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.plan is not None and not any(
            diagnostic.severity == "error" for diagnostic in self.diagnostics
        )


@dataclass(frozen=True)
class ActionLlmPlanResponseParser:
    catalog: ActionCvMethodCatalog | None = None
    response_contract: str = ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN
    cv_mode: AppMode | str = AppMode.GENERAL

    def parse(
        self,
        response: str | dict[str, Any],
        *,
        action_id: str,
    ) -> ActionLlmPlanParseResult:
        diagnostics: list[ActionCvDiagnostic] = []
        response_contract = _normalized_response_contract(self.response_contract)
        descriptor_mode = response_contract == ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR
        payload = _extract_payload(response)
        plan_payload = payload.get("plan") if isinstance(payload.get("plan"), dict) else payload
        if not isinstance(plan_payload, dict):
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_plan_missing",
                    message="LLM response does not contain a plan object.",
                    severity="error",
                    action_id=action_id,
                )
            )
            return ActionLlmPlanParseResult(None, tuple(diagnostics), payload)

        roi = self._roi(plan_payload.get("roi"), action_id, diagnostics)
        steps = self._steps(
            plan_payload.get("steps"),
            action_id,
            diagnostics,
            allow_missing=descriptor_mode,
        )
        if not steps and not descriptor_mode:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_no_executable_steps",
                    message="LLM response has no executable CV steps.",
                    severity="error",
                    action_id=action_id,
                )
            )

        plan_action_id = str(plan_payload.get("action_id") or action_id)
        if plan_action_id != action_id:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_action_id_mismatch",
                    message="LLM response action_id does not match the request action.",
                    severity="error",
                    action_id=action_id,
                    details={"response_action_id": plan_action_id},
                )
            )

        if any(diagnostic.severity == "error" for diagnostic in diagnostics):
            return ActionLlmPlanParseResult(None, tuple(diagnostics), payload)

        confidence = _clamp_float(plan_payload.get("confidence"), 0.0, 1.0, default=0.0)
        future_search = _future_search_payload(plan_payload)
        if descriptor_mode and confidence == 0.0:
            confidence = _clamp_float(
                future_search.get("confidence") if isinstance(future_search, dict) else None,
                0.0,
                1.0,
                default=0.0,
            )
        risk_flags = [
            str(item)
            for item in plan_payload.get("risk_flags", [])
            if str(item or "").strip()
        ]
        plan = ActionCvPlan(
            plan_id=str(plan_payload.get("plan_id") or f"llm_plan_{action_id}"),
            action_id=action_id,
            planner="llm",
            roi=roi,
            steps=tuple(steps),
            parameters={
                "confidence": confidence,
                "risk_flags": risk_flags,
                "raw_planner": plan_payload.get("planner", "llm"),
                "response_contract": response_contract,
                "object_descriptor": _object_descriptor_payload(plan_payload),
                "future_search": future_search,
            },
            rationale=str(plan_payload.get("rationale", "")),
            requires_review=bool(plan_payload.get("requires_review", True)),
        )
        return ActionLlmPlanParseResult(plan, tuple(diagnostics), payload)

    def _roi(
        self,
        raw_roi: Any,
        action_id: str,
        diagnostics: list[ActionCvDiagnostic],
    ) -> Rect | None:
        if raw_roi is None:
            return None
        if not isinstance(raw_roi, dict):
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_roi_invalid",
                    message="LLM response ROI must be an object.",
                    severity="error",
                    action_id=action_id,
                )
            )
            return None
        try:
            roi = Rect.from_dict(raw_roi)
        except Exception as exc:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_roi_invalid",
                    message=f"LLM response ROI could not be parsed: {exc}",
                    severity="error",
                    action_id=action_id,
                )
            )
            return None
        if roi.space != CAPTURE_FRAME_PX:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_roi_space_invalid",
                    message="LLM response ROI must use capture_frame_px.",
                    severity="error",
                    action_id=action_id,
                    details={"space": roi.space},
                )
            )
            return None
        if roi.width <= 0 or roi.height <= 0:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_roi_empty",
                    message="LLM response ROI must have positive width and height.",
                    severity="error",
                    action_id=action_id,
                )
            )
            return None
        return roi

    def _steps(
        self,
        raw_steps: Any,
        action_id: str,
        diagnostics: list[ActionCvDiagnostic],
        *,
        allow_missing: bool = False,
    ) -> list[dict[str, Any]]:
        if raw_steps is None and allow_missing:
            return []
        if not isinstance(raw_steps, list):
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_response_steps_invalid",
                    message="LLM response steps must be a list.",
                    severity="error",
                    action_id=action_id,
                )
            )
            return []
        cv_mode = parse_app_mode(self.cv_mode)
        catalog = self.catalog or build_action_cv_method_catalog(cv_mode=cv_mode)
        steps: list[StepSpec] = []
        for index, item in enumerate(raw_steps, start=1):
            if not isinstance(item, dict):
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_response_step_invalid",
                        message="LLM response step must be an object.",
                        severity="error",
                        action_id=action_id,
                        details={"step_index": index},
                    )
                )
                continue
            step_type = str(item.get("step_type") or item.get("type") or "").strip()
            if catalog.get(step_type) is None:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_response_step_type_unknown",
                        message=f"LLM response used unknown step_type: {step_type}",
                        severity="error",
                        action_id=action_id,
                        details={"step_index": index, "step_type": step_type},
                    )
                )
                continue
            params = dict(item.get("params", {}) or {})
            unknown_params = _unknown_params(step_type, params, cv_mode=cv_mode)
            if unknown_params:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_response_step_params_unknown",
                        message=(
                            "LLM response used params that are not in the "
                            f"catalog schema for step_type: {step_type}"
                        ),
                        severity="error",
                        action_id=action_id,
                        details={
                            "step_index": index,
                            "step_type": step_type,
                            "params": unknown_params,
                        },
                    )
                )
                continue
            steps.append(
                StepSpec(
                    id=str(item.get("step_id") or item.get("id") or f"step_{index:03d}"),
                    type=step_type,
                    enabled=bool(item.get("enabled", True)),
                    params=params,
                )
            )
        canonical = canonicalize_pipeline_spec(PipelineSpec(steps=steps, cv_mode=cv_mode))
        return [
            {
                "step_id": step.id,
                "step_type": step.type,
                "enabled": step.enabled,
                "params": dict(step.params or {}),
            }
            for step in canonical.steps
        ]


def _extract_payload(response: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(response, dict):
        return dict(response)
    text = str(response or "")
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return {}
    raw = match.group()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = json.loads(re.sub(r",(\s*[}\]])", r"\1", raw))
    return data if isinstance(data, dict) else {}


def _clamp_float(value: Any, min_value: float, max_value: float, *, default: float) -> float:
    try:
        number = float(value)
    except Exception:
        return default
    return max(min_value, min(max_value, number))


def _normalized_response_contract(value: object) -> str:
    contract = str(value or ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN).strip()
    if contract in {
        ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR,
        ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN,
        ACTION_LLM_RESPONSE_CONTRACT_HYBRID,
    }:
        return contract
    return ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN


def _object_descriptor_payload(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("object", "object_descriptor", "target_object"):
        value = payload.get(key)
        if isinstance(value, dict):
            return dict(value)
    return {}


def _future_search_payload(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("future_search", "search_recommendation", "recommended_search"):
        value = payload.get(key)
        if isinstance(value, dict):
            return dict(value)
    return {}


def _unknown_params(
    step_type: str,
    params: dict[str, Any],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> list[str]:
    if not params:
        return []
    definition = get_step_definitions(cv_mode=cv_mode).get(step_type)
    if definition is None:
        return []
    allowed = {
        str(getattr(param, "name", "") or "").strip()
        for param in tuple(getattr(definition, "params", ()) or ())
        if str(getattr(param, "name", "") or "").strip()
    }
    if not allowed:
        return []
    remapped = remap_step_param_aliases(step_type, params)
    return sorted(str(key) for key in remapped if key not in allowed)
