"""The common settings tools retain the input library's local store authority."""
import pytest

from screph_input import settings
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.agent_settings import InputSettingsService, PREFIX
from settings_modules.agent_settings import AgentSettingError
from settings_modules.application_settings import ApplicationSettingsService
from tests.test_agent_application_tools import Settings


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    path = tmp_path / "input.json"
    monkeypatch.setattr(settings, "settings_file_path", lambda: path)
    settings.save_input_emulation_settings(settings.default_input_emulation_settings())
    return path


def test_input_settings_share_catalog_but_use_local_persistence(local_store):
    manager = Settings()
    service = ApplicationSettingsService(manager, manager._settings_registry)
    catalog = service.catalog(owner="input_emulation", limit=100)
    assert len(catalog["settings"]) > 15
    specs = {item["key"]: item for item in catalog["settings"]}
    assert set(specs[PREFIX + "connection_mode"]["choices"]) == set(settings.INPUT_CONNECTION_MODES)
    assert specs[PREFIX + "baud_rate"]["choices"] == [115200]
    key = PREFIX + "typing_speed"
    read = service.read(key)
    before = local_store.read_bytes()
    patch, revisions = {key: 1.5}, {key: read["revision"]}
    service.prepare(patch, revisions)
    assert local_store.read_bytes() == before
    receipt = service.apply(patch, revisions)
    assert receipt["persisted"]
    assert receipt["apply_boundaries"][key] == "next_input_operation"
    assert settings.load_input_emulation_settings(allow_missing=False)["typing_speed"] == 1.5
    assert "INPUT_EMULATION" not in manager.settings


def test_input_revision_covers_other_fields_and_usb_profile_effects(local_store):
    service = InputSettingsService()
    key = PREFIX + "usb_profile"
    read = service.read(key)
    before, after = service.prepare({key: "hid_only"}, {key: read["revision"]})
    assert after[PREFIX + "hid_interface_number"] == 1
    assert after[PREFIX + "hex_file_path"].endswith("leonardo_hid_only.ino.hex")
    settings.update_input_emulation_settings(lambda current: {**current, "typing_speed": 1.25})
    persisted = local_store.read_bytes()
    with pytest.raises(AgentSettingError, match="revision_stale"):
        service.apply({key: "hid_only"}, {key: read["revision"]})
    assert local_store.read_bytes() == persisted
    current = service.read(key)
    receipt = service.apply({key: "hid_only"}, {key: current["revision"]})
    assert receipt["after"] == after
    assert settings.load_input_emulation_settings(allow_missing=False)["typing_speed"] == 1.25


def test_invalid_or_mixed_store_patch_never_partially_writes(local_store):
    manager = Settings()
    service = ApplicationSettingsService(manager, manager._settings_registry)
    key = PREFIX + "connection_mode"
    revisions = {key: service.read(key)["revision"], "ui.scale": service.read("ui.scale")["revision"]}
    original = local_store.read_bytes()
    with pytest.raises(AgentSettingError, match="patch_multiple_stores"):
        service.apply({key: "serial", "ui.scale": 125}, revisions)
    with pytest.raises(AgentSettingError, match="value_invalid"):
        service.apply({key: "unknown"}, {key: revisions[key]})
    assert local_store.read_bytes() == original
    assert manager.get_setting("ui.scale") == 100


def test_input_owner_lock_prevents_interleaved_writer(local_store):
    from project_core.locking import AdvisoryFileLock
    original = local_store.read_bytes()
    with AdvisoryFileLock(local_store.with_suffix(".json.lock")):
        with pytest.raises(settings.InputEmulationSettingsError, match="busy or unavailable"):
            settings.save_input_emulation_settings({**settings.default_input_emulation_settings(), "typing_speed": 1.5})
    assert local_store.read_bytes() == original
