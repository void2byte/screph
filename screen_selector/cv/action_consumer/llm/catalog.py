"""Whitelisted method catalog exposed to action-labeling LLM requests."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from ...app_mode import AppMode, parse_app_mode
from ...methods.core.registry import get_method_descriptor_by_step_type
from ...pipeline.registry import get_step_definitions

ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL = "safe_local"
ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE = "all_pipeline"

DEFAULT_SAFE_LOCAL_STEP_TYPES = frozenset(
    {
        "adaptive_threshold",
        "canny",
        "connected_components",
        "contours_detect",
        "extract_contours",
        "hsv_mask",
        "invert_mask",
        "morph",
        "mser",
    }
)


@dataclass(frozen=True)
class ActionCvMethodCatalogEntry:
    step_type: str
    title: str
    family: str = ""
    supports_point_prompt: bool = False
    safety_tier: str = ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL
    capabilities: tuple[str, ...] = ()
    params: tuple[dict[str, Any], ...] = ()
    default_params: dict[str, Any] = None

    def __post_init__(self) -> None:
        if self.default_params is None:
            object.__setattr__(self, "default_params", {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_type": self.step_type,
            "title": self.title,
            "family": self.family,
            "supports_point_prompt": self.supports_point_prompt,
            "safety_tier": self.safety_tier,
            "capabilities": list(self.capabilities),
            "params": [dict(param) for param in self.params],
            "default_params": dict(self.default_params or {}),
        }


@dataclass(frozen=True)
class ActionCvMethodCatalog:
    version: str
    entries: tuple[ActionCvMethodCatalogEntry, ...]
    profile: str = ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL
    cv_mode: str = AppMode.GENERAL.value

    @property
    def step_types(self) -> tuple[str, ...]:
        return tuple(entry.step_type for entry in self.entries)

    def get(self, step_type: str) -> ActionCvMethodCatalogEntry | None:
        expected = str(step_type or "").strip()
        for entry in self.entries:
            if entry.step_type == expected:
                return entry
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "profile": self.profile,
            "cv_mode": self.cv_mode,
            "entries": [entry.to_dict() for entry in self.entries],
        }


def build_action_cv_method_catalog(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
    profile: str = ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL,
    allowed_step_types: set[str] | frozenset[str] | tuple[str, ...] | None = None,
    include_point_prompt: bool = False,
) -> ActionCvMethodCatalog:
    resolved_mode = parse_app_mode(cv_mode)
    definitions = get_step_definitions(cv_mode=resolved_mode)
    profile = str(profile or ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL)
    if profile not in {
        ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL,
        ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE,
    }:
        profile = ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL
    allowed = (
        frozenset(str(item) for item in allowed_step_types)
        if allowed_step_types is not None
        else DEFAULT_SAFE_LOCAL_STEP_TYPES
        if profile == ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL
        else None
    )
    entries: list[ActionCvMethodCatalogEntry] = []
    for step_type in sorted(definitions):
        if allowed is not None and step_type not in allowed:
            continue
        definition = definitions[step_type]
        descriptor = get_method_descriptor_by_step_type(step_type, cv_mode=resolved_mode)
        if descriptor is None or not bool(getattr(descriptor, "supports_pipeline", False)):
            continue
        supports_point_prompt = bool(getattr(descriptor, "supports_point_prompt", False))
        if supports_point_prompt and not include_point_prompt:
            continue
        params = tuple(_param_to_dict(param) for param in tuple(definition.params or ()))
        family = str(
            getattr(
                getattr(descriptor, "family", ""),
                "value",
                getattr(descriptor, "family", ""),
            )
            or ""
        )
        entries.append(
            ActionCvMethodCatalogEntry(
                step_type=step_type,
                title=str(definition.title or step_type),
                family=family,
                supports_point_prompt=supports_point_prompt,
                safety_tier=profile,
                capabilities=_capabilities_for_step(
                    family,
                    supports_point_prompt=supports_point_prompt,
                ),
                params=params,
                default_params=dict(definition.default_params or {}),
            )
        )
    payload = {
        "profile": profile,
        "cv_mode": resolved_mode.value,
        "include_point_prompt": include_point_prompt,
        "entries": [entry.to_dict() for entry in entries],
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:12]
    return ActionCvMethodCatalog(
        version=f"action-cv-methods.v2.{profile}+sha256:{digest}",
        entries=tuple(entries),
        profile=profile,
        cv_mode=resolved_mode.value,
    )


def _param_to_dict(param) -> dict[str, Any]:
    return {
        "name": str(getattr(param, "name", "") or ""),
        "kind": str(getattr(param, "kind", "") or ""),
        "default": getattr(param, "default", None),
        "min": getattr(param, "min_value", None),
        "max": getattr(param, "max_value", None),
        "step": getattr(param, "step", None),
        "choices": [
            {
                "value": getattr(choice, "value", None),
                "label": str(getattr(choice, "label", "") or ""),
            }
            for choice in tuple(getattr(param, "choices", ()) or ())
        ],
    }


def _capabilities_for_step(
    family: str,
    *,
    supports_point_prompt: bool,
) -> tuple[str, ...]:
    capabilities: list[str] = []
    if family:
        capabilities.append(str(family))
    if supports_point_prompt:
        capabilities.append("point_prompt")
    return tuple(capabilities)
