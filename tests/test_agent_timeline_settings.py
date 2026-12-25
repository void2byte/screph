"""Timeline preferences retain local-store authority and exact Agent CAS."""
from dataclasses import asdict

import pytest

from screen_selector.cv.timeline import settings as owner
from screen_selector.cv.timeline.agent_settings import PREFIX, TimelineSettingsService
from settings_modules.agent_settings import AgentSettingError


@pytest.fixture
def local_store(monkeypatch, tmp_path):
    path = tmp_path / "timeline.json"
    monkeypatch.setattr(owner, "timeline_settings_path", lambda: path)
    return path


def test_full_catalog_defaults_choices_and_preview_without_writes(local_store):
    service = TimelineSettingsService()
    catalog = service.catalog(limit=100)
    assert len(catalog["settings"]) == 21
    assert {entry["key"].removeprefix(PREFIX): entry["value"] for entry in catalog["settings"]} == asdict(owner.TimelineModuleSettings())
    key = PREFIX + "implementation"
    read = service.read(key)
    assert read["choices"] == ["advanced", "legacy"]
    assert service.read(PREFIX + "presentation_mode")["choices"] == ["compact", "on_hover", "expanded"]
    assert service.read(PREFIX + "interaction_tool")["choices"] == ["selection", "navigation"]
    assert read["store"] == "timeline_module"
    service.prepare({key: "legacy"}, {key: read["revision"]})
    assert not local_store.exists()
    receipt = service.apply({key: "legacy"}, {key: read["revision"]})
    assert receipt["persisted"]
    assert owner.load_timeline_settings_strict().implementation == "legacy"


@pytest.mark.parametrize("key,value", [("implementation", "unknown"), ("show_filmstrip", 1),
    ("zoom_step", 1.0), ("zoom_step", True), ("min_zoom", 0.0), ("max_zoom", 0.5),
    ("default_zoom", 40.0), ("max_zoom", float("nan")), ("min_zoom", "0.5")])
def test_invalid_values_are_rejected_without_clamping_or_store_write(local_store, key, value):
    service = TimelineSettingsService()
    name = PREFIX + key
    with pytest.raises(AgentSettingError):
        service.apply({name: value}, {name: service.read(name)["revision"]})
    assert not local_store.exists()


def test_whole_snapshot_cas_and_atomic_crossfield_patch(local_store):
    service = TimelineSettingsService()
    key = PREFIX + "implementation"
    stale = service.read(key)["revision"]
    owner.update_timeline_settings(lambda values: {**values, "show_action_track": False})
    before = local_store.read_bytes()
    with pytest.raises(AgentSettingError, match="revision_stale"):
        service.apply({key: "legacy"}, {key: stale})
    assert local_store.read_bytes() == before
    patch = {PREFIX + "min_zoom": 2.0, PREFIX + "default_zoom": 2.0, PREFIX + "max_zoom": 3.0}
    revisions = {name: service.read(name)["revision"] for name in patch}
    service.prepare(patch, revisions)
    assert local_store.read_bytes() == before
    service.apply(patch, revisions)
    settings = owner.load_timeline_settings_strict()
    assert (settings.min_zoom, settings.default_zoom, settings.max_zoom) == (2.0, 2.0, 3.0)
    assert not settings.show_action_track


def test_revision_includes_current_runtime_location(local_store, monkeypatch, tmp_path):
    service = TimelineSettingsService()
    name = PREFIX + "implementation"
    old = service.read(name)["revision"]
    different = tmp_path / "other.json"
    monkeypatch.setattr(owner, "timeline_settings_path", lambda: different)
    with pytest.raises(AgentSettingError, match="revision_stale"):
        service.apply({name: "legacy"}, {name: old})
    assert not local_store.exists() and not different.exists()


@pytest.mark.parametrize("raw", [b'{bad', b'[]', b'{"min_zoom":20,"max_zoom":2}', b'{"show_filmstrip":"false"}'])
def test_damaged_store_is_not_replaced_by_agent_or_manual_defaults(local_store, raw):
    local_store.write_bytes(raw)
    service = TimelineSettingsService()
    with pytest.raises(AgentSettingError, match="timeline_store_unavailable"):
        service.read(PREFIX + "implementation")
    with pytest.raises(owner.TimelineSettingsError):
        owner.save_timeline_settings_draft("legacy", owner.TimelineModuleSettings())
    assert local_store.read_bytes() == raw
    assert isinstance(owner.load_timeline_settings(local_store), owner.TimelineModuleSettings)


def test_full_save_uses_shared_os_lock_and_atomic_replace(local_store, monkeypatch):
    from project_core.locking import AdvisoryFileLock
    owner.save_timeline_settings(owner.TimelineModuleSettings())
    before = local_store.read_bytes()
    with AdvisoryFileLock(local_store.with_suffix(".json.lock")):
        with pytest.raises(owner.TimelineSettingsError, match="store_busy"):
            owner.save_timeline_settings(owner.TimelineModuleSettings(implementation="legacy"))
    monkeypatch.setattr(owner.os, "replace", lambda *args: (_ for _ in ()).throw(PermissionError("publication denied")))
    with pytest.raises(owner.TimelineSettingsError, match="write_failed"):
        owner.update_timeline_settings(lambda values: {**values, "implementation": "legacy"})
    assert local_store.read_bytes() == before


@pytest.fixture
def capture_editor(local_store, qtbot):
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
    from screen_selector.capture.domain.capture_settings import CaptureSettings
    from tests.test_capture_windows_ui_settings import _MemorySettingsManager
    editor = CaptureSettingsEditorWidget(capture_settings=CaptureSettings(settings_manager=_MemorySettingsManager()))
    qtbot.addWidget(editor)
    return editor


def test_manual_capture_save_preserves_hidden_fields_and_refreshes_baseline_twice(local_store, capture_editor, monkeypatch):
    editor = capture_editor
    owner.update_timeline_settings(lambda values: {**values, "show_filmstrip": False, "default_zoom": 2.0})
    editor.timeline_legacy_chk.setChecked(True)
    refresh = []
    monkeypatch.setattr(editor, "_refresh_runtime_timeline_implementation", lambda: refresh.append(True))
    editor.apply_settings()
    first = editor.timeline_settings
    assert first.implementation == "legacy" and not first.show_filmstrip and first.default_zoom == 2.0
    assert editor.timeline_settings == first
    editor.apply_settings()
    second = editor.timeline_settings
    assert second == first == owner.load_timeline_settings_strict()
    assert refresh == [True, True]


def test_manual_capture_unchanged_checkbox_preserves_external_implementation(local_store, capture_editor):
    editor = capture_editor
    owner.update_timeline_settings(lambda values: {**values, "implementation": "legacy"})
    assert not editor.timeline_legacy_chk.isChecked()
    saved = editor._save_timeline_settings("advanced")
    assert saved.implementation == "legacy" and editor.timeline_legacy_chk.isChecked()
    assert editor._save_timeline_settings("legacy") == saved


def test_manual_capture_same_field_conflict_keeps_disk_and_checkbox(local_store, capture_editor):
    editor = capture_editor
    editor.timeline_legacy_chk.setChecked(True)
    owner.update_timeline_settings(lambda values: {**values, "implementation": "legacy"})
    before = local_store.read_bytes()
    with pytest.raises(RuntimeError):
        editor._save_timeline_settings("legacy")
    assert local_store.read_bytes() == before
    assert editor.timeline_settings.implementation == "advanced"
    assert editor.timeline_legacy_chk.isChecked()
