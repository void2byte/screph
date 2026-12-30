from ui_common.combobox import combo_item_enabled
from ui_common import notifications

import ast
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from PySide6.QtCore import Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from voice_control.ui.settings_tab import SettingsTabRecognizer
from voice_control.ui.settings_tabs.google_settings_tab import GoogleSettingsTab
from voice_control.ui.settings_tabs.openai_settings_tab import OpenAISettingsTab
from voice_control.ui.settings_tabs.vosk_settings_tab import VoskSettingsTab
from voice_control.ui.settings_tabs.yandex_settings_tab import YandexSettingsTab
from voice_control.ui.recognition_tab import RecognitionTab
from voice_control.voice_annotation_view import VoiceAnnotationView


_APP = QApplication.instance() or QApplication([])


def _minimal_voice_runtime(settings_manager):
    from voice_control.session import VOSK_CAPABILITY_DESCRIPTORS

    return SimpleNamespace(
        settings_adapter=settings_manager,
        capability_descriptors=VOSK_CAPABILITY_DESCRIPTORS,
        get_quick_selection_availability=lambda: {
            "vosk": {"available": True},
            "streaming": {"available": True},
        },
    )


class _SignalProbe:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)

    def emit(self, value) -> None:
        for callback in self.callbacks:
            callback(value)


class _VoiceSettingsManager:
    def __init__(self, values=None) -> None:
        self.values = dict(values or {})

    def get_setting(self, key: str, default=None, expected_type=None):
        current = self.values
        for part in key.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    def set_setting(self, key: str, value) -> bool:
        current = self.values
        parts = key.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value
        return True

    def update_settings(self, payload: dict) -> bool:
        _deep_merge(self.values, payload)
        return True


def _deep_merge(target: dict, source: dict) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


class _CapturedLabel:
    def __init__(self) -> None:
        self.text = ""

    def setText(self, value: str) -> None:
        self.text = value


class _FakeSettingsManager:
    def __init__(self) -> None:
        self.values = {}

    def get_setting(self, key: str, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key: str, value) -> bool:
        self.values[key] = value
        return True

    def update_settings(self, payload: dict) -> bool:
        self.values.update(payload)
        return True


def test_settings_tab_recognizer_describes_enabled_openai_runtime():
    label = _CapturedLabel()
    holder = SimpleNamespace(
        recognizer_type_combo=SimpleNamespace(currentData=lambda: "openai"),
        recognizer_description_label=label,
        tr=lambda text: text,
    )

    SettingsTabRecognizer._update_recognizer_description(holder)

    assert "Realtime" in label.text
    assert "transcription" in label.text


def test_settings_tab_recognizer_exposes_truthful_provider_availability():
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())

    provider_ids = [
        tab.recognizer_type_combo.itemData(index)
        for index in range(tab.recognizer_type_combo.count())
    ]
    assert provider_ids == ["vosk", "yandex", "openai", "google", "chatgpt"]
    assert all(
        combo_item_enabled(tab.recognizer_type_combo, index)
        for index in range(tab.recognizer_type_combo.count())
    )
    assert tab.settings_flow_hint_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.recognizer_description_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.apply_hint_label.textFormat() == Qt.TextFormat.PlainText
    assert not hasattr(tab, "apply_button")
    assert "автоматически" in tab.apply_hint_label.text()
    assert not hasattr(tab, "capture_optimization_group")
    assert not hasattr(tab, "keep_microphone_warm_hint")
    if hasattr(tab, "vosk_settings_tab"):
        assert tab.settings_pages["vosk"] is tab.vosk_settings_tab


def test_settings_tab_has_no_persistent_microphone_optimization_control():
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())

    assert not hasattr(tab, "capture_optimization_changed")
    assert not hasattr(tab, "keep_microphone_warm_check")


def test_settings_tab_opens_compact_provider_usage_details(monkeypatch):
    from voice_control.ui.provider_usage import ProviderUsageControl, ProviderUsageDialog

    monkeypatch.setattr(ProviderUsageControl, "_cached_chatgpt_limits", lambda _self: ())
    opened = []
    monkeypatch.setattr(ProviderUsageDialog, "exec", lambda self: opened.append(self))
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())

    assert tab.provider_usage_button.objectName() == "voiceProviderUsageButton"
    tab.provider_usage_button.click()

    assert opened[0].objectName() == "voiceProviderUsageDialog"
    assert "Vosk" in opened[0].windowTitle()


def test_provider_save_reports_flush_failure():
    from voice_control.ui.settings_tab_models import VoiceRecognizerSettingsTabService

    class _SettingsWithFailedFlush(_FakeSettingsManager):
        def flush_pending_save(self):
            return False

    service = VoiceRecognizerSettingsTabService(_SettingsWithFailedFlush())
    widget = SimpleNamespace(save_specific_settings=lambda _settings: True)

    with pytest.raises(RuntimeError, match="flush"):
        service.save_active_widget_settings("vosk", widget)


