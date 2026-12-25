"""Inventory owned proxy accounts and Codex histories without reading content."""

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor, EnforcementSource,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface
from .service import state_root


def build_opencodex_data_provider():
    descriptor = DataSurfaceDescriptor(
        area_id="opencodex.state", title="OpenCodex accounts, conversations and runtime state",
        owner_id="opencodex_host_data", data_class=DataClass.AGENT_HISTORY,
        scope=DataScope.GLOBAL, cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="opencodex.state", sensitivity="sensitive",
    )
    return FilesystemInventoryProvider("opencodex_host_data", (
        FilesystemSurface(descriptor=descriptor, root_resolvers=(state_root,)),
    ))
