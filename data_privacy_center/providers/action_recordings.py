"""Read-only inventory of recordings of user actions that nobody gave a folder of their own."""

from __future__ import annotations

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


def _default_output():
    from screph_action_recording.control import default_output

    return default_output()


def build_action_recordings_data_provider() -> FilesystemInventoryProvider:
    provider_id = "action_recordings_data"
    return FilesystemInventoryProvider(
        provider_id,
        (
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="capture.action_recordings.global",
                    title="Recordings of user actions",
                    owner_id=provider_id,
                    data_class=DataClass.USER_OWNED_SOURCE,
                    scope=DataScope.GLOBAL,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="capture.action_recordings.global",
                    description="Pictures of a window and the actions in it. The person deletes them.",
                    sensitivity="sensitive",
                    authoritative=True,
                ),
                root_resolvers=(_default_output,),
            ),
        ),
    )


__all__ = ["build_action_recordings_data_provider"]