def test_speech_widget_has_no_persistent_microphone_optimization_hook():
    from voice_control.screph_integration.main_window import SpeechRecognitionWidget

    assert not hasattr(
        SpeechRecognitionWidget,
        "on_capture_optimization_changed",
    )


def test_settings_tab_recognizer_applies_active_vosk_changes_live():
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())

    applied = []
    tab.apply_settings = lambda: applied.append("applied") or True
    tab.vosk_settings_tab.recording_max_duration_spin.setValue(
        tab.vosk_settings_tab.recording_max_duration_spin.value() + 1
    )

    QTest.qWait(tab._LIVE_APPLY_DELAY_MS + 100)

    assert applied == ["applied"]


def test_editable_openai_model_schedules_live_save():
    manager = _VoiceSettingsManager({
        "voice_recognition": {"recognizer_type": "openai"},
    })
    tab = SettingsTabRecognizer(settings_manager=manager)
    applied = []
    tab.apply_settings = lambda: applied.append("applied") or True

    tab.settings_widgets["openai"].model_combo.setEditText("provider/manual-model")
    QTest.qWait(tab._LIVE_APPLY_DELAY_MS + 100)

    assert applied == ["applied"]


def test_settings_tab_lazily_opens_each_cloud_provider_selection(monkeypatch):
    import voice_control.ui.settings_tabs.google_settings_tab as google_settings_module

    validation_warnings = []
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *_args, **_kwargs: validation_warnings.append(True),
    )
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())

    for provider_id in ("yandex", "openai", "google"):
        tab.recognizer_type_combo.setCurrentIndex(
            tab.recognizer_type_combo.findData(provider_id)
        )

        assert tab.recognizer_type_combo.currentData() == provider_id
        assert provider_id in tab.settings_pages
        assert (
            tab.stacked_widget.currentWidget()
            is tab.settings_pages[provider_id]
        )

    QTest.qWait(tab._LIVE_APPLY_DELAY_MS + 100)

    assert validation_warnings == []


def test_vosk_page_is_created_only_when_selected():
    backend = _VoiceSettingsManager({
        "voice_recognition": {"recognizer_type": "google"},
    })
    tab = SettingsTabRecognizer(settings_manager=backend)

    assert "vosk" not in tab.settings_pages
    tab.recognizer_type_combo.setCurrentIndex(
        tab.recognizer_type_combo.findData("vosk")
    )
    assert tab.settings_pages["vosk"] is tab.vosk_settings_tab


def test_cloud_settings_pages_are_statically_discoverable_by_nuitka():
    source_path = (
        Path(__file__).parents[1]
        / "voice_control"
        / "ui"
        / "settings_tab.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported_modules = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert {
        "voice_control.ui.settings_tabs.vosk_settings_tab",
        "voice_control.ui.settings_tabs.yandex_settings_tab",
        "voice_control.ui.settings_tabs.openai_settings_tab",
        "voice_control.ui.settings_tabs.google_settings_tab",
    } <= imported_modules
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "__import__"
        for node in ast.walk(tree)
    )


def test_cv_settings_subtabs_are_statically_discoverable_by_nuitka():
    source_path = Path(__file__).parents[1] / "gui" / "cv_settings_tab.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported_modules = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert {
        "gui.cv_settings_tabs.models_tab",
        "gui.cv_settings_tabs.omniparser_models_tab",
        "gui.cv_settings_tabs.capture_settings_tab",
        "gui.cv_settings_tabs.pipeline_settings_tab",
    } <= imported_modules
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "import_module"
        for node in ast.walk(tree)
    )


def test_each_supported_provider_settings_exposes_batch_and_streaming_modes():
    tabs_and_modes = (
        (VoskSettingsTab(), "vosk_mode_combo", "batch"),
        (YandexSettingsTab(), "yandex_mode_combo", "sdk"),
        (GoogleSettingsTab(), "google_mode_combo", "sdk"),
        (OpenAISettingsTab(), "mode_combo", "batch"),
    )
    try:
        for tab, combo_name, batch_value in tabs_and_modes:
            combo = getattr(tab, combo_name)

            assert combo.isHidden() is False
            assert combo.findData(batch_value) >= 0
            assert combo.findData("streaming") >= 0
            assert combo.itemText(combo.findData(batch_value))
            assert combo.itemText(combo.findData("streaming"))
    finally:
        for tab, _combo_name, _batch_value in tabs_and_modes:
            tab.deleteLater()
        _APP.processEvents()


def test_testing_view_labels_selected_provider_instead_of_vosk():
    holder = SimpleNamespace(tr=lambda text: text)
    option = SimpleNamespace(
        provider_id="google",
        settings_value="streaming",
    )

    text = VoiceAnnotationView._quick_option_text(holder, option)

    assert text == "Google · Live"
    assert "Vosk" not in text


