"""Private plugin preferences are metadata-only, finite and never center-cleaned."""
from __future__ import annotations

from itertools import count
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

import pytest

from application_plugins import privacy
from application_plugins.preferences_port import PluginPreferencesPort, get_plugin_preferences_path
from data_privacy_center.contracts import (
    CleanupAction, CleanupCapability, DataClass, DataScope, InventoryRequest,
    InventoryStatus, RetentionPolicy,
)
from data_privacy_center.registry import DataProviderRegistry
from data_privacy_center.service import DataPrivacyService
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface


@pytest.fixture
def store_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    return get_plugin_preferences_path()


def _forbid(*args, **kwargs):
    raise AssertionError("Inventory must not read contents, discover plugins or enumerate directories")


def test_absent_preferences_inventory_is_passive_and_uses_the_port_path(store_path, monkeypatch):
    provider = privacy.build_plugin_preferences_data_provider()
    port = PluginPreferencesPort("test.passive", lambda: None)
    assert port._path == store_path
    assert not store_path.parent.parent.exists()
    monkeypatch.setattr(sqlite3, "connect", _forbid)
    monkeypatch.setattr(PluginPreferencesPort, "snapshot", _forbid)
    monkeypatch.setattr(PluginPreferencesPort, "replace", _forbid)
    monkeypatch.setattr("os.scandir", _forbid)
    assert provider.inventory(InventoryRequest())[0].status is InventoryStatus.EMPTY
    assert not store_path.parent.parent.exists()
    assert provider.inventory(InventoryRequest(area_ids=("unrelated.area",))) == ()


def test_inventory_counts_only_database_and_finite_sidecars_without_content_reads(store_path, monkeypatch):
    store_path.parent.mkdir(parents=True)
    owned = [store_path.with_name(store_path.name + suffix) for suffix in ("", "-journal", "-wal", "-shm")]
    # A corrupt database is still authoritative user data, not an inventory error.
    for index, path in enumerate(owned, 1):
        path.write_bytes(b"private non-SQLite payload" * index)
    (store_path.parent / "unrelated-secret.json").write_bytes(b"x" * 10000)
    (store_path.parent / (store_path.name + ".backup")).write_bytes(b"x" * 10000)
    plugins = store_path.parent.parent / "plugins" / "private-plugin"
    plugins.mkdir(parents=True)
    (plugins / "__init__.py").write_text("raise AssertionError('must never execute')", encoding="utf-8")
    expected = sum(path.stat().st_size for path in owned)
    provider = privacy.build_plugin_preferences_data_provider()
    monkeypatch.setattr(sqlite3, "connect", _forbid)
    monkeypatch.setattr(Path, "read_bytes", _forbid)
    monkeypatch.setattr(Path, "read_text", _forbid)
    monkeypatch.setattr("os.scandir", _forbid)
    snapshot = provider.inventory(InventoryRequest())[0]
    assert snapshot.status is InventoryStatus.READY
    assert snapshot.file_count == 4 and snapshot.directory_count == 0 and snapshot.byte_count == expected
    assert str(store_path) not in str(snapshot.to_dict())
    assert "private" not in str(snapshot.to_dict())


def test_exclusively_locked_database_requires_no_sqlite_access(store_path, monkeypatch):
    PluginPreferencesPort("test.locked", lambda: None).replace({"secret": "private"}, expected_revision=0)
    connection = sqlite3.connect(store_path)
    try:
        connection.execute("BEGIN EXCLUSIVE")
        expected = store_path.stat().st_size
        monkeypatch.setattr(sqlite3, "connect", _forbid)
        snapshot = privacy.build_plugin_preferences_data_provider().inventory(InventoryRequest())[0]
        assert snapshot.status is InventoryStatus.READY
        assert snapshot.file_count == 1 and snapshot.byte_count == expected
    finally:
        connection.close()


def test_inventory_cannot_grant_cleanup_or_describe_values(store_path):
    provider = privacy.build_plugin_preferences_data_provider()
    descriptor, = provider.descriptors()
    assert descriptor.data_class is DataClass.USER_OWNED_SOURCE and descriptor.scope is DataScope.GLOBAL
    assert descriptor.cleanup_capability is CleanupCapability.INVENTORY_ONLY
    assert descriptor.authoritative and not descriptor.rebuildable and descriptor.sensitivity == "sensitive"
    registry = DataProviderRegistry()
    registry.register(provider)
    assert registry.cleanup_provider(provider.area_id) is None
    service = DataPrivacyService(registry)
    policy = RetentionPolicy(policy_id="test.plugin.delete", area_id=provider.area_id,
                             action=CleanupAction.DELETE, max_items=0, grace_period_hours=0)
    with pytest.raises(ValueError, match="does not support cleanup"):
        service.preview_cleanup(provider.area_id, policy)
    assert not store_path.exists()


@pytest.mark.parametrize("kind,reason", [("directory", "unsupported_root_type"),
                                        ("reparse", "unsafe_root"), ("unreadable", "root_unavailable")])
