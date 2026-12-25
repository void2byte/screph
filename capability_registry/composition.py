"""Default capability registry composition."""

from __future__ import annotations

from .providers import (
    CVAssetsPassiveIOProvider,
    OptionalFeaturesPassiveProvider,
    PlatformSurfacesPassiveProvider,
    ProgramModesPassiveProvider,
    RuntimeDependenciesPassiveProvider,
    VoiceRuntimePassiveProvider,
)
from .registry import CapabilityRegistry


def build_default_capability_registry() -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(RuntimeDependenciesPassiveProvider())
    registry.register(VoiceRuntimePassiveProvider())
    registry.register(ProgramModesPassiveProvider())
    registry.register(OptionalFeaturesPassiveProvider())
    registry.register(PlatformSurfacesPassiveProvider())
    registry.register(CVAssetsPassiveIOProvider())
    return registry


__all__ = ["build_default_capability_registry"]