def test_recognition_tab_refreshes_widget_after_provider_change():
    applied = []
    refreshed = []
    holder = SimpleNamespace(
        session_runtime=object(),
        recognizer=object(),
        voice_widget=SimpleNamespace(
            apply_recognition_settings=lambda value: applied.append(value)
        ),
        _refresh_selected_provider_label=lambda: refreshed.append(True),
    )

    RecognitionTab.set_recognizer(holder, None)

    assert holder.recognizer is None
    assert applied == [None]
    assert refreshed == [True]


def test_testing_tab_shows_selected_openai_provider():
    label = _CapturedLabel()
    holder = SimpleNamespace(
        settings_manager=_VoiceSettingsManager(
            {
                "voice_recognition": {
                    "recognizer_type": "openai",
                    "openai": {"mode": "streaming"},
                }
            }
        ),
        selected_provider_label=label,
        tr=lambda text: text,
    )

    RecognitionTab._refresh_selected_provider_label(holder)

    assert "OpenAI Speech" in label.text
    assert "Поставщик распознавания речи" in label.text
    assert "потоковый" in label.text


def test_testing_tab_replaces_vosk_options_after_google_is_selected(
    monkeypatch,
    tmp_path,
):
    from voice_control.session import VOSK_CAPABILITY_DESCRIPTORS
    from voice_control.session.adapters.google import GoogleProviderFactory
    import voice_control.ui.recognition_tab as recognition_tab_module

    manager = _VoiceSettingsManager(
        {
            "voice_recognition": {
                "recognizer_type": "vosk",
                "vosk": {"mode": "streaming"},
                "google": {
                    "mode": "streaming",
                    "use_backend": False,
                },
                "streaming": {"target_chunk_ms": 400},
            },
            "voice_annotation": {},
            "ui_behavior": {},
        }
    )
    runtime = SimpleNamespace(
        settings_adapter=manager,
        capability_descriptors=(
            *VOSK_CAPABILITY_DESCRIPTORS,
            *GoogleProviderFactory().capability_descriptors,
        ),
        get_quick_selection_availability=lambda: {
            "sdk": {"available": True},
            "streaming": {"available": True},
        },
    )
    monkeypatch.setattr(
        recognition_tab_module,
        "get_voice_runtime_file",
        lambda _name: tmp_path / "recognition-results",
    )
    tab = RecognitionTab(manager, session_runtime=runtime)
    try:
        manager.set_setting(
            "voice_recognition.recognizer_type",
            "google",
        )

        tab.set_recognizer(None)

        mode_button = tab.voice_widget.view.quick_mode_button
        assert mode_button.text() == ""
        assert mode_button.minimumWidth() == 20
        assert mode_button.maximumWidth() == 20
        assert mode_button.icon().isNull() is False
        live_icon_key = mode_button.icon().cacheKey()
        assert (
            tab.voice_widget.view.layout()
            .itemAt(0)
            .layout()
            .indexOf(mode_button)
            >= 0
        )
        assert "Google Cloud Speech-to-Text" in (
            tab.selected_provider_label.text()
        )

        QTest.mouseClick(mode_button, Qt.MouseButton.LeftButton)

        assert manager.get_setting(
            "voice_recognition.google.mode"
        ) == "sdk"
        assert mode_button.text() == ""
        assert mode_button.icon().isNull() is False
        assert mode_button.icon().cacheKey() != live_icon_key
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_testing_tab_can_start_again_after_finished_session(
    monkeypatch,
    tmp_path,
):
    from voice_control.screph_integration.session_runtime import (
        ScrephVoiceSessionRuntime,
    )
    from voice_control.session import (
        SessionTerminal,
        VOSK_CAPABILITY_DESCRIPTORS,
        VoiceEventMetadata,
        VoiceSessionMode,
        VoiceSessionState,
        VoiceTerminalStatus,
    )
    import voice_control.ui.recognition_tab as recognition_tab_module

    manager = _VoiceSettingsManager(
        {
            "voice_recognition": {
                "recognizer_type": "vosk",
                "vosk": {
                    "mode": "streaming",
                    "max_duration": 300,
                },
                "streaming": {"target_chunk_ms": 400},
            },
            "voice_annotation": {},
            "ui_behavior": {},
        }
    )

    class _ScriptedRuntime:
        settings_adapter = manager
        capability_descriptors = VOSK_CAPABILITY_DESCRIPTORS
        owns_terminal_result = ScrephVoiceSessionRuntime.owns_terminal_result

        def __init__(self):
            self.handles = []

        def get_quick_selection_availability(self):
            return {
                "streaming": {"available": True},
                "sdk": {"available": True},
            }

        def start_session(self, *, consumer_request_id):
            session_number = len(self.handles) + 1
            session_id = f"test-session-{session_number}"

            class _Handle:
                def __init__(self):
                    self.session_id = session_id
                    self.request = SimpleNamespace(consumer_request_id=consumer_request_id)
                    self.state = VoiceSessionState.LISTENING
                    self._callback = None

                def subscribe(self, callback, *, replay=True):
                    del replay
                    self._callback = callback
                    return SimpleNamespace(
                        cancel=lambda: setattr(self, "_callback", None)
                    )

                def finish_input(self):
                    self.state = VoiceSessionState.COMPLETED
                    callback = self._callback
                    if callback is not None:
                        callback(
                            SessionTerminal(
                                metadata=VoiceEventMetadata(
                                    session_id=session_id,
                                    consumer_request_id=consumer_request_id,
                                    sequence=0,
                                    occurred_at=0.0,
                                    provider_id="vosk",
                                    mode=VoiceSessionMode.LIVE,
                                ),
                                status=VoiceTerminalStatus.COMPLETED,
                                final_text=f"result {session_number}",
                            )
                        )
                    return True

                def cancel(self):
                    return self.finish_input()

            handle = _Handle()
            self.handles.append(handle)
            return handle

    monkeypatch.setattr(
        recognition_tab_module,
        "get_voice_runtime_file",
        lambda _name: tmp_path / "recognition-results",
    )
    runtime = _ScriptedRuntime()
    tab = RecognitionTab(manager, session_runtime=runtime)
    tab.show()
    try:
        first = tab.voice_widget.start_voice_session(
            consumer_request_id="testing:first",
        )
        QTest.qWait(20)
        assert first is runtime.handles[0]
        assert tab.voice_widget.finish_voice_session(commit_result=True) is True
        QTest.qWait(20)

        assert tab.voice_widget.isVisible() is True
        assert tab._active_voice_session_handle is None

        second = tab.voice_widget.start_voice_session(
            consumer_request_id="testing:second",
        )
        QTest.qWait(20)

        assert second is runtime.handles[1]
        assert second.session_id != first.session_id
        assert tab._active_voice_session_handle is second
    finally:
        if runtime.handles and not runtime.handles[-1].state.is_terminal:
            runtime.handles[-1].finish_input()
            QTest.qWait(20)
        tab.close()
        tab.deleteLater()
        _APP.processEvents()


