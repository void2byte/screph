"""Serializable, Qt-free execution context and scheduler request contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from screen_selector.cv.app_mode import AppMode

from .roles import (
    CVExecutionResourceClass, CVHistoryPolicy, CVInputPolicy, CVJobPolicy,
    CVMethodCatalogPolicy, CVOverlayPolicy, CVPanelRole, CVResultPolicy,
    CVSettingsPolicy, CVStatePolicy,
)


def _json_copy(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [_json_copy(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_copy(item) for key, item in value.items()}
    raise TypeError(f"Execution context values must be JSON-safe, got {type(value).__name__}")


def _freeze(value: Any) -> Any:
    copied = _json_copy(value)
    if isinstance(copied, dict):
        return MappingProxyType({key: _freeze(item) for key, item in copied.items()})
    if isinstance(copied, list):
        return tuple(_freeze(item) for item in copied)
    return copied


@dataclass(frozen=True, slots=True)
class CVExecutionContextToken:
    owner_id: str
    source_revision: int
    context_revision: int
    request_revision: int
    presentation_id: str = ""
    material_revision: int = 0

    def __post_init__(self) -> None:
        if not str(self.owner_id or "").strip():
            raise ValueError("context token owner_id must be non-empty")
        for name in ("source_revision", "context_revision", "request_revision", "material_revision"):
            if int(getattr(self, name)) < 0:
                raise ValueError(f"{name} must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "source_revision": self.source_revision,
            "context_revision": self.context_revision,
            "request_revision": self.request_revision,
            "presentation_id": self.presentation_id,
            "material_revision": self.material_revision,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVExecutionContextToken":
        return cls(**dict(payload))


@dataclass(frozen=True, slots=True)
class CVPanelExecutionContext:
    role: CVPanelRole
    owner_id: str
    context_token: CVExecutionContextToken
    input_policy: CVInputPolicy
    result_policy: CVResultPolicy
    state_policy: CVStatePolicy
    settings_policy: CVSettingsPolicy
    method_catalog_policy: CVMethodCatalogPolicy
    history_policy: CVHistoryPolicy
    overlay_policy: CVOverlayPolicy
    job_policy: CVJobPolicy
    settings_snapshot: Mapping[str, Any] = field(default_factory=dict)
    method_catalog_mode: str = ""
    method_catalog_submode: str = "default"
    schema_version: int = 2

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", CVPanelRole(self.role))
        for name, enum_type in (
            ("input_policy", CVInputPolicy), ("result_policy", CVResultPolicy),
            ("state_policy", CVStatePolicy), ("settings_policy", CVSettingsPolicy),
            ("method_catalog_policy", CVMethodCatalogPolicy),
            ("history_policy", CVHistoryPolicy), ("overlay_policy", CVOverlayPolicy),
            ("job_policy", CVJobPolicy),
        ):
            object.__setattr__(self, name, enum_type(getattr(self, name)))
        if not str(self.owner_id or "").strip() or self.owner_id != self.context_token.owner_id:
            raise ValueError("execution context owner must match context token owner")
        snapshot = _freeze(self.settings_snapshot)
        if not isinstance(snapshot, Mapping):
            raise TypeError("settings_snapshot must be an object")
        object.__setattr__(self, "settings_snapshot", snapshot)
        catalog_mode = str(self.method_catalog_mode or "").strip()
        if catalog_mode:
            catalog_mode = AppMode(catalog_mode).value
        object.__setattr__(self, "method_catalog_mode", catalog_mode)
        from screen_selector.program_submode import parse_program_submode
        parse_program_submode(catalog_mode or "general", self.method_catalog_submode)

    @classmethod
    def main_roi(cls, *, owner_id: str, context_token: CVExecutionContextToken, settings_snapshot=None):
        return cls(
            role=CVPanelRole.MAIN_ROI, owner_id=owner_id, context_token=context_token,
            input_policy=CVInputPolicy.SELECTED_ROI,
            result_policy=CVResultPolicy.MAIN_RESULT_HISTORY,
            state_policy=CVStatePolicy.MAIN_SHARED,
            settings_policy=CVSettingsPolicy.LIVE_MAIN,
            method_catalog_policy=CVMethodCatalogPolicy.MAIN_CATALOG,
            history_policy=CVHistoryPolicy.MAIN_UNDO_HISTORY,
            overlay_policy=CVOverlayPolicy.CANONICAL,
            job_policy=CVJobPolicy.MAIN_MANUAL,
            settings_snapshot=settings_snapshot or {},
        )

    @classmethod
    def presentation_full_image(cls, *, owner_id: str, context_token: CVExecutionContextToken, settings_snapshot=None):
        if not context_token.presentation_id:
            raise ValueError("presentation context token requires presentation_id")
        return cls(
            role=CVPanelRole.PRESENTATION_FULL_IMAGE, owner_id=owner_id,
            context_token=context_token,
            input_policy=CVInputPolicy.PRESENTATION_MATERIAL,
            result_policy=CVResultPolicy.PRESENTATION_MATERIAL,
            state_policy=CVStatePolicy.PRESENTATION_LOCAL,
            settings_policy=CVSettingsPolicy.IMMUTABLE_SNAPSHOT,
            method_catalog_policy=CVMethodCatalogPolicy.PRESENTATION_ELIGIBLE_ONLY,
            history_policy=CVHistoryPolicy.PRESENTATION_LOCAL,
            overlay_policy=CVOverlayPolicy.PRESENTATION,
            job_policy=CVJobPolicy.PRESENTATION_MANUAL,
            settings_snapshot=settings_snapshot or {},
            method_catalog_mode=AppMode.GENERAL.value,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version, "role": self.role.value,
            "owner_id": self.owner_id, "context_token": self.context_token.to_dict(),
            "input_policy": self.input_policy.value, "result_policy": self.result_policy.value,
            "state_policy": self.state_policy.value, "settings_policy": self.settings_policy.value,
            "method_catalog_policy": self.method_catalog_policy.value,
            "history_policy": self.history_policy.value, "overlay_policy": self.overlay_policy.value,
            "job_policy": self.job_policy.value, "settings_snapshot": _json_copy(self.settings_snapshot),
            "method_catalog_mode": self.method_catalog_mode,
            "method_catalog_submode": self.method_catalog_submode,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVPanelExecutionContext":
        data = dict(payload)
        data["context_token"] = CVExecutionContextToken.from_dict(data["context_token"])
        return cls(**data)


@dataclass(frozen=True, slots=True)
class CVExecutionOwnerRequest:
    job_id: str
    owner_id: str
    resource_class: CVExecutionResourceClass
    context_token: CVExecutionContextToken
    priority: int = 0
    cancellation_group: str = ""

    def __post_init__(self) -> None:
        if not self.job_id or not self.owner_id or self.owner_id != self.context_token.owner_id:
            raise ValueError("scheduler request requires matching non-empty job/owner identity")
        object.__setattr__(self, "resource_class", CVExecutionResourceClass(self.resource_class))

    def supersedes(self, other: "CVExecutionOwnerRequest") -> bool:
        return bool(
            self.owner_id == other.owner_id
            and self.context_token.presentation_id == other.context_token.presentation_id
            and self.context_token.request_revision > other.context_token.request_revision
        )
