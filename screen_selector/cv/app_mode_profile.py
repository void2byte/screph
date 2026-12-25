from __future__ import annotations

from dataclasses import dataclass

from .app_mode import AppMode, parse_app_mode


@dataclass(frozen=True)
class CVAppModeProfile:
    mode: AppMode
    surface: str
    maturity: str = "active"
    workflow_ready: bool = True
    blocked_reason: str = ""
    safety_note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "surface": self.surface,
            "maturity": self.maturity,
            "workflow_ready": bool(self.workflow_ready),
            "blocked_reason": self.blocked_reason,
            "safety_note": self.safety_note,
        }


def cv_app_mode_profile(mode: object) -> CVAppModeProfile:
    from mode_plugins.catalog import PluginUnavailable, get_registry

    resolved = parse_app_mode(mode)
    try:
        payload = dict(get_registry().mode(resolved.value).cv_profile)
    except PluginUnavailable as exc:
        return CVAppModeProfile(
            mode=resolved, surface="", maturity="unavailable",
            workflow_ready=False, blocked_reason=str(exc),
        )
    return CVAppModeProfile(mode=resolved, **payload)
