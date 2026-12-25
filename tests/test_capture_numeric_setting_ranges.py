"""Capture editors preserve valid settings when another preference is edited."""

import pytest

from screen_selector.capture.domain import capture_settings as owner_module
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
from screen_selector.capture.settings_schema import iter_capture_specs
from screen_selector.capture.ui.capture_source_panel import CaptureSourcePanel
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    from screen_selector.cv.timeline import settings as timeline

    monkeypatch.setattr(
        owner_module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts)
    )
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    return SettingsManager(str(tmp_path / "settings.json"))


@pytest.mark.parametrize("native_ceiling", [False, True])
def test_editor_unrelated_edit_preserves_valid_large_capture_preferences(qtbot, manager, native_ceiling):
    values = {
        "capture.source.camera_index": 17,
        "capture.image_series.max_frames": 1_000_001,
        "capture.user_actions.poll_interval_ms": 10_001,
        "capture.action_sequence.capture_after_delay_ms": 10_001,
        "capture.action_sequence.capture_state_change_delay_ms": 30_001,
        "capture.action_sequence.max_frames_per_action": 21,
        "capture.action_sequence.min_ms_between_action_frames": 10_001,
        "capture.action_sequence.ring_buffer_interval_ms": 5_001,
        "capture.action_sequence.ring_buffer_max_age_ms": 30_001,
        "capture.action_sequence.mouse_click_max_duration_ms": 10_001,
        "capture.action_sequence.key_click_max_duration_ms": 10_001,
    }
    if native_ceiling:
        values = dict.fromkeys(values, 2**31 - 1)
    specs = {spec.key: spec for spec in iter_capture_specs()}
    for key, value in values.items():
        assert specs[key].validate(value) == value
        assert manager.set_setting(key, value)

    owner = CaptureSettings(settings_manager=manager)
    editor = CaptureSettingsEditorWidget(owner, settings_manager=manager)
    qtbot.addWidget(editor)
    emitted = []
    editor.settings_changed.connect(emitted.append)

    # Loading the editor and applying a different setting used to overwrite
    # every large stored value with the corresponding widget's smaller cap.
    editor.loop_playback_chk.setChecked(not editor.loop_playback_chk.isChecked())
    editor.apply_settings()

    assert len(emitted) == 1
    assert emitted[0]["source"]["camera_index"] == values["capture.source.camera_index"]
    assert emitted[0]["image_series"]["max_frames"] == values["capture.image_series.max_frames"]
    for key, value in values.items():
        group, name = key.rsplit(".", 1)
        if group in {"capture.action_sequence", "capture.user_actions"}:
            assert emitted[0][group.removeprefix("capture.")][name] == value
        assert manager.get_setting(key) == value

    reloaded = SettingsManager(manager.settings_path)
    for key, value in values.items():
        assert reloaded.get_setting(key) == value


def test_source_panel_load_then_camera_edit_preserves_large_index(qtbot, manager):
    assert manager.set_setting("capture.source.camera_index", 17)
    owner = CaptureSettings(settings_manager=manager)
    panel = CaptureSourcePanel(settings_manager=manager)
    qtbot.addWidget(panel)
    changes = []
    panel.camera_index_changed.connect(changes.append)
    panel.camera_index_changed.connect(lambda value: owner.update_source_settings(camera_index=value))

    panel.set_camera_index(owner.source_settings.camera_index)
    panel.set_backend("dshow")
    assert panel.camera_index_spin.value() == 17
    assert changes == []
    panel.camera_index_spin.stepUp()
    assert changes == [18]
    assert owner.source_settings.camera_index == 18
    assert manager.get_setting("capture.source.camera_index") == 18
