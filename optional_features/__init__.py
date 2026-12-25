"""Optional feature contracts, registry, and stub implementations."""

from optional_features.registry import (
    OptionalFeatureRegistry,
    clear_optional_feature_registry_cache,
    get_optional_feature_registry,
)

__all__ = [
    "OptionalFeatureRegistry",
    "clear_optional_feature_registry_cache",
    "get_optional_feature_registry",
]
