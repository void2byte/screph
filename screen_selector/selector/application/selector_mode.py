from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

class SelectorMode(str, Enum):
    GENERAL = "general"
    GUI_AUTOMATION = "gui_automation"
    INDUSTRIAL = "industrial"
    UAV = "uav"
    GROUND_ROBOTICS = "ground_robotics"


class SelectorCapability(str, Enum):
    FEATURE_AUTHOR = "feature.author"
    FEATURE_APPLY = "feature.apply"
    FEATURE_EDIT = "feature.edit"
    FEATURE_RELATE = "feature.relate"
    FEATURE_VIEW = "feature.view"
    CV_WORKSPACE = "cv.workspace"
    SELECTION_AREA_AUTO_OWNER = "selection_area.auto_owner"
    WINDOWS_UI_AUTOMATION = "windows_ui.automation"


DEFERRED_SELECTOR_MODES: dict[SelectorMode, str] = {
    SelectorMode.GROUND_ROBOTICS: (
        "Ground robotics selector mode is deferred and will be implemented "
        "later."
    ),
}


def parse_selector_mode(value: object) -> SelectorMode:
    if isinstance(value, SelectorMode):
        return value
    try:
        raw_value = getattr(value, "value", value)
        return SelectorMode(str(raw_value or "").strip().lower())
    except ValueError as exc:
        allowed = ", ".join(mode.value for mode in SelectorMode)
        raise ValueError(
            f"Unknown selector mode {value!r}; expected one of: {allowed}."
        ) from exc


def is_deferred_selector_mode(mode: object) -> bool:
    return parse_selector_mode(mode) in DEFERRED_SELECTOR_MODES


@dataclass(frozen=True)
class SelectorModeProfile:
    mode: SelectorMode
    capabilities: frozenset[SelectorCapability]
    allowed_feature_kinds: tuple[str, ...] = ()
    note: str = ""
    surface: str = ""
    maturity: str = "active"
    workflow_ready: bool = True
    blocked_reason: str = ""
    safety_note: str = ""

    def allows(self, capability: SelectorCapability | str) -> bool:
        resolved = (
            capability
            if isinstance(capability, SelectorCapability)
            else SelectorCapability(str(capability))
        )
        return resolved in self.capabilities

    def allows_feature_kind(self, feature_kind: str) -> bool:
        can_author = self.allows(SelectorCapability.FEATURE_AUTHOR)
        kind_allowed = (
            str(feature_kind or "").strip() in self.allowed_feature_kinds
        )
        return can_author and kind_allowed

    def allows_applied_feature_kind(self, feature_kind: str) -> bool:
        can_apply = self.allows(SelectorCapability.FEATURE_APPLY)
        kind_allowed = str(feature_kind or "").strip() in self.allowed_feature_kinds
        return can_apply and kind_allowed

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "capabilities": sorted(item.value for item in self.capabilities),
            "allowed_feature_kinds": list(self.allowed_feature_kinds),
            "note": self.note,
            "surface": self.surface or self.mode.value,
            "maturity": self.maturity,
            "workflow_ready": bool(self.workflow_ready),
            "blocked_reason": self.blocked_reason,
            "safety_note": self.safety_note,
        }


ALL_SELECTOR_FEATURE_KINDS: tuple[str, ...] = (
    "pixel",
    "region",
    "pattern",
    "region_grid",
    "static_diff",
    "target",
)


def unavailable_selector_mode_profile(mode: object, reason: str) -> SelectorModeProfile:
    """Core-owned denial profile; no optional domain is used as a fallback."""
    return SelectorModeProfile(
        mode=parse_selector_mode(mode), capabilities=frozenset(),
        maturity="unavailable", workflow_ready=False, blocked_reason=reason,
    )


def selector_mode_profile(mode: object) -> SelectorModeProfile:
    from mode_plugins.catalog import PluginUnavailable, get_registry

    resolved = parse_selector_mode(mode)
    try:
        payload = dict(get_registry().mode(resolved.value).selector_profile)
    except PluginUnavailable as exc:
        return unavailable_selector_mode_profile(resolved, str(exc))
    payload["capabilities"] = frozenset(
        SelectorCapability(value) for value in payload.get("capabilities", ())
    )
    payload["allowed_feature_kinds"] = tuple(payload.get("allowed_feature_kinds", ()))
    return SelectorModeProfile(mode=resolved, **payload)
