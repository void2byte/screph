"""Passive inventory of the plugin owner's finite preferences store files."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import stat
from time import perf_counter

from PySide6.QtCore import QCoreApplication

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor,
    EnforcementSource, InventoryStatus,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface

from .preferences_port import get_plugin_preferences_path


class PluginPreferencesDataProvider:
    provider_id = "application_plugin_data"
    area_id = "application.plugins.preferences"

    def __init__(self, *, store_path=None):
        self._store_path = Path(store_path) if store_path is not None else get_plugin_preferences_path()
        self._descriptor = DataSurfaceDescriptor(
            area_id=self.area_id,
            title=QCoreApplication.translate("PluginPreferencesPrivacy", "Plugin preferences"),
            description=QCoreApplication.translate("PluginPreferencesPrivacy",
                "Private plugin preferences and SQLite sidecars; inventory reads file metadata only."),
            owner_id=self.provider_id, data_class=DataClass.USER_OWNED_SOURCE, scope=DataScope.GLOBAL,
            cleanup_capability=CleanupCapability.INVENTORY_ONLY,
            enforcement_source=EnforcementSource.OWNER_MANAGED, coverage_key=self.area_id,
            sensitivity="sensitive", authoritative=True, rebuildable=False,
        )

    def descriptors(self):
        return (self._descriptor,)

    def inventory(self, request):
        if request.area_ids and self.area_id not in request.area_ids:
            return ()
        started = perf_counter()
        deadline = started + request.max_seconds
        reasons, paths = [], []
        visited = skipped = 0

        def stopped():
            if request.is_cancelled():
                reasons.append("cancelled")
                return True
            if perf_counter() >= deadline:
                reasons.append("time_limit")
                return True
            return False

        def inspect(path, *, reserve=1):
            nonlocal visited
            if stopped():
                return None
            if visited + reserve > request.max_entries:
                reasons.append("entry_limit")
                return None
            visited += reserve
            try:
                return path.lstat()
            except FileNotFoundError:
                return None
            except OSError:
                reasons.append("root_unavailable")
                return None

        # The path helper already selects the runtime data root. Check only that
        # boundary and local_state, never ancestors or personal plugin folders.
        for parent in (self._store_path.parent.parent, self._store_path.parent):
            item = inspect(parent)
            if item is None:
                break
            if _unsafe(item):
                skipped += 1
                reasons.append("unsafe_root")
                break
            if not stat.S_ISDIR(item.st_mode):
                reasons.append("unsupported_root_type")
                break
        else:
            for suffix in ("", "-journal", "-wal", "-shm"):
                path = self._store_path.with_name(self._store_path.name + suffix)
                # Reserve the shared scanner's second metadata observation too.
                item = inspect(path, reserve=2)
                if reasons and reasons[-1] in {"cancelled", "time_limit", "entry_limit"}:
                    break
                if item is None:
                    continue
                if _unsafe(item):
                    skipped += 1
                    reasons.append("unsafe_root")
                elif not stat.S_ISREG(item.st_mode):
                    skipped += 1
                    reasons.append("unsupported_root_type")
                else:
                    paths.append(path)

        provider = FilesystemInventoryProvider(self.provider_id, (FilesystemSurface(
            self._descriptor, tuple(lambda path=path: path for path in paths), regular_files_only=True),))
        # A deadline guard preserves the original total budget even though the
        # public request contract has a 50ms minimum for a fresh inventory.
        bounded = replace(request, is_cancelled=stopped,
                          max_seconds=max(.05, deadline - perf_counter()))
        snapshot = provider.inventory(bounded)[0]
        if "cancelled" in reasons:
            status = InventoryStatus.CANCELLED
        elif reasons:
            status = InventoryStatus.INCOMPLETE
        else:
            status = snapshot.status
        inherited = tuple(reason for reason in snapshot.incomplete_reasons if reason != "cancelled")
        return (replace(snapshot, status=status,
                        skipped_unsafe_count=snapshot.skipped_unsafe_count + skipped,
                        incomplete_reasons=tuple(dict.fromkeys((*inherited, *reasons))),
                        duration_ms=(perf_counter() - started) * 1000),)


def _unsafe(item):
    return (stat.S_ISLNK(item.st_mode)
            or bool(getattr(item, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))


def build_plugin_preferences_data_provider():
    return PluginPreferencesDataProvider()
