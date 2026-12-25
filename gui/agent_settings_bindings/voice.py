"""Finite ordinary voice controls; credentials are never inspected."""

from settings_modules.control_bindings import ControlBinding, control

PROVIDER_CONTROLS = {
    "openai": {
        "model": "model_combo",
        "mode": "mode_combo",
        "realtime_model": "realtime_model_combo",
        "realtime_delay": "realtime_delay_combo",
        "realtime_prompt": "realtime_prompt_edit",
        "realtime_final_review": "realtime_final_review_combo",
        "realtime_final_model": "realtime_final_model_combo",
        "language": "language_combo",
        "use_separate_key": "use_separate_key_checkbox",
        "api_base": "api_base_edit",
        "api_version": "api_version_edit",
        "custom_llm_provider": "custom_provider_edit",
        "max_retries": "max_retries_spin",
        "max_duration": "recording_max_duration_spin",
    },
    "google": {
        "mode": "google_mode_combo",
        "language": "google_language_combo",
        "model": "google_model_combo",
        "sample_rate": "google_sample_rate_combo",
        "use_backend": "use_backend_checkbox",
        "google_credentials_path": "google_credentials_edit",
        "streaming_chunk_ms": "streaming_chunk_ms_spin",
        "streaming_single_utterance": "streaming_single_utterance_checkbox",
        "max_duration": "recording_max_duration_spin",
    },
    "yandex": {
        "mode": "yandex_mode_combo",
        "folder_id": "yandex_folder_id_edit",
        "language_code": "yandex_language_combo",
        "model": "yandex_model_combo",
        "audio_format": "yandex_audio_format_combo",
        "sample_rate_hertz": "yandex_sample_rate_combo",
        "use_backend": "use_backend_checkbox",
        "streaming_chunk_ms": "streaming_chunk_ms_spin",
        "streaming_limit_enabled": "streaming_limit_enabled_checkbox",
        "streaming_max_session_sec": "streaming_max_session_sec_spin",
        "streaming_auto_reload": "streaming_auto_reload_checkbox",
        "streaming_soft_session_sec": "streaming_soft_session_sec_spin",
        "max_duration": "recording_max_duration_spin",
    },
    "vosk": {
        "model_path": "vosk_model_path_edit",
        "language": "vosk_language_combo",
        "sample_rate": "vosk_sample_rate_combo",
        "mode": "vosk_mode_combo",
        "max_duration": "recording_max_duration_spin",
    },
    "chatgpt": {"max_duration": "duration"},
}


def refresh_voice_bindings(window, bindings):

    page = getattr(window, "voice_recognition_settings", None)
    if page is None:
        return
    name = "voice_recognition_tab.selection"
    if name not in bindings:

        def project(_):
            selected = page.recognizer_type_combo.currentData()
            page._ensure_settings_page(selected)
            page.stacked_widget.setCurrentWidget(page.settings_pages[selected])
            page._update_recognizer_description()

        bindings[name] = ControlBinding(
            page,
            {"voice_recognition.recognizer_type": control(page.recognizer_type_combo)},
            after_sync=project,
        )
    registry = window.settings_manager._settings_registry
    for provider, widget in page.settings_widgets.items():
        name = "voice_recognition_tab." + provider
        if name in bindings:
            continue
        controls = {
            "voice_recognition." + provider + "." + k: control(getattr(widget, a))
            for k, a in PROVIDER_CONTROLS.get(provider, {}).items()
            if hasattr(widget, a)
            and registry.get("voice_recognition." + provider + "." + k) is not None
        }
        if provider in ("google", "yandex"):
            shared = {"target_chunk_ms": "streaming_chunk_ms_spin"}
            if provider == "google":
                shared["single_utterance"] = "streaming_single_utterance_checkbox"
            else:
                shared.update(
                    {
                        "limit_enabled": "streaming_limit_enabled_checkbox",
                        "max_session_seconds": "streaming_max_session_sec_spin",
                        "auto_reload_enabled": "streaming_auto_reload_checkbox",
                        "soft_session_seconds": "streaming_soft_session_sec_spin",
                    }
                )
            controls.update(
                {
                    "voice_recognition.streaming." + k: control(getattr(widget, a))
                    for k, a in shared.items()
                }
            )
        if provider == "openai":
            for key, attr in (
                ("realtime_languages", "realtime_languages_edit"),
                ("realtime_keywords", "realtime_keywords_edit"),
            ):
                edit = getattr(widget, attr)
                controls["voice_recognition.openai." + key] = (
                    lambda e=edit: [
                        v.strip() for v in e.text().split(",") if v.strip()
                    ],
                    lambda v, e=edit: e.setText(", ".join(v)),
                    edit,
                )
        if provider == "yandex":
            controls["voice_recognition.yandex.auth_method"] = (
                lambda w=widget: "iam" if w.auth_iam_radio.isChecked() else "api",
                lambda v, w=widget: (
                    w.auth_iam_radio.setChecked(True)
                    if v == "iam"
                    else w.auth_api_radio.setChecked(True)
                ),
                widget.auth_api_radio,
            )
        if controls:
            bindings[name] = ControlBinding(widget, controls)


def writer_keys(window):
    """Finite provider view-model fields that a loaded owner can save."""
    from dataclasses import fields
    from voice_control.ui.settings_tabs.recognizer_settings_view_models import (
        OpenAIRecognizerSettingsViewModel,
        GoogleRecognizerSettingsViewModel,
        YandexRecognizerSettingsViewModel,
        VoskRecognizerSettingsViewModel,
    )

    models = {
        "openai": OpenAIRecognizerSettingsViewModel,
        "google": GoogleRecognizerSettingsViewModel,
        "yandex": YandexRecognizerSettingsViewModel,
        "vosk": VoskRecognizerSettingsViewModel,
    }
    page = getattr(window, "voice_recognition_settings", None)
    if page is None:
        return set()
    keys = set()
    for provider in page.settings_widgets:
        if provider in models:
            keys.update(
                "voice_recognition." + provider + "." + f.name
                for f in fields(models[provider])
            )
        elif provider == "chatgpt":
            keys.add("voice_recognition.chatgpt.max_duration")
    registry = window.settings_manager._settings_registry
    for provider in page.settings_widgets:
        if provider == "google":
            keys.update(
                {
                    "voice_recognition.streaming.target_chunk_ms",
                    "voice_recognition.streaming.single_utterance",
                    "voice_recognition.streaming.interim_results",
                }
            )
        elif provider == "yandex":
            keys.update(
                "voice_recognition.streaming." + k
                for k in (
                    "target_chunk_ms",
                    "limit_enabled",
                    "max_session_seconds",
                    "auto_reload_enabled",
                    "soft_session_seconds",
                )
            )
    return {k for k in keys if registry.get(k) is not None}
