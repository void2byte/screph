from voice_control.ui.settings_tab_models import (
    VoiceMainSettingsService,
    VoiceRecognizerSelectionViewModel,
    VoiceRecognizerSettingsTabService,
)


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.updated_payloads = []

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True

    def update_settings(self, payload):
        self.updated_payloads.append(payload)
        return True


def test_voice_recognizer_selection_view_model_loads_supported_type():
    manager = _FakeSettingsManager(
        {"voice_recognition.recognizer_type": "google"}
    )

    view_model = VoiceRecognizerSelectionViewModel.load(
        manager,
        available_types=("yandex", "vosk", "google", "openai"),
    )

    assert view_model.recognizer_type == "google"
    assert view_model.notice_message is None


def test_voice_recognizer_selection_view_model_reports_legacy_google_web():
    manager = _FakeSettingsManager(
        {"voice_recognition.recognizer_type": "google_web"}
    )

    view_model = VoiceRecognizerSelectionViewModel.load(
        manager,
        available_types=("yandex", "vosk", "google", "openai"),
    )

    assert view_model.recognizer_type == "vosk"
    assert "не поддерживается" in str(view_model.notice_message)


def test_voice_recognizer_settings_tab_service_saves_with_widget_specific_method():
    manager = _FakeSettingsManager()
    calls = []

    class _Widget:
        def save_specific_settings(self, settings_manager):
            calls.append(settings_manager)

    service = VoiceRecognizerSettingsTabService(manager)
    service.save_active_widget_settings("openai", _Widget())

    assert manager.values["voice_recognition.recognizer_type"] == "openai"
    assert calls == [manager]


def test_voice_recognizer_settings_tab_service_has_no_persistent_capture_api():
    manager = _FakeSettingsManager()
    service = VoiceRecognizerSettingsTabService(manager)

    assert not hasattr(service, "load_keep_microphone_warm")
    assert not hasattr(service, "persist_keep_microphone_warm")


def test_voice_recognizer_settings_tab_service_passes_manager_to_widget_saver():
    manager = _FakeSettingsManager()
    calls = []

    class _Widget:
        def save_specific_settings(self, settings_manager):
            calls.append(settings_manager)

    service = VoiceRecognizerSettingsTabService(manager)
    service.save_active_widget_settings("yandex", _Widget())

    assert manager.values["voice_recognition.recognizer_type"] == "yandex"
    assert calls == [manager]


def test_voice_recognizer_settings_tab_service_requires_typed_save_hook():
    manager = _FakeSettingsManager()

    class _Widget:
        def get_settings(self):
            return {"language": "ru"}

    service = VoiceRecognizerSettingsTabService(manager)
    try:
        service.save_active_widget_settings("google", _Widget())
    except TypeError as exc:
        assert "save_specific_settings" in str(exc)
    else:
        raise AssertionError("save_specific_settings hook should be required")


def test_voice_recognizer_settings_tab_service_loads_widget_settings():
    manager = _FakeSettingsManager(
        {"voice_recognition.vosk": {"language": "de"}}
    )
    calls = []

    class _LoaderWidget:
        def load_specific_settings(self, settings_manager):
            calls.append(("load", settings_manager))

    service = VoiceRecognizerSettingsTabService(manager)
    service.load_widget_settings("openai", _LoaderWidget())

    assert calls == [("load", manager)]


def test_voice_recognizer_settings_tab_service_requires_typed_load_hook():
    manager = _FakeSettingsManager()

    class _Widget:
        def set_settings(self, payload):
            del payload

    service = VoiceRecognizerSettingsTabService(manager)
    try:
        service.load_widget_settings("vosk", _Widget())
    except TypeError as exc:
        assert "load_specific_settings" in str(exc)
    else:
        raise AssertionError("load_specific_settings hook should be required")


def test_voice_main_settings_service_updates_backend_payload():
    manager = _FakeSettingsManager()

    service = VoiceMainSettingsService(manager)
    result = service.apply({"main": {"recognition_mode": 2}})

    assert result is True
    assert manager.updated_payloads == [{"main": {"recognition_mode": 2}}]
