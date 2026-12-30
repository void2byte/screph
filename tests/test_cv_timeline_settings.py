import json

import pytest

from screen_selector.cv.timeline.settings import (
    TimelineModuleSettings,
    TimelineSettingsError,
    load_timeline_settings,
    save_timeline_settings,
    settings_from_mapping,
)
from screen_selector.cv.timeline.bridges.settings_bridge import SettingsBridge


def test_settings_from_mapping_ignores_dead_legacy_keys():
    settings = settings_from_mapping(
        {
            "implementation": "advanced",
            "selection_region_backend": "totally-removed-backend",
            "fallback_to_legacy_on_error": False,
        }
    )

    assert settings == TimelineModuleSettings(implementation="advanced")
    assert not hasattr(settings, "fallback_to_legacy_on_error")


def test_default_timeline_settings_use_advanced_timeline():
    settings = TimelineModuleSettings()

    assert settings.normalized_implementation() == "advanced"


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("implementation", ["legacy", "advanced", None])
def test_removed_flag_cannot_change_timeline_implementation(implementation, flag):
    data = {"implementation": implementation} if implementation else {}
    settings = settings_from_mapping({**data, "advanced_enabled": flag})

    assert settings.implementation == (implementation or "advanced")
    assert settings == settings_from_mapping(data)
    assert "advanced_enabled" not in settings.to_dict()


def test_settings_from_mapping_defaults_unknown_implementation_to_advanced():
    settings = settings_from_mapping({"implementation": "unknown"})

    assert settings.normalized_implementation() == "advanced"


@pytest.mark.parametrize("implementation", ["legacy", "advanced"])
def test_save_timeline_settings_persists_only_current_fields(tmp_path, implementation):
    target = tmp_path / "timeline_settings.json"

    save_timeline_settings(
        TimelineModuleSettings(implementation=implementation),
        path=target,
    )

    payload = json.loads(target.read_text(encoding="utf-8"))

    assert "selection_region_backend" not in payload
    assert "fallback_to_legacy_on_error" not in payload
    assert "advanced_enabled" not in payload
    assert payload["implementation"] == implementation
    assert load_timeline_settings(target).implementation == implementation


def test_reading_retired_fields_preserves_choice_and_does_not_authorize_overwrite(tmp_path):
    target = tmp_path / "timeline_settings.json"
    target.write_text(
        json.dumps(
            {
                "implementation": "legacy",
                "advanced_enabled": False,
                "zoom_step": 1.2,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    original = target.read_bytes()
    settings = load_timeline_settings(target)

    assert settings.implementation == "legacy"
    assert settings.zoom_step == 1.2
    assert not hasattr(settings, "advanced_enabled")
    assert target.read_bytes() == original
    with pytest.raises(TimelineSettingsError, match="invalid_fields"):
        save_timeline_settings(settings, path=target)
    assert target.read_bytes() == original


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

    settings = SettingsBridge(
        {"show_action_track": False, "advanced_enabled": False}
    ).resolve_settings()

    assert settings.normalized_implementation() == "legacy"
    assert settings.show_filmstrip is False
    assert settings.show_action_track is False
