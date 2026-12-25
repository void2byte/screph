"""Camera temporary data stays inventoried and outside center cleanup authority."""
from data_privacy_center.contracts import CleanupCapability, InventoryRequest, InventoryStatus
from data_privacy_center.registry import DataProviderRegistry
from camera_calibration.privacy import CameraCalibrationDataProvider, PREFIXES


def test_camera_inventory_only_counts_owner_prefixes_without_reading_content(tmp_path, monkeypatch):
    for prefix in PREFIXES:
        directory = tmp_path / (prefix + "owned")
        directory.mkdir()
        (directory / "payload").write_bytes(b"1234")
    unrelated = tmp_path / "another-app"
    unrelated.mkdir(); (unrelated / "secret").write_bytes(b"x" * 100)
    provider = CameraCalibrationDataProvider(temp_root=tmp_path)
    registry = DataProviderRegistry(); registry.register(provider)
    assert provider.descriptors()[0].cleanup_capability is CleanupCapability.INVENTORY_ONLY
    # Inventory uses stat/metadata and must never load camera/research payloads.
    monkeypatch.setattr("pathlib.Path.read_bytes", lambda *_: (_ for _ in ()).throw(AssertionError("content read")))
    snapshot = provider.inventory(InventoryRequest())[0]
    assert snapshot.status is InventoryStatus.READY
    assert snapshot.file_count == 3 and snapshot.byte_count == 12
    assert str(tmp_path) not in str(snapshot.to_dict())
    assert (unrelated / "secret").exists()


def test_camera_temp_discovery_reports_cancellation_and_budget_incomplete(tmp_path):
    for index in range(4):
        (tmp_path / f"other-{index}").mkdir()
    provider = CameraCalibrationDataProvider(temp_root=tmp_path)
    cancelled = provider.inventory(InventoryRequest(is_cancelled=lambda: True))[0]
    assert cancelled.status is InventoryStatus.CANCELLED
    limited = provider.inventory(InventoryRequest(max_entries=1))[0]
    assert limited.status is InventoryStatus.INCOMPLETE
    assert "discovery_entry_limit" in limited.incomplete_reasons
    assert provider.inventory(InventoryRequest(area_ids=("another.area",))) == ()
