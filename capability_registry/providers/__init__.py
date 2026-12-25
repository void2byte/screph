"""Built-in passive capability providers."""

from .cv_assets import CVAssetsPassiveIOProvider
from .optional_features import OptionalFeaturesPassiveProvider
from .platform_surfaces import PlatformSurfacesPassiveProvider
from .program_modes import ProgramModesPassiveProvider
from .runtime_dependencies import RuntimeDependenciesPassiveProvider
from .voice_runtime import VoiceRuntimePassiveProvider

__all__ = [
    "CVAssetsPassiveIOProvider",
    "OptionalFeaturesPassiveProvider",
    "PlatformSurfacesPassiveProvider",
    "ProgramModesPassiveProvider",
    "RuntimeDependenciesPassiveProvider",
    "VoiceRuntimePassiveProvider",
]