def test_settings_dialog_imports_with_valid_recognizer_type():
    from voice_control.ui.settings_dialog import SettingsDialog

    assert SettingsDialog.__name__ == "SettingsDialog"


@pytest.mark.parametrize("fail", [False, True])
def test_apply_settings_does_not_collect_or_log_configuration(caplog, fail):
    def save_settings(*, recognizer_type):
        assert recognizer_type == "vosk"
        if fail:
            raise RuntimeError("opaque-setting-value")

    widget = SimpleNamespace(
        is_valid=lambda **kwargs: True,
        get_settings=lambda: pytest.fail("Diagnostics must not collect the provider settings"),
    )
    tab = SimpleNamespace(
        _live_apply_timer=SimpleNamespace(stop=lambda: None),
        settings_widgets={"vosk": widget},
        save_settings=save_settings,
        settings_applied=SimpleNamespace(emit=lambda value: None),
        apply_hint_label=SimpleNamespace(setText=lambda text: None),
        tr=lambda text: text,
    )
    with caplog.at_level("INFO", logger="voice_control.ui.settings_tab"):
        assert SettingsTabRecognizer.apply_settings(tab, recognizer_type="vosk") is not fail
    assert "opaque-setting-value" not in caplog.text
    if fail:
        assert "RuntimeError" in caplog.text


def test_info_tab_displays_only_recognition_fields():
    from voice_control.ui.info_tab import InfoTab

    tab = InfoTab()
    recognizer = SimpleNamespace(
        config={
            "api_key": "super-secret-api-key",
            "iam_token": "iam-secret-token",
            "model": "general token=identifier",
            "other": "opaque-setting-value",
            "mode": {"nested": "opaque-setting-value"},
        }
    )

    tab.update_recognizer_info(recognizer)
    rendered = tab.recognizer_info_text.toHtml()

    assert "super-secret-api-key" not in rendered
    assert "iam-secret-token" not in rendered
    assert "opaque-setting-value" not in rendered
    assert "general token=identifier" in rendered


def test_info_tab_does_not_read_credentials():
    from voice_control.ui.info_tab import InfoTab

    class Recognizer:
        sample_rate = 16000

        @property
        def api_key(self):
            pytest.fail("API key read by recognizer info")

        @property
        def service_account_json(self):
            pytest.fail("Service account read by recognizer info")

    tab = InfoTab()
    tab.update_recognizer_info(Recognizer())
    assert "sample_rate: 16000" in tab.recognizer_info_text.toPlainText()


def test_info_tab_escapes_model_path_html():
    from voice_control.ui.info_tab import InfoTab

    tab = InfoTab()
    recognizer = SimpleNamespace(
        config={},
        model_path=r"C:\models\vosk & draft <ru>",
    )

    tab.update_recognizer_info(recognizer)
    rendered = tab.recognizer_info_text.toHtml()

    assert "vosk & draft <ru>" not in rendered
    assert "vosk &amp; draft &lt;ru&gt;" in rendered


