from pathlib import Path

from settings_modules.applicators import (
    FileSettingsApplicator,
    HotkeySettingsApplicator,
    NotificationSettingsApplicator,
    SelectorSettingsApplicator,
    VoiceSettingsApplicator,
)
from settings_core.issues import get_settings_issue_reporter


class DummySettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)


class BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


class DummyCanvasView:
    def __init__(self):
        self.selection_style = None

    def set_selection_style(self, style):
        self.selection_style = style


class DummyElementSelector:
    def __init__(self):
        self.canvas_view = DummyCanvasView()


def test_basic_namespace_applicators_build_payloads():
    settings = DummySettingsManager(
        {
            "hotkeys.start_selection": "Ctrl+Shift+S",
            "notifications.show_on_save": False,
            "voice_recognition.recognizer_type": "openai",
            "voice_recognition.openai.max_duration": 180,
            "voice_annotation.audio_quality": "high",
        }
    )

    assert HotkeySettingsApplicator(settings).payload()["start_selection"] == (
        "Ctrl+Shift+S"
    )
    notification_payload = NotificationSettingsApplicator(settings).payload()
    assert notification_payload["show_on_save"] is False
    assert "sound_enabled" not in notification_payload

    voice_payload = VoiceSettingsApplicator(settings).payload()
    assert voice_payload["max_duration"] == 180
    assert voice_payload["audio_quality"] == "high"


def test_selector_settings_applicator_builds_style_and_applies_canvas():
    settings = DummySettingsManager(
        {
            "selection.style.default_color": "#123456",
            "selection.style.selected_width": 4.0,
        }
    )
    selector_settings = SelectorSettingsApplicator(settings)
    element_selector = DummyElementSelector()

    payload = selector_settings.element_selector_payload()
    assert "magnifier" not in payload
    assert payload["selection"]["min_width"] == 10

    style = selector_settings.selection_style()
    assert style.default_color == "#123456"
    assert style.selected_width == 4.0

    selector_settings.apply_canvas_style(element_selector)
    assert element_selector.canvas_view.selection_style.default_color == "#123456"


def test_file_settings_applicator_builds_stable_file_name_and_png_options():
    settings = DummySettingsManager(
        {
            "files.add_timestamp": False,
            "files.create_subdirs_by_date": False,
            "files.image_format": "webp",
            "files.png_compression": 9,
        }
    )
    applicator = FileSettingsApplicator(settings)

    assert applicator.build_file_name("capture") == "capture.webp"
    assert applicator.build_file_name("capture", extension="png") == "capture.png"
    assert applicator.image_save_options() == {
        "format": "png",
        "png_compression": 9,
    }


def test_namespace_applicators_report_read_error_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    payload = HotkeySettingsApplicator(BrokenSettingsManager()).payload()

    assert payload["start_selection"] == "Ctrl+Alt+S"
    assert any(
        issue.key == "hotkeys.start_selection"
        and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )


def test_namespace_applicators_use_shared_settings_access_boundary():
    paths = [
        Path("settings_modules/applicators/files.py"),
        Path("settings_modules/applicators/hotkeys.py"),
        Path("settings_modules/applicators/notifications.py"),
        Path("settings_modules/applicators/selector.py"),
        Path("settings_modules/applicators/voice.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source
