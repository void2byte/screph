"""Qt-free subordinate processing state for working canvas presentations."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
from types import MappingProxyType
from typing import Any, Mapping


class PresentationProcessingStatus(StrEnum):
    IDLE = "idle"
    DIRTY = "dirty"
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    STALE = "stale"
    ERROR = "error"
    UNAVAILABLE = "unavailable"


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _safe(item) for key, item in value.items()}
    raise TypeError(f"Processing state must not contain runtime payload {type(value).__name__}")


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class PresentationProcessingIssue:
    code: str
    message: str
    severity: str = "error"

    def to_dict(self):
        return {"code": self.code, "message": self.message, "severity": self.severity}


@dataclass(frozen=True, slots=True)
class PresentationProcessingState:
    """State owned by a presentation spec, never a second presentation registry."""

    status: PresentationProcessingStatus = PresentationProcessingStatus.IDLE
    state_revision: int = 0
    input_presentation_id: str = "source"
    input_source_revision: int = 0
    input_context_revision: int = 0
    input_material_revision: int = 0
    draft_recipe: Mapping[str, Any] = field(default_factory=dict)
    last_applied_recipe: Mapping[str, Any] = field(default_factory=dict)
    applied_recipe_hash: str = ""
    applied_pipeline_revision: int = 0
    result_material_kind: str = ""
    result_material_revision: int = 0
    result_artifact_ref: str = ""
    active_job_id: str = ""
    issues: tuple[PresentationProcessingIssue, ...] = ()
    schema_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", PresentationProcessingStatus(self.status))
        for name in (
            "state_revision", "input_source_revision", "input_context_revision",
            "input_material_revision", "applied_pipeline_revision", "result_material_revision",
            "schema_version",
        ):
            if int(getattr(self, name)) < 0:
                raise ValueError(f"{name} must be non-negative")
        kind = str(self.result_material_kind or "").lower()
        if kind not in {"", "image", "mask"}:
            raise ValueError("result material kind must be IMAGE or MASK")
        object.__setattr__(self, "result_material_kind", kind)
        draft = _safe(self.draft_recipe)
        if not isinstance(draft, dict):
            raise TypeError("draft_recipe must be an object")
        object.__setattr__(self, "draft_recipe", draft)
        applied = _safe(self.last_applied_recipe)
        if not isinstance(applied, dict):
            raise TypeError("last_applied_recipe must be an object")
        supplied_hash = str(applied.get("recipe_hash", "") or "")
        if applied and (not self.applied_recipe_hash or supplied_hash != self.applied_recipe_hash):
            raise ValueError(
                "last_applied_recipe.recipe_hash must match applied_recipe_hash"
            )
        if applied:
            canonical = dict(applied)
            canonical.pop("recipe_hash", None)
            computed = hashlib.sha256(
                json.dumps(
                    canonical,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if computed != supplied_hash:
                raise ValueError("last_applied_recipe content does not match recipe_hash")
        object.__setattr__(self, "last_applied_recipe", _freeze(applied))
        object.__setattr__(self, "issues", tuple(self.issues))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version, "status": self.status.value,
            "state_revision": self.state_revision,
            "input_presentation_id": self.input_presentation_id,
            "input_source_revision": self.input_source_revision,
            "input_context_revision": self.input_context_revision,
            "input_material_revision": self.input_material_revision,
            "draft_recipe": _safe(self.draft_recipe),
            "last_applied_recipe": _safe(self.last_applied_recipe),
            "applied_recipe_hash": self.applied_recipe_hash,
            "applied_pipeline_revision": self.applied_pipeline_revision,
            "result_material_kind": self.result_material_kind,
            "result_material_revision": self.result_material_revision,
            "result_artifact_ref": self.result_artifact_ref,
            "active_job_id": self.active_job_id,
            "issues": [item.to_dict() for item in self.issues],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PresentationProcessingState":
        data = dict(payload)
        data["issues"] = tuple(PresentationProcessingIssue(**item) for item in data.get("issues", ()))
        return cls(**data)
