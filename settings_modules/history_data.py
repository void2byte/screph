"""Metadata-only inventory of settings-owned history and checkpoints."""

from pathlib import Path

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor, EnforcementSource,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface


def _default_history_root():
    from settings_modules.change_history import default_settings_history_path

    return default_settings_history_path().parent


def build_settings_history_data_provider(*, history_root=None):
    """Inventory declared history files without reading values or creating stores."""
    resolver = _default_history_root if history_root is None else lambda: Path(history_root)
    provider_id = "settings_history_data"
    descriptor = DataSurfaceDescriptor(
        area_id="settings.history",
        title="Settings history and checkpoints",
        owner_id=provider_id,
        data_class=DataClass.SETTINGS_HISTORY,
        scope=DataScope.GLOBAL,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="settings.history",
        sensitivity="sensitive",
        rebuildable=False,
    )
    return FilesystemInventoryProvider(
        provider_id,
        (FilesystemSurface(descriptor=descriptor, root_resolvers=(resolver,)),),
    )