def test_unexpected_store_paths_remain_incomplete_and_never_traversed(store_path, monkeypatch, kind, reason):
    store_path.parent.mkdir(parents=True)
    if kind == "directory":
        store_path.mkdir()
        (store_path / "unrelated-sensitive-file").write_bytes(b"private")
    else:
        store_path.write_bytes(b"private")
    original_lstat = Path.lstat

    def lstat(path, *args, **kwargs):
        if path == store_path and kind == "reparse":
            return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
        if path == store_path and kind == "unreadable":
            raise PermissionError("private pathname must not enter output")
        return original_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr("os.scandir", _forbid)
    snapshot = privacy.build_plugin_preferences_data_provider().inventory(InventoryRequest())[0]
    assert snapshot.status is InventoryStatus.INCOMPLETE and reason in snapshot.incomplete_reasons
    assert snapshot.file_count == snapshot.directory_count == snapshot.byte_count == 0
    if kind != "unreadable":
        assert snapshot.skipped_unsafe_count == 1


def test_local_state_reparse_stops_at_runtime_boundary_without_inspecting_store(store_path, monkeypatch):
    store_path.parent.mkdir(parents=True)
    original_lstat = Path.lstat
    inspected = []

    def lstat(path, *args, **kwargs):
        inspected.append(path)
        if path == store_path.parent:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        return original_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    snapshot = privacy.build_plugin_preferences_data_provider().inventory(InventoryRequest())[0]
    assert snapshot.status is InventoryStatus.INCOMPLETE
    assert "unsafe_root" in snapshot.incomplete_reasons
    assert inspected == [store_path.parent.parent, store_path.parent]


def test_inventory_preserves_cancellation_and_preflight_metadata_budgets(store_path, monkeypatch):
    store_path.parent.mkdir(parents=True)
    store_path.write_bytes(b"private")
    provider = privacy.build_plugin_preferences_data_provider()
    cancelled = provider.inventory(InventoryRequest(is_cancelled=lambda: True))[0]
    assert cancelled.status is InventoryStatus.CANCELLED and "cancelled" in cancelled.incomplete_reasons
    limited = provider.inventory(InventoryRequest(max_entries=1))[0]
    assert limited.status is InventoryStatus.INCOMPLETE and "entry_limit" in limited.incomplete_reasons
    assert limited.file_count == 0
    clock = count(0, .03)
    monkeypatch.setattr(privacy, "perf_counter", lambda: next(clock))
    expired = provider.inventory(InventoryRequest(max_seconds=.05))[0]
    assert expired.status is InventoryStatus.INCOMPLETE and "time_limit" in expired.incomplete_reasons
    assert "cancelled" not in expired.incomplete_reasons


def test_default_composition_registers_owner_without_creating_preferences(store_path, monkeypatch):
    from data_privacy_center.composition import build_default_data_privacy_service

    monkeypatch.setattr(sqlite3, "connect", _forbid)
    service = build_default_data_privacy_service()
    descriptor = service.registry.descriptor(privacy.PluginPreferencesDataProvider.area_id)
    assert descriptor.owner_id == privacy.PluginPreferencesDataProvider.provider_id
    provider, = [provider for provider in service.registry.providers() if provider.provider_id == descriptor.owner_id]
    assert provider.inventory(InventoryRequest())[0].status is InventoryStatus.EMPTY
    assert not store_path.exists()


def test_store_replaced_by_directory_after_preflight_is_never_enumerated(store_path, monkeypatch):
    store_path.parent.mkdir(parents=True)
    store_path.write_bytes(b"private database")
    provider = privacy.build_plugin_preferences_data_provider()
    inventory = FilesystemInventoryProvider.inventory

    def replace_before_scan(scanner, request):
        assert scanner._surfaces[0].regular_files_only
        store_path.unlink()
        store_path.mkdir()
        (store_path / "unrelated-sensitive-data").write_bytes(b"must not be counted")
        monkeypatch.setattr("os.scandir", _forbid)
        return inventory(scanner, request)

    monkeypatch.setattr(FilesystemInventoryProvider, "inventory", replace_before_scan)
    snapshot = provider.inventory(InventoryRequest())[0]
    assert snapshot.status is InventoryStatus.INCOMPLETE
    assert "unsupported_root_type" in snapshot.incomplete_reasons
    assert snapshot.file_count == snapshot.directory_count == snapshot.byte_count == 0
    assert snapshot.skipped_unsafe_count == 1


@pytest.mark.parametrize("files_only", [False, True], ids=["default-directory-root", "regular-files-only"])
def test_shared_scanner_file_only_surface_preserves_default_directory_semantics(store_path, monkeypatch, files_only):
    root = store_path.parent
    (root / "nested").mkdir(parents=True)
    (root / "nested" / "payload").write_bytes(b"private")
    descriptor, = privacy.build_plugin_preferences_data_provider().descriptors()
    provider = FilesystemInventoryProvider(descriptor.owner_id, (FilesystemSurface(
        descriptor, (lambda: root,), regular_files_only=files_only),))
    if files_only:
        monkeypatch.setattr("os.scandir", _forbid)
    snapshot = provider.inventory(InventoryRequest())[0]
    if files_only:
        assert snapshot.status is InventoryStatus.INCOMPLETE
        assert "unsupported_root_type" in snapshot.incomplete_reasons
        assert snapshot.file_count == snapshot.directory_count == snapshot.byte_count == 0
    else:
        assert snapshot.status is InventoryStatus.READY
        assert snapshot.file_count == snapshot.directory_count == 1 and snapshot.byte_count == 7
