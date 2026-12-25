"""Plan 39 supported-surface inventory contracts and registry adapters."""

from .contracts import (
    CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION,
    CVSurfaceComponentKind,
    CVSurfaceIdentity,
    CVSurfaceIdentityPolicy,
    CVSurfaceInventoryEntry,
    CVSurfaceInventoryManifest,
    CVSurfaceInventoryStatus,
    CVSurfaceRegistration,
    decode_surface_inventory_manifest,
    encode_surface_inventory_manifest,
)
from .inventory import (
    build_surface_inventory_manifest,
    collect_association_backend_registrations,
    collect_method_registrations,
    collect_temporal_provider_registrations,
)

__all__ = [
    "CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION",
    "CVSurfaceComponentKind",
    "CVSurfaceIdentity",
    "CVSurfaceIdentityPolicy",
    "CVSurfaceInventoryEntry",
    "CVSurfaceInventoryManifest",
    "CVSurfaceInventoryStatus",
    "CVSurfaceRegistration",
    "build_surface_inventory_manifest",
    "collect_association_backend_registrations",
    "collect_method_registrations",
    "collect_temporal_provider_registrations",
    "decode_surface_inventory_manifest",
    "encode_surface_inventory_manifest",
]