def test_info_tab_publishes_only_the_qualified_vosk_provider():
    from voice_control.ui.info_tab import InfoTab

    tab = InfoTab()
    rendered = tab.info_text.toHtml()

    assert set(tab.docs_buttons) == {"vosk"}
    assert "Yandex SpeechKit" not in rendered
    assert "Google Cloud Speech-to-Text" not in rendered
    assert "OpenAI Speech" not in rendered
    assert "Vosk" in rendered
    assert tab.docs_caption_label.textFormat() == Qt.TextFormat.PlainText
    assert tab.docs_buttons["vosk"].text() == "Vosk"


def test_speech_window_shortcuts_are_provider_neutral(monkeypatch):
    from optional_features.registry import clear_optional_feature_registry_cache
    from voice_control.screph_integration.main_window import SpeechRecognitionWindow

    clear_optional_feature_registry_cache()

    settings_manager = _VoiceSettingsManager(
        {
            "voice_recognition": {
                "recognizer_type": "vosk",
                "vosk": {"mode": "streaming"},
                "streaming": {"target_chunk_ms": 400},
            },
            "voice_annotation": {},
            "ui_behavior": {},
            "main": {"recognition_mode": 0},
        }
    )
    window = SpeechRecognitionWindow(
        settings_manager,
        session_runtime=_minimal_voice_runtime(settings_manager),
    )
    try:
        assert "Яндекс SpeechKit" not in window.windowTitle()
        assert "Vosk" in window.open_vosk_settings_button.text()

        window.open_selected_provider_settings()
        settings_tab = window.recognition_widget.settings_tab

        assert window.recognition_widget.tab_widget.currentIndex() == 1
        assert settings_tab.recognizer_type_combo.currentData() == "vosk"
    finally:
        window.deleteLater()
        _APP.processEvents()
        clear_optional_feature_registry_cache()


def test_speech_widget_keeps_settings_selected_after_autosave(monkeypatch):
    from optional_features.registry import clear_optional_feature_registry_cache
    from voice_control.screph_integration.main_window import SpeechRecognitionWidget
    from voice_control.session.adapters.openai import OpenAIProviderFactory

    clear_optional_feature_registry_cache()

    settings_manager = _VoiceSettingsManager(
        {
            "voice_recognition": {
                "recognizer_type": "vosk",
                "vosk": {"mode": "streaming"},
                "streaming": {"target_chunk_ms": 400},
            },
            "voice_annotation": {},
            "ui_behavior": {},
            "main": {"recognition_mode": 0},
        }
    )
    runtime = _minimal_voice_runtime(settings_manager)
    runtime.capability_descriptors += OpenAIProviderFactory.capability_descriptors
    runtime.get_quick_selection_availability = lambda: {
        key: {'available': True} for key in ('vosk', 'batch', 'streaming')
    }
    widget = SpeechRecognitionWidget(settings_manager, session_runtime=runtime)
    try:
        assert widget.recognition_tab is None
        widget.tab_widget.setCurrentIndex(1)
        widget.settings_tab.recognizer_type_combo.setCurrentIndex(
            widget.settings_tab.recognizer_type_combo.findData('openai')
        )
        assert widget.tab_widget.currentIndex() == 1
        assert widget.recognition_tab is None
        openai_tab = widget.settings_tab.settings_widgets['openai']
        monkeypatch.setattr(openai_tab, 'is_valid', lambda **_kwargs: True)
        monkeypatch.setattr(openai_tab, 'save_specific_settings', lambda _settings: None)
        assert widget.settings_tab.apply_settings() is True
        widget.tab_widget.setCurrentIndex(2)
        assert widget.recognition_tab.voice_widget.settings_manager is settings_manager
        widget.tab_widget.setCurrentIndex(1)
        widget.settings_tab.settings_applied.emit(None)

        assert widget.tab_widget.currentIndex() == 1
        assert 'OpenAI' in widget.recognition_tab.selected_provider_label.text()
    finally:
        widget.deleteLater()
        _APP.processEvents()
        clear_optional_feature_registry_cache()


def test_main_window_voice_settings_apply_to_embedded_recognition_runtime():
    from gui.main_window import MainWindow

    settings_applied = _SignalProbe()
    runtime_dependencies_requested = _SignalProbe()
    received = []
    holder = SimpleNamespace(
        _connected_page_signals=set(),
        voice_recognition_settings=SimpleNamespace(
            settings_applied=settings_applied,
            runtime_dependencies_requested=runtime_dependencies_requested,
        ),
        voice_recognition_test=SimpleNamespace(set_recognizer=received.append),
        open_runtime_dependencies_settings=lambda _component: None,
        _connect_llm_cv_signals=lambda: None,
    )

    MainWindow._connect_page_signals(holder, "voice_recognition_tab", object())
    recognizer = object()
    settings_applied.emit(recognizer)

    assert received == [recognizer]


