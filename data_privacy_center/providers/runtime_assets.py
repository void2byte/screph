"""Read-only inventory for owner-managed runtimes and model assets."""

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


def build_runtime_assets_data_provider() -> FilesystemInventoryProvider:
    provider_id = "runtime_assets_data"
    return FilesystemInventoryProvider(
        provider_id,
        (
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="runtime.dependencies.managed",
                    title="Managed runtime dependencies",
                    owner_id=provider_id,
                    data_class=DataClass.MANAGED_RUNTIME,
                    scope=DataScope.MANAGED_ASSET,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="runtime.dependencies.managed",
                    rebuildable=True,
                ),
                root_resolvers=(lambda: get_runtime_file("deps"),),
            ),
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="runtime.models.managed",
                    title="Managed CV and ML model assets",
                    owner_id=provider_id,
                    data_class=DataClass.MANAGED_RUNTIME,
                    scope=DataScope.MANAGED_ASSET,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="runtime.models.managed",
                    rebuildable=True,
                ),
                root_resolvers=(lambda: get_runtime_file("ml_models"),),
            ),
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="runtime.dependencies.state",
                    title="Runtime dependency state and install locks",
                    owner_id=provider_id,
                    data_class=DataClass.CACHE,
                    scope=DataScope.GLOBAL,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="runtime.dependencies.state",
                    rebuildable=True,
                ),
                root_resolvers=(
                    lambda: get_runtime_file(
                        "runtime",
                        "dependencies",
                    ),
                ),
            ),
            FilesystemSurface(
                descriptor=DataSurfaceDescriptor(
                    area_id="cv.task_catalog.user.global",
                    title="Installed user CV task catalogs",
                    owner_id=provider_id,
                    data_class=DataClass.USER_OWNED_SOURCE,
                    scope=DataScope.GLOBAL,
                    cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                    enforcement_source=EnforcementSource.OWNER_MANAGED,
                    coverage_key="cv.task_catalog.user.global",
                    sensitivity="internal",
                    authoritative=True,
                ),
                root_resolvers=(
                    lambda: get_runtime_file(
                        "screen_selector",
                        "cv",
                        "task_catalog",
                        "catalogs",
                    ),
                ),
            ),
        ),
    )


__all__ = ["build_runtime_assets_data_provider"]
