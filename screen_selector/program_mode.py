from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from screen_selector.cv.app_mode import (
    AppMode,
    app_mode_unavailable_reason,
    is_selectable_app_mode,
)
from screen_selector.cv.app_mode_profile import cv_app_mode_profile
from screen_selector.selector.application.selector_mode import (
    DEFERRED_SELECTOR_MODES,
    SelectorMode,
    is_deferred_selector_mode,
    selector_mode_profile,
)


class ProgramMode(str, Enum):
    GENERAL = "general"
    GUI_AUTOMATION = "gui_automation"
    INDUSTRIAL = "industrial"
    UAV = "uav"
    GROUND_ROBOTICS = "ground_robotics"


@dataclass(frozen=True)
class ProgramModeBinding:
    mode: ProgramMode
    cv_mode: AppMode
    selector_mode: SelectorMode


@dataclass(frozen=True)
class ProgramModeProfile:
    mode: ProgramMode
    cv_mode: AppMode
    selector_mode: SelectorMode
    selectable: bool
    availability_reason: str
    maturity: str
    workflow_ready: bool
    blocking_reasons: tuple[dict[str, object], ...]
    cv_profile: dict[str, object]
    selector_profile: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "cv_mode": self.cv_mode.value,
            "selector_mode": self.selector_mode.value,
            "selectable": self.selectable,
            "availability_reason": self.availability_reason,
            "maturity": self.maturity,
            "workflow_ready": self.workflow_ready,
            "blocking_reasons": [dict(item) for item in self.blocking_reasons],
            "cv_profile": dict(self.cv_profile),
            "selector_profile": dict(self.selector_profile),
        }


# These values are execution-domain contracts, not UI composition. Availability
# and presentation are supplied by installed plugins.
PROGRAM_MODE_BINDINGS = {
    mode: ProgramModeBinding(mode, AppMode(mode.value), SelectorMode(mode.value))
    for mode in ProgramMode
}


def parse_program_mode(value: object) -> ProgramMode:
    if isinstance(value, ProgramMode):
        return value
    raw_value = getattr(value, "value", value)
    try:
        return ProgramMode(str(raw_value or "").strip().lower())
    except ValueError as exc:
        allowed = ", ".join(mode.value for mode in ProgramMode)
        raise ValueError(
            f"Unknown program mode {value!r}; expected one of: {allowed}."
        ) from exc


def program_mode_profile(value: object) -> ProgramModeProfile:
    mode = parse_program_mode(value)
    binding = PROGRAM_MODE_BINDINGS[mode]
    cv_profile = cv_app_mode_profile(binding.cv_mode).to_dict()
    selector_profile = selector_mode_profile(binding.selector_mode).to_dict()
    selectable = is_selectable_app_mode(
        binding.cv_mode
    ) and not is_deferred_selector_mode(binding.selector_mode)
    availability_reason = _availability_reason(binding)
    blocking_reasons = _profile_blocking_reasons(
        mode,
        cv_profile=cv_profile,
        selector_profile=selector_profile,
    )
    return ProgramModeProfile(
        mode=mode,
        cv_mode=binding.cv_mode,
        selector_mode=binding.selector_mode,
        selectable=selectable,
        availability_reason=availability_reason,
        maturity=_combined_maturity(cv_profile, selector_profile),
        workflow_ready=selectable and not blocking_reasons,
        blocking_reasons=blocking_reasons,
        cv_profile=cv_profile,
        selector_profile=selector_profile,
    )


def program_mode_profiles() -> tuple[ProgramModeProfile, ...]:
    return tuple(program_mode_profile(mode) for mode in ProgramMode)


def _availability_reason(binding: ProgramModeBinding) -> str:
    reasons = [
        app_mode_unavailable_reason(binding.cv_mode),
        DEFERRED_SELECTOR_MODES.get(binding.selector_mode, ""),
    ]
    return "; ".join(dict.fromkeys(reason for reason in reasons if reason))


def _combined_maturity(
    cv_profile: dict[str, object],
    selector_profile: dict[str, object],
) -> str:
    maturities = tuple(
        dict.fromkeys(
            str(profile.get("maturity") or "active")
            for profile in (cv_profile, selector_profile)
        )
    )
    return maturities[0] if len(maturities) == 1 else "+".join(maturities)


def _profile_blocking_reasons(
    mode: ProgramMode,
    *,
    cv_profile: dict[str, object],
    selector_profile: dict[str, object],
) -> tuple[dict[str, object], ...]:
    reasons: list[dict[str, object]] = []
    for source, profile in (
        ("cv_mode", cv_profile),
        ("selector_mode", selector_profile),
    ):
        if bool(profile.get("workflow_ready", True)):
            continue
        reasons.append(
            {
                "source": source,
                "code": str(
                    profile.get("blocked_reason")
                    or f"{source}_workflow_not_ready"
                ),
                "mode": mode.value,
                "surface": str(profile.get("surface") or ""),
                "maturity": str(profile.get("maturity") or ""),
                "severity": "error",
            }
        )
    return tuple(reasons)
