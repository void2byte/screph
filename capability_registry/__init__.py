"""Headless capability discovery and readiness aggregation."""

from .contracts import (
    CapabilityBlocker,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilityProvider,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    ProbeRequest,
)
from .registry import (
    CapabilityRegistry,
    CapabilityRegistryError,
    DuplicateCapabilityError,
    DuplicateProviderError,
)

__all__ = [
    "CapabilityBlocker",
    "CapabilityDefinition",
    "CapabilityEvidence",
    "CapabilityProvider",
    "CapabilityRegistry",
    "CapabilityRegistryError",
    "CapabilitySnapshot",
    "CapabilityState",
    "DuplicateCapabilityError",
    "DuplicateProviderError",
    "ProbeClass",
    "ProbeRequest",
]
