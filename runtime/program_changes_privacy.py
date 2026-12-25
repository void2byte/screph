"""Inventory of received program changes and of the requests that they answer.

The files are counted and never read. Nothing is deleted by age: the folder holds the words of
the person, the signed files and the record of what is switched on.
"""

from __future__ import annotations

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor, EnforcementSource,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface
from runtime.program_changes.places import changes_dir


def build_program_changes_data_provider() -> FilesystemInventoryProvider:
    provider_id = "program_changes_data"
    descriptor = DataSurfaceDescriptor(
        area_id="program.changes",
        title="Requests to the developer, received program changes and their state",
        owner_id=provider_id,
        data_class=DataClass.USER_OWNED_SOURCE,
        scope=DataScope.GLOBAL,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="program.changes",
        sensitivity="sensitive",
        authoritative=True,
        rebuildable=False,
    )
    return FilesystemInventoryProvider(
        provider_id, (FilesystemSurface(descriptor=descriptor, root_resolvers=(changes_dir,)),))