def test_main_window_defers_voice_test_widget_until_selected(monkeypatch):
    from gui.main_window import MainWindow
    import voice_control.ui.recognition_tab as recognition_tab_module
    import voice_control.ui.settings_tab as settings_tab_module

    created = []

    class _SettingsWidget(QWidget):
        settings_applied = Signal(object)
        runtime_dependencies_requested = Signal(str)

        def __init__(self, _settings_manager):
            super().__init__()

    class _RecognitionWidget(QWidget):
        def __init__(self, _settings_manager, *, session_runtime):
            super().__init__()
            created.append(session_runtime)

        def set_recognizer(self, _recognizer):
            return None

    monkeypatch.setattr(
        settings_tab_module,
        "SettingsTabRecognizer",
        _SettingsWidget,
    )
    monkeypatch.setattr(
        recognition_tab_module,
        "RecognitionTab",
        _RecognitionWidget,
    )
    runtime = SimpleNamespace(settings_adapter=_FakeSettingsManager())
    holder = SimpleNamespace(
        voice_session_runtime=runtime,
        settings_manager=_FakeSettingsManager(),
        tr=lambda text: text,
        _on_agent_settings_changed=lambda _settings: None,
        settings_committed=_SignalProbe(),
    )
    holder._ensure_voice_recognition_test = MethodType(
        MainWindow._ensure_voice_recognition_test,
        holder,
    )

    tab = MainWindow._create_voice_recognition_tab(holder)

    assert created == []
    assert holder.voice_recognition_test is None

    tab.setCurrentIndex(1)

    assert created == [runtime]
    assert holder.voice_recognition_test is tab.widget(1)


def test_voice_widget_uses_updated_settings_at_next_session(qtbot):
    from voice_control.screph_integration.session_runtime import ScrephVoiceSessionRuntime
    from voice_control.session import VoiceSessionMode, VoiceSessionState
    from voice_control.voice_annotation_widget import VoiceAnnotationWidget

    manager = _VoiceSettingsManager({
        "voice_recognition": {
            "recognizer_type": "vosk",
            "vosk": {"mode": "streaming", "max_duration": 30},
        },
    })
    manager.capture_snapshot = lambda: manager
    runtime = _minimal_voice_runtime(manager)
    runtime.start_session = MethodType(ScrephVoiceSessionRuntime.start_session, runtime)
    runtime._track_usage = lambda handle: handle
    requests = []

    def start_session(request):
        requests.append(request)
        return SimpleNamespace(
            request=request,
            session_id=str(len(requests)),
            state=VoiceSessionState.COMPLETED_EMPTY,
            subscribe=lambda callback: SimpleNamespace(cancel=lambda: None),
        )

    runtime.service = SimpleNamespace(start_session=start_session)
    widget = VoiceAnnotationWidget(session_runtime=runtime)
    qtbot.addWidget(widget)
    widget.start_recording()
    assert requests[0].mode is VoiceSessionMode.LIVE
    assert widget.model.max_duration_sec == 30

    manager.set_setting("voice_recognition.vosk.mode", "batch")
    manager.set_setting("voice_recognition.vosk.max_duration", 12)
    widget.apply_recognition_settings()
    widget._on_settings_closed()
    assert len(requests) == 1
    assert widget.model.max_duration_sec == 12
    widget.start_recording()
    assert [request.mode for request in requests] == [VoiceSessionMode.LIVE, VoiceSessionMode.BATCH]
    assert requests[1].max_audio_bytes == 12 * requests[1].audio_format.bytes_per_second


def test_openai_settings_tab_shows_shared_key_hint():
    tab = OpenAISettingsTab()

    assert "Подключения к моделям" in tab.setup_hint_label.text()
    assert "ключ распознавания" in tab.setup_hint_label.text()


def test_voice_settings_status_labels_use_plain_text():
    from voice_control.ui.settings_tabs.vosk_settings.model_settings_group import (
        ModelSettingsGroup,
    )
    from voice_control.ui.settings_tabs.vosk_settings.punctuation_group import (
        PunctuationSettingsGroup,
    )

    openai_tab = OpenAISettingsTab()
    google_tab = GoogleSettingsTab()
    yandex_tab = YandexSettingsTab()
    vosk_tab = VoskSettingsTab()
    vosk_model_group = ModelSettingsGroup()
    punctuation_group = PunctuationSettingsGroup()

    labels = [
        openai_tab.setup_hint_label,
        openai_tab.key_source_status_label,
        openai_tab.visible_models_label,
        google_tab.setup_hint_label,
        google_tab.requirements_label,
        yandex_tab.setup_hint_label,
        yandex_tab.key_status_label,
        yandex_tab.iam_status_label,
        yandex_tab.requirements_label,
        vosk_tab.current_model_hint_label,
        vosk_tab.model_status_label,
        vosk_tab.runtime_dependency_status_label,
        vosk_tab.ram_usage_label,
        vosk_model_group.status_label,
        punctuation_group.status_label,
    ]

    for label in labels:
        assert label.textFormat() == Qt.TextFormat.PlainText

    assert openai_tab.voice_key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert openai_tab.voice_key_edit.isClearButtonEnabled()
    assert google_tab.user_token_edit.echoMode() == QLineEdit.EchoMode.Password
    assert google_tab.user_token_edit.isClearButtonEnabled()
    assert yandex_tab.yandex_api_key_edit.isClearButtonEnabled()
    assert yandex_tab.yandex_iam_token_edit.isClearButtonEnabled()
    assert yandex_tab.user_token_edit.echoMode() == QLineEdit.EchoMode.Password
    assert yandex_tab.user_token_edit.isClearButtonEnabled()

    for widget in (
        openai_tab,
        google_tab,
        yandex_tab,
        vosk_tab,
        vosk_model_group,
        punctuation_group,
    ):
        widget.deleteLater()
    _APP.processEvents()


