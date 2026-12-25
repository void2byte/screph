"""Input and Timeline commits share settings history without bypassing owners."""
import pytest

from screph_input import settings as input_owner
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.agent_settings import InputSettingsService
from screen_selector.cv.timeline import settings as timeline_owner
from screen_selector.cv.timeline.agent_settings import TimelineSettingsService
from settings_modules.agent_settings import AgentSettingError
from settings_modules.change_history import SettingsHistory, settings_change, user_settings_change
from settings_modules.history_data import build_settings_history_data_provider
from data_privacy_center.contracts import CleanupCapability, InventoryRequest


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setattr(input_owner, "settings_file_path", lambda: tmp_path / "input.json")
    monkeypatch.setattr(timeline_owner, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    history = SettingsHistory(tmp_path / "settings.history" / "history.sqlite3")
    return history


def _groups(history):
    return history.list_changes()


def test_owner_commits_share_explicit_group_and_record_profile_effects(stores):
    input_service = InputSettingsService(history=stores)
    timeline_service = TimelineSettingsService(history=stores)
    with settings_change("agent", label="Reviewed preferences", history=stores) as operation:
        key = "INPUT_EMULATION.usb_profile"
        input_service.apply({key: "hid_only"}, {key: input_service.read(key)["revision"]})
        key = "timeline_module.implementation"
        timeline_service.apply({key: "legacy"}, {key: timeline_service.read(key)["revision"]})
    groups = _groups(stores)
    assert len(groups) == 1
    group = groups[0]
    assert group["id"] == operation.operation_id
    assert group["actor"] == "agent"
    assert group["persisted"] is True
    changes = {item["key"]: item for item in group["changes"]}
    assert changes["INPUT_EMULATION.hid_interface_number"]["after"] == 1
    assert changes["INPUT_EMULATION.hex_file_path"]["after"].endswith("leonardo_hid_only.ino.hex")
    assert changes["timeline_module.implementation"]["after"] == "legacy"
    assert {item["store_id"] for item in changes.values()} == {"input", "timeline"}


def test_manual_draft_preserves_fresh_hidden_fields_and_records_only_saved_change(stores):
    baseline = timeline_owner.TimelineModuleSettings()
    timeline_owner.update_timeline_settings(lambda current: {**current, "show_filmstrip": False}, history=stores)
    with user_settings_change("Timeline settings", history=stores):
        saved = timeline_owner.save_timeline_settings_draft("legacy", baseline, history=stores)
    assert saved.show_filmstrip is False
    groups = _groups(stores)
    manual = next(group for group in groups if group["actor"] == "user")
    assert [item["key"] for item in manual["changes"]] == ["timeline_module.implementation"]
    with user_settings_change("No change", history=stores):
        timeline_owner.save_timeline_settings(saved, history=stores)
    assert len(_groups(stores)) == len(groups)


def test_stale_agent_revision_never_creates_persisted_history(stores):
    service = InputSettingsService(history=stores)
    key = "INPUT_EMULATION.typing_speed"
    revision = service.read(key)["revision"]
    with user_settings_change("Input settings", history=stores):
        input_owner.update_input_emulation_settings(lambda values: {**values, "typing_speed": 1.25}, history=stores)
    groups = _groups(stores)
    with settings_change("agent", history=stores), pytest.raises(AgentSettingError, match="revision_stale"):
        service.apply({key: 1.5}, {key: revision})
    assert _groups(stores) == groups


def test_owner_write_failure_does_not_claim_persistence(stores, monkeypatch):
    def fail_replace(*_args):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(timeline_owner.os, "replace", fail_replace)
    with user_settings_change("Timeline settings", history=stores), pytest.raises(timeline_owner.TimelineSettingsError):
        timeline_owner.save_timeline_settings(timeline_owner.TimelineModuleSettings(implementation="legacy"), history=stores)
    assert not timeline_owner.timeline_settings_path().exists()
    assert all(group["persisted"] is not True for group in _groups(stores))


def test_privacy_inventory_does_not_create_history_or_read_values(tmp_path):
    root = tmp_path / "settings.history"
    provider = build_settings_history_data_provider(history_root=root)
    descriptor, = provider.descriptors()
    assert descriptor.area_id == "settings.history"
    assert descriptor.cleanup_capability is CleanupCapability.INVENTORY_ONLY
    inventory, = provider.inventory(InventoryRequest())
    assert inventory.file_count == 0
    assert not root.exists()


def test_default_privacy_inventory_resolves_history_without_initializing_database(tmp_path, monkeypatch):
    import settings_modules.change_history as history_owner

    path = tmp_path / "settings.history" / "history.sqlite3"
    monkeypatch.setattr(history_owner, "default_settings_history_path", lambda: path)
    provider = build_settings_history_data_provider()
    provider.inventory(InventoryRequest())
    assert not path.parent.exists()


def test_unknown_secret_fields_never_enter_input_history(stores):
    values = input_owner.default_input_emulation_settings()
    values.update(typing_speed=1.25, api_key="private-test-value", generated={"value": 42})
    with user_settings_change("Input settings", history=stores):
        input_owner.save_input_emulation_settings(values, history=stores)
    changes = _groups(stores)[0]["changes"]
    assert [item["key"] for item in changes] == ["INPUT_EMULATION.typing_speed"]
    assert "private-test-value" not in str(changes)
