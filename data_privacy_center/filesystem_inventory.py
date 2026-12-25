"""Bounded, cancellable, non-following filesystem inventory provider."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat as stat_module
from time import perf_counter
from typing import Callable

from .contracts import (
    DataSurfaceDescriptor,
    InventoryRequest,
    InventorySnapshot,
    InventoryStatus,
    utc_now_iso,
)


PathResolver = Callable[[], Path]
_REPARSE_POINT = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


@dataclass(frozen=True, slots=True)
class FilesystemSurface:
    descriptor: DataSurfaceDescriptor
    root_resolvers: tuple[PathResolver, ...]
    excluded_root_resolvers: tuple[PathResolver, ...] = ()
    regular_files_only: bool = False


class FilesystemInventoryProvider:
    """Inventories declared roots only and never exposes their raw paths."""

    def __init__(
        self,
        provider_id: str,
        surfaces: tuple[FilesystemSurface, ...],
    ) -> None:
        self.provider_id = provider_id
        self._surfaces = tuple(surfaces)
        self._by_area = {
            surface.descriptor.area_id: surface
            for surface in self._surfaces
        }

    def descriptors(self):
        return tuple(surface.descriptor for surface in self._surfaces)

    def inventory(self, request: InventoryRequest):
        requested = set(request.area_ids)
        surfaces = (
            tuple(
                surface
                for surface in self._surfaces
                if surface.descriptor.area_id in requested
            )
            if requested
            else self._surfaces
        )
        return tuple(
            _scan_surface(
                self.provider_id,
                surface,
                request=request,
            )
            for surface in surfaces
        )


@dataclass(slots=True)
class _ScanCounters:
    files: int = 0
    directories: int = 0
    bytes: int = 0
    visited: int = 0
    scanned_roots: int = 0
    skipped_unsafe: int = 0
    oldest_timestamp: float | None = None
    newest_timestamp: float | None = None

    def observe_timestamp(self, value: float) -> None:
        self.oldest_timestamp = (
            value
            if self.oldest_timestamp is None
            else min(self.oldest_timestamp, value)
        )
        self.newest_timestamp = (
            value
            if self.newest_timestamp is None
            else max(self.newest_timestamp, value)
        )


def _scan_surface(
    provider_id: str,
    surface: FilesystemSurface,
    *,
    request: InventoryRequest,
) -> InventorySnapshot:
    started = perf_counter()
    counters = _ScanCounters()
    reasons: list[str] = []
    excluded = tuple(
        _absolute_lexical(resolver())
        for resolver in surface.excluded_root_resolvers
    )
    roots = tuple(
        _absolute_lexical(resolver())
        for resolver in surface.root_resolvers
    )
    deadline = started + request.max_seconds

    for root in roots:
        if request.is_cancelled():
            reasons.append("cancelled")
            break
        if perf_counter() >= deadline:
            reasons.append("time_limit")
            break
        if _is_excluded(root, excluded):
            reasons.append("root_excluded")
            continue
        try:
            root_stat = root.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            reasons.append("root_unavailable")
            continue
        if _is_link_or_reparse(root, root_stat):
            counters.skipped_unsafe += 1
            reasons.append("unsafe_root")
            continue
        counters.scanned_roots += 1
        if stat_module.S_ISREG(root_stat.st_mode):
            _observe_file(counters, root_stat)
            continue
        if surface.regular_files_only or not stat_module.S_ISDIR(root_stat.st_mode):
            counters.skipped_unsafe += 1
            reasons.append("unsupported_root_type")
            continue
        _scan_directory(
            root,
            excluded=excluded,
            counters=counters,
            request=request,
            deadline=deadline,
            reasons=reasons,
        )
        if reasons and reasons[-1] in {"cancelled", "time_limit", "entry_limit"}:
            break

    status = _inventory_status(counters, reasons)
    captured_at = utc_now_iso()
    generation = _inventory_generation(
        surface.descriptor.area_id,
        counters,
        reasons,
    )
    return InventorySnapshot(
        area_id=surface.descriptor.area_id,
        provider_id=provider_id,
        status=status,
        captured_at=captured_at,
        file_count=counters.files,
        directory_count=counters.directories,
        byte_count=counters.bytes,
        oldest_at=_timestamp_iso(counters.oldest_timestamp),
        newest_at=_timestamp_iso(counters.newest_timestamp),
        scanned_root_count=counters.scanned_roots,
        skipped_unsafe_count=counters.skipped_unsafe,
        incomplete_reasons=tuple(dict.fromkeys(reasons)),
        generation=generation,
        duration_ms=(perf_counter() - started) * 1000.0,
    )


def _scan_directory(
    root: Path,
    *,
    excluded: tuple[Path, ...],
    counters: _ScanCounters,
    request: InventoryRequest,
    deadline: float,
    reasons: list[str],
) -> None:
    stack = [root]
    while stack:
        if request.is_cancelled():
            reasons.append("cancelled")
            return
        if perf_counter() >= deadline:
            reasons.append("time_limit")
            return
        current = stack.pop()
        if _is_excluded(current, excluded):
            continue
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if request.is_cancelled():
                        reasons.append("cancelled")
                        return
                    if perf_counter() >= deadline:
                        reasons.append("time_limit")
                        return
                    counters.visited += 1
                    if counters.visited > request.max_entries:
                        reasons.append("entry_limit")
                        return
                    candidate = _absolute_lexical(Path(entry.path))
                    if _is_excluded(candidate, excluded):
                        continue
                    try:
                        entry_stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        reasons.append("entry_unavailable")
                        continue
                    if _is_link_or_reparse(candidate, entry_stat):
                        counters.skipped_unsafe += 1
                        continue
                    if stat_module.S_ISDIR(entry_stat.st_mode):
                        counters.directories += 1
                        counters.observe_timestamp(entry_stat.st_mtime)
                        stack.append(candidate)
                    elif stat_module.S_ISREG(entry_stat.st_mode):
                        _observe_file(counters, entry_stat)
                    else:
                        counters.skipped_unsafe += 1
        except OSError:
            reasons.append("directory_unavailable")


def _observe_file(counters: _ScanCounters, item_stat) -> None:
    counters.files += 1
    counters.bytes += max(0, int(item_stat.st_size))
    counters.observe_timestamp(float(item_stat.st_mtime))


def _absolute_lexical(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _is_excluded(path: Path, excluded: tuple[Path, ...]) -> bool:
    return any(path == root or root in path.parents for root in excluded)


def _is_link_or_reparse(path: Path, item_stat) -> bool:
    if stat_module.S_ISLNK(item_stat.st_mode):
        return True
    attributes = int(getattr(item_stat, "st_file_attributes", 0) or 0)
    return bool(attributes & _REPARSE_POINT)


def _inventory_status(
    counters: _ScanCounters,
    reasons: list[str],
) -> InventoryStatus:
    if "cancelled" in reasons:
        return InventoryStatus.CANCELLED
    if reasons:
        return InventoryStatus.INCOMPLETE
    if counters.files == 0 and counters.directories == 0:
        return InventoryStatus.EMPTY
    return InventoryStatus.READY


def _inventory_generation(
    area_id: str,
    counters: _ScanCounters,
    reasons: list[str],
) -> str:
    payload = "|".join(
        (
            area_id,
            str(counters.files),
            str(counters.directories),
            str(counters.bytes),
            str(counters.oldest_timestamp or 0),
            str(counters.newest_timestamp or 0),
            ",".join(sorted(set(reasons))),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _timestamp_iso(value: float | None) -> str:
    if value is None:
        return ""
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