def test_google_settings_tab_hides_local_fields_in_backend_mode():
    tab = GoogleSettingsTab()

    assert tab.google_credentials_edit.isHidden() is False
    assert tab.user_token_edit.isHidden() is True
    assert tab.guide_toggle_button.isHidden() is False

    tab.use_backend_checkbox.setChecked(True)

    assert tab.google_credentials_edit.isHidden() is True
    assert tab.user_token_edit.isHidden() is False
    assert tab.guide_toggle_button.isHidden() is True
    assert tab.streaming_group.isHidden() is True


def test_google_settings_tab_guide_uses_disclosure_toggle():
    tab = GoogleSettingsTab()

    assert tab.guide_toggle_button.isCheckable() is True
    assert tab.guide_label.isHidden() is True

    tab.guide_toggle_button.setChecked(True)

    assert tab.guide_label.isHidden() is False
    assert tab.guide_toggle_button.arrowType() == Qt.ArrowType.DownArrow


def test_yandex_settings_tab_guide_uses_disclosure_toggle():
    tab = YandexSettingsTab()

    assert tab.yandex_guide_toggle_button.isCheckable() is True
    assert tab.yandex_guide_label.isHidden() is True

    tab.yandex_guide_toggle_button.setChecked(True)

    assert tab.yandex_guide_label.isHidden() is False
    assert tab.yandex_guide_toggle_button.arrowType() == Qt.ArrowType.DownArrow


def test_yandex_settings_tab_hides_local_fields_in_backend_mode():
    tab = YandexSettingsTab()

    assert tab.yandex_mode_combo.isHidden() is False
    assert tab.general_group.isHidden() is False
    assert tab.user_token_edit.isHidden() is True
    assert tab.yandex_guide_toggle_button.isHidden() is False

    tab.yandex_mode_combo.setCurrentIndex(tab.yandex_mode_combo.findData("streaming"))
    assert tab.streaming_group.isHidden() is False

    tab.use_backend_checkbox.setChecked(True)

    assert tab.yandex_mode_combo.isHidden() is True
    assert tab.general_group.isHidden() is True
    assert tab.streaming_group.isHidden() is True
    assert tab.user_token_edit.isHidden() is False
    assert tab.yandex_guide_toggle_button.isHidden() is True


def test_vosk_settings_tab_quick_help_uses_disclosure_toggle():
    tab = VoskSettingsTab()

    assert tab.quick_help_button.isCheckable() is True
    assert tab.quick_help_label.isHidden() is True

    tab.quick_help_button.setChecked(True)

    assert tab.quick_help_label.isHidden() is False
    assert tab.quick_help_button.arrowType() == Qt.ArrowType.DownArrow


def test_vosk_settings_tab_model_status_is_descriptive(tmp_path):
    tab = VoskSettingsTab()
    missing_model_dir = tmp_path / "missing-vosk-model"

    tab._update_model_status(str(missing_model_dir))

    status_text = tab.model_status_label.text().lower()
    assert ("не найдена" in status_text) or ("not found" in status_text)


def test_vosk_model_status_uses_complete_layout_without_loading_native_model(tmp_path):
    tab = VoskSettingsTab()
    model_dir = tmp_path / "vosk-model"
    for relative_path in (
        "am/final.mdl",
        "conf/mfcc.conf",
        "conf/model.conf",
        "graph/phones/word_boundary.int",
        "graph/HCLG.fst",
    ):
        path = model_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    tab._update_model_status(str(model_dir))
    tab.vosk_model_path_edit.setText(str(model_dir))

    assert "валидна" in tab.model_status_label.text().lower()
    assert tab.model_status_label.styleSheet() == "color: green;"
    assert tab.is_valid(show_message=False)


def test_vosk_settings_tab_rejects_incomplete_model_layout(tmp_path):
    tab = VoskSettingsTab()
    model_dir = tmp_path / "incomplete-vosk-model"
    model_dir.mkdir()
    (model_dir / "am").mkdir()
    (model_dir / "am" / "final.mdl").write_bytes(b"fixture")
    tab.vosk_model_path_edit.setText(str(model_dir))

    assert not tab.is_valid(show_message=False)
    assert "неполная" in tab.model_status_label.text().lower()


