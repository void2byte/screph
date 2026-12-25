"""Bounded inventory of camera-owned temporary workspaces, never generic cleanup."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
from time import perf_counter

from PySide6.QtCore import QCoreApplication

from data_privacy_center.contracts import (
    CleanupCapability, DataClass, DataScope, DataSurfaceDescriptor,
    EnforcementSource, InventorySnapshot, InventoryStatus,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface

PREFIXES = ("screph-calibration-", "screph-advanced-calibration-", "screph-camera-research-")


class CameraCalibrationDataProvider:
    provider_id = "camera_calibration_data"
    area_id = "camera.calibration.temporary"

    def __init__(self, *, temp_root=None):
        self.temp_root = Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir())
        self.descriptor = DataSurfaceDescriptor(area_id=self.area_id,
            title=QCoreApplication.translate("CameraCalibrationPrivacy", "Temporary camera calibration data"),
            owner_id=self.provider_id, data_class=DataClass.DERIVED_RESULT, scope=DataScope.SESSION,
            cleanup_capability=CleanupCapability.INVENTORY_ONLY, enforcement_source=EnforcementSource.OWNER_MANAGED,
            coverage_key=self.area_id, sensitivity="sensitive")

    def descriptors(self):
        return (self.descriptor,)

    def inventory(self, request):
        if request.area_ids and self.area_id not in request.area_ids:
            return ()
        started, paths, reason, visited = perf_counter(), [], "", 0
        try:
            with os.scandir(self.temp_root) as entries:
                for entry in entries:
                    if request.is_cancelled():
                        reason = "cancelled"; break
                    if perf_counter() - started >= request.max_seconds:
                        reason = "discovery_time_limit"; break
                    if visited >= request.max_entries:
                        reason = "discovery_entry_limit"; break
                    visited += 1
                    if entry.name.startswith(PREFIXES) and entry.is_dir(follow_symlinks=False):
                        paths.append(Path(entry.path))
        except OSError:
            return (InventorySnapshot.error(self.area_id, self.provider_id, reason="temporary_root_unavailable"),)
        provider = FilesystemInventoryProvider(self.provider_id, (FilesystemSurface(self.descriptor,
            tuple(lambda path=path: path for path in paths)),))
        bounded = replace(request, max_entries=max(1,request.max_entries-visited),
            max_seconds=max(.05,request.max_seconds-(perf_counter()-started)))
        snapshot = provider.inventory(bounded)[0]
        if reason:
            snapshot = replace(snapshot, status=InventoryStatus.CANCELLED if reason == "cancelled" else InventoryStatus.INCOMPLETE,
                incomplete_reasons=tuple(dict.fromkeys((*snapshot.incomplete_reasons,reason))))
        return (replace(snapshot,duration_ms=(perf_counter()-started)*1000),)


def build_camera_calibration_data_provider():
    return CameraCalibrationDataProvider()
