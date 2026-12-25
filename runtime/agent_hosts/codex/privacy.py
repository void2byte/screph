"""Read-only inventory of Codex-owned state; never edit native history files."""

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor, EnforcementSource,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface
from runtime.dependencies.codex import account_home


def build_codex_data_provider():
    descriptor = DataSurfaceDescriptor(
        area_id="codex.home", title="Codex conversations and runtime state",
        owner_id="codex_host_data", data_class=DataClass.AGENT_HISTORY,
        scope=DataScope.GLOBAL, cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="codex.home", sensitivity="sensitive",
    )
    return FilesystemInventoryProvider("codex_host_data", (
        FilesystemSurface(descriptor=descriptor, root_resolvers=(account_home,)),
    ))