def test_vosk_tab_does_not_scan_disabled_punctuation_models(monkeypatch, tmp_path):
    import voice_control.ui.settings_tabs.vosk_settings_tab as vosk_module

    models_dir = tmp_path / "models"
    (models_dir / "recasepunc-fixture").mkdir(parents=True)
    monkeypatch.setattr(vosk_module, "get_vosk_models_dir", lambda: models_dir)

    tab = VoskSettingsTab()

    assert not hasattr(tab, "vosk_punctuation_group")
    assert not hasattr(tab, "installed_punctuation_list")


def test_vosk_settings_tab_reflects_shared_runtime_dependency_status():
    from runtime.dependencies.manifest import SOURCE_LOCAL
    from runtime.dependencies.state_store import (
        RuntimeDependencyComponentState,
        RuntimeDependencySnapshot,
    )

    tab = VoskSettingsTab(settings_manager=_FakeSettingsManager())
    snapshot = RuntimeDependencySnapshot(
        components=(
            RuntimeDependencyComponentState(
                id="voice.local",
                title="Local voice runtime",
                group="voice",
                feature_gate="local_voice_annotation",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="missing",
                local_status="missing",
                global_status="missing",
                path="",
                estimated_local_size_mb=90,
            ),
        )
    )

    tab._on_runtime_dependency_snapshot(snapshot)

    text = tab.runtime_dependency_status_label.text()
    assert "Local voice runtime" in text
    assert "ScrephData" in text
    assert "90 MB" in text


def test_vosk_settings_tab_requests_shared_runtime_dependency_page():
    tab = VoskSettingsTab(settings_manager=_FakeSettingsManager())
    requested = []
    tab.runtime_dependencies_requested.connect(requested.append)

    tab._request_runtime_dependencies_tab()

    assert requested == ["voice.local"]


def test_settings_tab_recognizer_forwards_vosk_dependency_request():
    tab = SettingsTabRecognizer(settings_manager=_FakeSettingsManager())
    if not hasattr(tab, "vosk_settings_tab"):
        return
    requested = []
    tab.runtime_dependencies_requested.connect(requested.append)

    tab.vosk_settings_tab.runtime_dependencies_requested.emit("voice.local")

    assert requested == ["voice.local"]


def test_vosk_settings_tab_ram_status_uses_model_manager(tmp_path):
    from voice_control.utils.vosk_model_loader import VoskModelManager

    manager = VoskModelManager.instance()
    original_model = manager.current_model
    original_recognizer = manager.current_recognizer
    original_path = manager.current_model_path

    model_dir = tmp_path / "vosk-model-small-ru"
    model_dir.mkdir()

    manager.current_model = object()
    manager.current_recognizer = object()
    manager.current_model_path = str(model_dir)

    tab = VoskSettingsTab()
    try:
        tab._update_ram_usage()

        assert "vosk-model-small-ru" in tab.ram_usage_label.text()
    finally:
        manager.current_model = original_model
        manager.current_recognizer = original_recognizer
        manager.current_model_path = original_path
        tab.deleteLater()
        _APP.processEvents()


def test_vosk_ram_usage_widget_uses_model_manager(tmp_path):
    from voice_control.ui.settings_tabs.vosk_settings.ram_usage_widget import (
        RamUsageWidget,
    )
    from voice_control.utils.vosk_model_loader import VoskModelManager

    manager = VoskModelManager.instance()
    original_model = manager.current_model
    original_recognizer = manager.current_recognizer
    original_path = manager.current_model_path

    model_dir = tmp_path / "vosk-widget-model"
    model_dir.mkdir()

    manager.current_model = object()
    manager.current_recognizer = object()
    manager.current_model_path = str(model_dir)

    widget = RamUsageWidget()
    try:
        widget.update_ram_usage()

        assert "vosk-widget-model" in widget.text()
    finally:
        manager.current_model = original_model
        manager.current_recognizer = original_recognizer
        manager.current_model_path = original_path
        widget.deleteLater()
        _APP.processEvents()


@pytest.mark.parametrize("backend", ["pipeline", "rules", "missing"])
def test_punctuation_loader_keeps_localized_text_out_of_logs(backend, monkeypatch, caplog):
    import logging

    from voice_control.ui.settings_tabs import punctuation_model_loader as loader
    from voice_control.utils import punctuation_restorer

    model = SimpleNamespace(
        restore=lambda text: text,
        _use_simple_rules=backend == "rules",
        _pipeline=object() if backend == "pipeline" else None,
    )
    monkeypatch.setattr(punctuation_restorer, "PunctuationRestorer", lambda **kwargs: model)
    worker = loader.PunctuationModelLoadingThread("")
    loaded, errors = [], []
    worker.model_loaded.connect(loaded.append)
    worker.loading_error.connect(errors.append)
    with caplog.at_level(logging.INFO, logger=loader.logger.name):
        worker.run()

    assert loaded == ([model] if backend == "pipeline" else [])
    assert len(errors) == (0 if backend == "pipeline" else 1)
    messages = [record.getMessage() for record in caplog.records if record.name == loader.logger.name]
    assert len(messages) >= 2
    assert all(message.isascii() for message in messages)
