"""Read-only inventory for global Agent Handoff v2 owner state."""

from __future__ import annotations

from utils.app_paths import get_runtime_file

from data_privacy_center.contracts import (
    CleanupCapability,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
)
from data_privacy_center.filesystem_inventory import (
    FilesystemInventoryProvider,
    FilesystemSurface,
)


def build_handoff_data_provider() -> FilesystemInventoryProvider:
    provider_id = "agent_handoff_data"
    return FilesystemInventoryProvider(
        provider_id,
        (
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="agent_handoff.runtime.global",
                    title="Agent Handoff control state and receipts",
                    owner_id=provider_id,
                    data_class=DataClass.HANDOFF_DELIVERY,
                    scope=DataScope.GLOBAL,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="agent_handoff.runtime.global",
                    sensitivity="sensitive",
                ),
                root_resolvers=(
                    lambda: get_runtime_file(
                        "runtime",
                        "agent_handoff",
                        "v2",
                    ),
                ),
            ),
        ),
    )


__all__ = ["build_handoff_data_provider"]
