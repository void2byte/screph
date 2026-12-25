"""Feedback-owned inventory of the local draft, without reading its content."""

from __future__ import annotations

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor,
    EnforcementSource,
)
from data_privacy_center.filesystem_inventory import (
    FilesystemInventoryProvider, FilesystemSurface,
)

from .paths import get_feedback_dir


def build_feedback_data_provider() -> FilesystemInventoryProvider:
    provider_id = "feedback_data"
    descriptor = DataSurfaceDescriptor(
        area_id="feedback.drafts",
        title="Local context drafts and reviewed Agent task packages",
        owner_id=provider_id,
        data_class=DataClass.USER_OWNED_SOURCE,
        scope=DataScope.GLOBAL,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="feedback.drafts",
        sensitivity="sensitive",
        authoritative=True,
        rebuildable=False,
    )
    return FilesystemInventoryProvider(
        provider_id,
        (FilesystemSurface(descriptor=descriptor,
                           root_resolvers=(get_feedback_dir,)),),
    )
