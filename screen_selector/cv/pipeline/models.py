from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import uuid


@dataclass
class StepSpec:
    id: str
    type: str
    enabled: bool = True
    params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PipelineSpec:
    version: int = 2
    steps: List[StepSpec] = field(default_factory=list)
    auto_apply_auto_tune: bool = False


def _normalize_step_params_for_storage(step_type: str, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    raw = dict(params or {})
    if not step_type:
        return raw
    from .registry import normalize_step_params

    return normalize_step_params(step_type, raw)


def canonicalize_pipeline_spec(spec: PipelineSpec) -> PipelineSpec:
    steps: List[StepSpec] = []
    for item in (getattr(spec, "steps", None) or []):
        step_type = str(getattr(item, "type", "") or "")
        if not step_type:
            continue
        steps.append(
            StepSpec(
                id=str(getattr(item, "id", "") or uuid.uuid4()),
                type=step_type,
                enabled=bool(getattr(item, "enabled", True)),
                params=_normalize_step_params_for_storage(
                    step_type,
                    getattr(item, "params", {}) or {},
                ),
            )
        )

    version = getattr(spec, "version", 2)
    try:
        version_int = int(version)
    except Exception:
        version_int = 2

    return PipelineSpec(
        version=version_int or 2,
        steps=steps,
        auto_apply_auto_tune=bool(getattr(spec, "auto_apply_auto_tune", False)),
    )


def new_step(step_type: str, params: Optional[Dict[str, Any]] = None) -> StepSpec:
    return StepSpec(
        id=str(uuid.uuid4()),
        type=str(step_type),
        enabled=True,
        params=dict(params or {}),
    )


def serialize_pipeline_spec(spec: PipelineSpec) -> Dict[str, Any]:
    canonical = canonicalize_pipeline_spec(spec)
    return {
        "version": int(getattr(canonical, "version", 2) or 2),
        "auto_apply_auto_tune": bool(getattr(canonical, "auto_apply_auto_tune", False)),
        "steps": [
            {
                "id": s.id,
                "type": s.type,
                "enabled": bool(getattr(s, "enabled", True)),
                "params": dict(getattr(s, "params", {}) or {}),
            }
            for s in (canonical.steps or [])
        ],
    }


def deserialize_pipeline_spec(data: Any) -> PipelineSpec:
    if not isinstance(data, dict):
        return PipelineSpec()
    raw_steps = data.get("steps", [])
    steps: List[StepSpec] = []
    if isinstance(raw_steps, list):
        for item in raw_steps:
            if not isinstance(item, dict):
                continue
            step_id = str(item.get("id") or uuid.uuid4())
            step_type = str(item.get("type") or "")
            if not step_type:
                continue
            steps.append(
                StepSpec(
                    id=step_id,
                    type=step_type,
                    enabled=bool(item.get("enabled", True)),
                    params=dict(item.get("params", {}) or {}),
                )
            )
    version = data.get("version", 2)
    try:
        version_int = int(version)
    except Exception:
        version_int = 2
    return canonicalize_pipeline_spec(
        PipelineSpec(
            version=version_int or 2,
            steps=steps,
            auto_apply_auto_tune=bool(data.get("auto_apply_auto_tune", False)),
        )
    )
