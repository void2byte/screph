"""Application-level CV mode contract shared by UI and pipeline persistence."""

from __future__ import annotations

from enum import Enum


class AppMode(str, Enum):
    GENERAL = "general"
    GUI_AUTOMATION = "gui_automation"
    INDUSTRIAL = "industrial"
    UAV = "uav"
    GROUND_ROBOTICS = "ground_robotics"


# Ground robotics has domain prototypes and persisted package contracts, but it
# is intentionally not exposed as a user-selectable CV mode yet.
DEFERRED_APP_MODE_REASONS: dict[AppMode, str] = {
    AppMode.GROUND_ROBOTICS: (
        "Ground robotics CV mode is deferred and will be implemented later."
    ),
}

SELECTABLE_APP_MODES: tuple[AppMode, ...] = (
    AppMode.GENERAL,
    AppMode.GUI_AUTOMATION,
    AppMode.INDUSTRIAL,
    AppMode.UAV,
)

DEFERRED_APP_MODES: tuple[AppMode, ...] = tuple(DEFERRED_APP_MODE_REASONS)


def parse_app_mode(value: object) -> AppMode:
    """Parse a persisted mode without silently accepting invalid values."""
    if isinstance(value, AppMode):
        return value
    try:
        return AppMode(str(value or "").strip().lower())
    except ValueError as exc:
        allowed = ", ".join(mode.value for mode in AppMode)
        raise ValueError(
            f"Unknown CV application mode {value!r}; expected one of: {allowed}."
        ) from exc


def is_selectable_app_mode(value: object) -> bool:
    from mode_plugins.catalog import get_registry, PluginUnavailable
    try:
        return get_registry().mode(parse_app_mode(value).value).selectable
    except PluginUnavailable:
        return False


def is_deferred_app_mode(value: object) -> bool:
    return parse_app_mode(value) in DEFERRED_APP_MODES


def app_mode_unavailable_reason(value: object) -> str:
    from mode_plugins.catalog import get_registry, PluginUnavailable
    try:
        return get_registry().mode(parse_app_mode(value).value).unavailable_reason
    except PluginUnavailable as exc:
        return str(exc)


def selectable_app_mode_values() -> tuple[str, ...]:
    return tuple(mode.value for mode in AppMode if is_selectable_app_mode(mode))


def deferred_app_mode_values() -> tuple[str, ...]:
    return tuple(mode.value for mode in DEFERRED_APP_MODES)
