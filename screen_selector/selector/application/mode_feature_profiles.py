"""Selector capability accessors independent from the CV workspace mode."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from screen_selector.shared.enums import InteractionMode
from screen_selector.program_mode_runtime import program_mode_projection_error

from .creation_tools import FEATURE_KIND_BY_CREATION_MODE
from .selector_mode import (
    SelectorCapability,
    SelectorMode,
    SelectorModeProfile,
    parse_selector_mode,
    selector_mode_profile,
    unavailable_selector_mode_profile,
)
from .selector_mode_settings import selector_mode_from_settings

logger = logging.getLogger(__name__)

FEATURE_KIND_BY_INTERACTION_MODE: dict[InteractionMode, str] = dict(
    FEATURE_KIND_BY_CREATION_MODE
)


def feature_profile_for_app_mode(mode: object) -> SelectorModeProfile:
    return selector_mode_profile(mode)


def selector_mode_for_owner(
    owner: object | None,
    *,
    context: str,
) -> SelectorMode:
    service = _transition_service_for_owner(owner)
    if service is not None:
        return parse_selector_mode(service.current_mode)
    return selector_mode_from_settings(
        _settings_manager_for_owner(owner),
        context=context,
    )


def feature_profile_for_owner(
    owner: object | None,
    *,
    context: str = "SelectorModeCapabilityProfile",
) -> SelectorModeProfile:
    try:
        mode = selector_mode_for_owner(owner, context=context)
        profile = selector_mode_profile(mode)
        error = program_mode_projection_error(owner)
        if error:
            return replace(
                profile,
                capabilities=profile.capabilities.intersection({
                    SelectorCapability.FEATURE_VIEW, SelectorCapability.CV_WORKSPACE,
                }),
                workflow_ready=False, blocked_reason=error,
            )
        return profile
    except (RuntimeError, ValueError):
        logger.exception(
            "Selector capability profile resolution failed closed context=%s.",
            context,
        )
        return unavailable_selector_mode_profile(SelectorMode.GENERAL, "selector_mode_context_unavailable")


def selector_capability_allowed_for_owner(
    owner: object | None,
    capability: SelectorCapability | str,
    *,
    context: str,
) -> bool:
    return feature_profile_for_owner(owner, context=context).allows(capability)


def feature_kind_for_interaction_mode(mode: object) -> str:
    interaction_mode = _parse_interaction_mode(mode)
    if interaction_mode is None:
        return ""
    return FEATURE_KIND_BY_INTERACTION_MODE.get(interaction_mode, "")


def is_feature_interaction_mode(mode: object) -> bool:
    return bool(feature_kind_for_interaction_mode(mode))


def feature_interaction_mode_allowed(
    owner: object | None,
    mode: object,
    *,
    context: str = "SelectorFeatureInteractionMode",
) -> bool:
    kind = feature_kind_for_interaction_mode(mode)
    if not kind:
        return True
    profile = feature_profile_for_owner(owner, context=context)
    can_author = profile.allows(SelectorCapability.FEATURE_AUTHOR)
    return can_author and profile.allows_feature_kind(kind)


def feature_kind_allowed_for_owner(
    owner: object | None,
    feature_kind: str,
    *,
    context: str = "SelectorFeatureKind",
) -> bool:
    profile = feature_profile_for_owner(owner, context=context)
    return profile.allows_feature_kind(feature_kind)


def auto_feature_owner_enabled_for_owner(
    owner: object | None,
    *,
    context: str = "SelectionAreaFeatureAutoOwner",
) -> bool:
    return selector_capability_allowed_for_owner(
        owner,
        SelectorCapability.SELECTION_AREA_AUTO_OWNER,
        context=context,
    )


def manual_feature_owner_enabled_for_owner(
    owner: object | None,
    *,
    context: str = "SelectionAreaFeatureManualOwner",
) -> bool:
    return selector_capability_allowed_for_owner(
        owner,
        SelectorCapability.FEATURE_EDIT,
        context=context,
    )


def _parse_interaction_mode(mode: object) -> InteractionMode | None:
    if isinstance(mode, InteractionMode):
        return mode
    text = str(mode or "").strip()
    if not text:
        return None
    try:
        return InteractionMode[text.upper()]
    except KeyError:
        try:
            return InteractionMode(text)
        except ValueError:
            return None


def _transition_service_for_owner(owner: object | None) -> Any:
    for candidate in _owner_graph(owner):
        service = getattr(candidate, "mode_transition_service", None)
        if service is not None:
            return service
    return None


def _settings_manager_for_owner(owner: object | None) -> Any:
    for candidate in _owner_graph(owner):
        settings_manager = getattr(candidate, "settings_manager", None)
        if settings_manager is not None:
            return settings_manager
    return None


def _owner_graph(owner: object | None):
    seen: set[int] = set()
    queue = [owner]
    while queue:
        candidate = queue.pop(0)
        if candidate is None or id(candidate) in seen:
            continue
        seen.add(id(candidate))
        yield candidate
        for attr_name in ("mw", "main_window", "main_window_logic"):
            nested = getattr(candidate, attr_name, None)
            if nested is not None:
                queue.append(nested)
