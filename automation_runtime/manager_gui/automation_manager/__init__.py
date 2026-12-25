"""Automation Manager: supporting launcher and observer for ready scripts.

The script owns recognition and input through the Screph automation libraries
library. Manager exposes launch/control/EVT tools without eager Qt/OpenCV imports;
it is not the code-generation owner or a replacement for the final program.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "AutomationManagerWindow": (".window", "AutomationManagerWindow"),
    "GuiAutomationControlBackend": (
        ".control_backend",
        "GuiAutomationControlBackend",
    ),
    "GuiAutomationRuntimeTargetProvider": (
        ".runtime_target",
        "GuiAutomationRuntimeTargetProvider",
    ),
    "GuiLaunchReadinessIssue": (".launch_readiness", "GuiLaunchReadinessIssue"),
    "GuiLaunchReadinessReport": (
        ".launch_readiness",
        "GuiLaunchReadinessReport",
    ),
    "GuiOcrReadiness": (".launch_readiness", "GuiOcrReadiness"),
    "ScriptRunner": (".runner", "ScriptRunner"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
