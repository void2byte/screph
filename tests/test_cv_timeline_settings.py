import json

from screen_selector.cv.timeline.settings import (
    TimelineModuleSettings,
    load_timeline_settings,
    save_timeline_settings,
    settings_from_mapping,
)
from screen_selector.cv.timeline.bridges.settings_bridge import SettingsBridge
from screen_selector.cv.timeline.integration.toggle_resolver import (
    resolve_timeline_implementation,
)


def test_settings_from_mapping_ignores_dead_legacy_keys():
    settings = settings_from_mapping(
        {
            "implementation": "advanced",
            "advanced_enabled": True,
            "selection_region_backend": "totally-removed-backend",
            "fallback_to_legacy_on_error": False,
        }
    )

    assert settings == TimelineModuleSettings(implementation="advanced")
    assert not hasattr(settings, "advanced_enabled")
    assert not hasattr(settings, "fallback_to_legacy_on_error")


def test_default_timeline_settings_use_advanced_timeline():
    settings = TimelineModuleSettings()

    assert settings.normalized_implementation() == "advanced"
    assert resolve_timeline_implementation(settings) == "advanced"


def test_settings_from_mapping_resets_old_opt_in_default_to_advanced():
    settings = settings_from_mapping(
        {
            "implementation": "legacy",
            "advanced_enabled": False,
        }
    )

    assert settings.normalized_implementation() == "advanced"


def test_settings_from_mapping_keeps_new_explicit_legacy_selection():
    settings = settings_from_mapping({"implementation": "legacy"})

    assert settings.normalized_implementation() == "legacy"
    assert resolve_timeline_implementation(settings) == "legacy"


def test_settings_from_mapping_defaults_unknown_implementation_to_advanced():
    settings = settings_from_mapping({"implementation": "unknown"})

    assert settings.normalized_implementation() == "advanced"


def test_save_timeline_settings_does_not_persist_removed_legacy_fields(tmp_path):
    target = tmp_path / "timeline_settings.json"

    save_timeline_settings(
        TimelineModuleSettings(implementation="advanced"),
        path=target,
    )

    payload = json.loads(target.read_text(encoding="utf-8"))

    assert "selection_region_backend" not in payload
    assert "fallback_to_legacy_on_error" not in payload
    assert "advanced_enabled" not in payload
    assert payload["implementation"] == "advanced"


def test_load_timeline_settings_tolerates_removed_legacy_keys(tmp_path):
    target = tmp_path / "timeline_settings.json"
    target.write_text(
        json.dumps(
            {
                "implementation": "advanced",
                "advanced_enabled": True,
                "selection_region_backend": "pyqtgraph",
                "fallback_to_legacy_on_error": True,
                "zoom_step": 1.2,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    settings = load_timeline_settings(target)

    assert settings.implementation == "advanced"
    assert settings.zoom_step == 1.2
    assert not hasattr(settings, "advanced_enabled")
    assert not hasattr(settings, "fallback_to_legacy_on_error")


def test_settings_bridge_merges_partial_provider_settings(monkeypatch):
    import screen_selector.cv.timeline.bridges.settings_bridge as bridge_module

    monkeypatch.setattr(
        bridge_module,
        "load_timeline_settings",
        lambda: TimelineModuleSettings(
            implementation="legacy",
            show_filmstrip=False,
        ),
    )

    settings = SettingsBridge({"show_action_track": False}).resolve_settings()

    assert settings.normalized_implementation() == "legacy"
    assert settings.show_filmstrip is False
    assert settings.show_action_track is False
