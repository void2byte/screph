"""Typed view-models for recognizer-specific voice settings tabs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from voice_control.settings_defaults import get_voice_control_default_settings


_VOICE_DEFAULTS = get_voice_control_default_settings()


def _default(key: str) -> Any:
    current: Any = _VOICE_DEFAULTS
    for part in str(key).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _normalize_openai_final_review(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in {"off", "suspicious", "always"}:
        return "suspicious"
    return normalized


@dataclass(frozen=True)
class OpenAIRecognizerSettingsViewModel:
    model: str = str(_default("voice_recognition.openai.model"))
    mode: str = str(_default("voice_recognition.openai.mode"))
    realtime_model: str = str(
        _default("voice_recognition.openai.realtime_model")
    )
    realtime_delay: str = str(
        _default("voice_recognition.openai.realtime_delay")
    )
    realtime_languages: tuple[str, ...] = tuple(
        _default("voice_recognition.openai.realtime_languages") or ("ru",)
    )
    realtime_prompt: str = str(
        _default("voice_recognition.openai.realtime_prompt") or ""
    )
    realtime_keywords: tuple[str, ...] = tuple(
        _default("voice_recognition.openai.realtime_keywords") or ()
    )
    realtime_final_review: str = str(
        _default("voice_recognition.openai.realtime_final_review")
        or "suspicious"
    )
    realtime_final_model: str = str(
        _default("voice_recognition.openai.realtime_final_model")
        or "gpt-transcribe"
    )
    language: str = str(_default("voice_recognition.openai.language"))
    use_separate_key: bool = bool(
        _default("voice_recognition.openai.use_separate_key")
    )
    voice_api_key_override: str = ""
    provider_api_key: str = ""
    api_base: str = str(_default("voice_recognition.openai.api_base") or "")
    api_version: str = str(_default("voice_recognition.openai.api_version") or "")
    custom_llm_provider: str = str(
        _default("voice_recognition.openai.custom_llm_provider") or ""
    )
    max_retries: int = int(_default("voice_recognition.openai.max_retries") or 0)
    max_duration: int = int(_default("voice_recognition.openai.max_duration"))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        load_display_key: Callable[[bool], str] | None = None,
        load_provider_key: Callable[[str, str], str] | None = None,
    ) -> "OpenAIRecognizerSettingsViewModel":
        from voice_control.session.adapters.openai import (
            normalize_openai_hint_values,
            normalize_openai_realtime_transcription_model,
        )
        from voice_control.utils.openai_speech import (
            is_openai_transcription_model,
        )

        settings = settings_manager.get_setting("voice_recognition.openai", {}) or {}
        use_separate_key = bool(
            settings.get(
                "use_separate_key",
                _default("voice_recognition.openai.use_separate_key"),
            )
        )
        model = str(
            settings.get("model", _default("voice_recognition.openai.model"))
            or _default("voice_recognition.openai.model")
        )
        custom_llm_provider = str(
            settings.get(
                "custom_llm_provider",
                _default("voice_recognition.openai.custom_llm_provider"),
            )
            or _default("voice_recognition.openai.custom_llm_provider")
        )
        display_key = (
            load_display_key(use_separate_key) if callable(load_display_key) else ""
        )
        uses_openai_model = is_openai_transcription_model(model)
        provider_key = (
            ""
            if uses_openai_model
            else (
                load_provider_key(model, custom_llm_provider)
                if callable(load_provider_key)
                else ""
            )
        )
        return cls(
            model=model,
            mode=str(
                settings.get(
                    "mode",
                    _default("voice_recognition.openai.mode"),
                )
                or _default("voice_recognition.openai.mode")
            ),
            realtime_model=normalize_openai_realtime_transcription_model(
                settings.get(
                    "realtime_model",
                    _default("voice_recognition.openai.realtime_model"),
                )
            ),
            realtime_delay=str(
                settings.get(
                    "realtime_delay",
                    _default("voice_recognition.openai.realtime_delay"),
                )
                or _default("voice_recognition.openai.realtime_delay")
            ),
            realtime_languages=normalize_openai_hint_values(
                settings.get(
                    "realtime_languages",
                    _default("voice_recognition.openai.realtime_languages"),
                )
            ),
            realtime_prompt=str(
                settings.get(
                    "realtime_prompt",
                    _default("voice_recognition.openai.realtime_prompt"),
                )
                or ""
            ).strip(),
            realtime_keywords=normalize_openai_hint_values(
                settings.get(
                    "realtime_keywords",
                    _default("voice_recognition.openai.realtime_keywords"),
                )
            ),
            realtime_final_review=_normalize_openai_final_review(
                settings.get(
                    "realtime_final_review",
                    _default(
                        "voice_recognition.openai.realtime_final_review"
                    ),
                )
            ),
            realtime_final_model=str(
                settings.get(
                    "realtime_final_model",
                    _default("voice_recognition.openai.realtime_final_model"),
                )
                or "gpt-transcribe"
            ).strip(),
            language=str(
                settings.get(
                    "language",
                    _default("voice_recognition.openai.language"),
                )
                or _default("voice_recognition.openai.language")
            ),
            use_separate_key=use_separate_key,
            voice_api_key_override=str(display_key or ""),
            provider_api_key=str(provider_key or ""),
            api_base=str(
                settings.get("api_base", _default("voice_recognition.openai.api_base"))
                or _default("voice_recognition.openai.api_base")
            ),
            api_version=str(
                settings.get(
                    "api_version",
                    _default("voice_recognition.openai.api_version"),
                )
                or _default("voice_recognition.openai.api_version")
            ),
            custom_llm_provider=custom_llm_provider,
            max_retries=int(
                settings.get(
                    "max_retries",
                    _default("voice_recognition.openai.max_retries"),
                )
                or _default("voice_recognition.openai.max_retries")
            ),
            max_duration=int(
                settings_manager.get_setting(
                    "voice_recognition.openai.max_duration",
                    _default("voice_recognition.openai.max_duration"),
                    expected_type=int,
                )
            ),
        )

    def persist(
        self,
        settings_manager: Any,
        *,
        save_override_key: Callable[[str], None] | None = None,
        save_provider_key: Callable[[str, str, str], None] | None = None,
        validate: bool = True,
        has_resolved_provider_key: bool = False,
    ) -> None:
        from voice_control.utils.openai_speech import (
            is_openai_transcription_model,
        )

        if validate and not is_openai_transcription_model(self.model):
            from voice_control.utils.litellm_provider_validation import (
                validate_litellm_provider_settings,
            )

            validation = validate_litellm_provider_settings(
                model_id=self.model,
                custom_llm_provider=self.custom_llm_provider,
                api_base=self.api_base,
                api_version=self.api_version,
                provider_api_key=self.provider_api_key,
                has_resolved_provider_key=has_resolved_provider_key,
            )
            if not validation.is_valid:
                raise ValueError("; ".join(validation.errors))

        if callable(save_override_key) and self.use_separate_key:
            save_override_key(self.voice_api_key_override)
        if callable(save_provider_key) and not is_openai_transcription_model(self.model):
            save_provider_key(
                self.model,
                self.custom_llm_provider,
                self.provider_api_key,
            )

        saved = settings_manager.update_settings(
            {
                "voice_recognition": {
                    "openai": {
                        "model": self.model,
                        "mode": self.mode,
                        "realtime_model": self.realtime_model,
                        "realtime_delay": self.realtime_delay,
                        "realtime_languages": list(self.realtime_languages),
                        "realtime_prompt": self.realtime_prompt,
                        "realtime_keywords": list(self.realtime_keywords),
                        "realtime_final_review": self.realtime_final_review,
                        "realtime_final_model": self.realtime_final_model,
                        "language": self.language,
                        "use_separate_key": self.use_separate_key,
                        "api_base": self.api_base,
                        "api_version": self.api_version,
                        "custom_llm_provider": self.custom_llm_provider,
                        "max_retries": self.max_retries,
                        "max_duration": self.max_duration,
                    }
                }
            }
        )
        if not saved:
            raise RuntimeError("OpenAI voice settings were not saved")

    def to_runtime_settings_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "mode": self.mode,
            "realtime_model": self.realtime_model,
            "realtime_delay": self.realtime_delay,
            "realtime_languages": list(self.realtime_languages),
            "realtime_prompt": self.realtime_prompt,
            "realtime_keywords": list(self.realtime_keywords),
            "realtime_final_review": self.realtime_final_review,
            "realtime_final_model": self.realtime_final_model,
            "language": self.language,
            "use_separate_key": self.use_separate_key,
            "voice_api_key_override": self.voice_api_key_override,
            "provider_api_key": self.provider_api_key,
            "api_base": self.api_base,
            "api_version": self.api_version,
            "custom_llm_provider": self.custom_llm_provider,
            "max_retries": self.max_retries,
        }


@dataclass(frozen=True)
class GoogleRecognizerSettingsViewModel:
    google_credentials_path: str = str(
        _default("voice_recognition.google.google_credentials_path")
    )
    language: str = str(_default("voice_recognition.google.language"))
    model: str = str(_default("voice_recognition.google.model"))
    sample_rate: int = int(_default("voice_recognition.google.sample_rate"))
    mode: str = str(_default("voice_recognition.google.mode"))
    use_backend: bool = bool(_default("voice_recognition.google.use_backend"))
    target_chunk_ms: int = int(
        _default("voice_recognition.streaming.target_chunk_ms")
    )
    single_utterance: bool = bool(
        _default("voice_recognition.streaming.single_utterance")
    )
    interim_results: bool = bool(
        _default("voice_recognition.streaming.interim_results")
    )
    user_token: str = ""
    max_duration: int = int(_default("voice_recognition.google.max_duration"))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        load_user_token: Callable[[], str] | None = None,
    ) -> "GoogleRecognizerSettingsViewModel":
        streaming_settings = (
            settings_manager.get_setting("voice_recognition.streaming", {}) or {}
        )
        return cls(
            google_credentials_path=str(
                settings_manager.get_setting(
                    "voice_recognition.google.google_credentials_path",
                    _default("voice_recognition.google.google_credentials_path"),
                    expected_type=str,
                )
                or _default("voice_recognition.google.google_credentials_path")
            ),
            language=str(
                settings_manager.get_setting(
                    "voice_recognition.google.language",
                    _default("voice_recognition.google.language"),
                    expected_type=str,
                )
                or _default("voice_recognition.google.language")
            ),
            model=str(
                settings_manager.get_setting(
                    "voice_recognition.google.model",
                    _default("voice_recognition.google.model"),
                    expected_type=str,
                )
                or _default("voice_recognition.google.model")
            ),
            sample_rate=int(
                settings_manager.get_setting(
                    "voice_recognition.google.sample_rate",
                    _default("voice_recognition.google.sample_rate"),
                    expected_type=int,
                )
            ),
            mode=str(
                settings_manager.get_setting(
                    "voice_recognition.google.mode",
                    _default("voice_recognition.google.mode"),
                    expected_type=str,
                )
                or _default("voice_recognition.google.mode")
            ),
            use_backend=bool(
                settings_manager.get_setting(
                    "voice_recognition.google.use_backend",
                    _default("voice_recognition.google.use_backend"),
                    expected_type=bool,
                )
            ),
            target_chunk_ms=int(
                streaming_settings.get(
                    "target_chunk_ms",
                    _default("voice_recognition.streaming.target_chunk_ms"),
                )
            ),
            single_utterance=bool(
                streaming_settings.get(
                    "single_utterance",
                    _default("voice_recognition.streaming.single_utterance"),
                )
            ),
            interim_results=bool(
                streaming_settings.get(
                    "interim_results",
                    _default("voice_recognition.streaming.interim_results"),
                )
            ),
            user_token=(
                str(load_user_token() or "") if callable(load_user_token) else ""
            ),
            max_duration=int(
                settings_manager.get_setting(
                    "voice_recognition.google.max_duration",
                    _default("voice_recognition.google.max_duration"),
                    expected_type=int,
                )
            ),
        )

    def persist(
        self,
        settings_manager: Any,
        *,
        save_user_token: Callable[[str], None] | None = None,
    ) -> None:
        if callable(save_user_token):
            save_user_token(self.user_token)

        saved = settings_manager.update_settings(
            {
                "voice_recognition": {
                    "google": {
                        "google_credentials_path": self.google_credentials_path,
                        "language": self.language,
                        "model": self.model,
                        "sample_rate": self.sample_rate,
                        "mode": self.mode,
                        "use_backend": self.use_backend,
                        "max_duration": self.max_duration,
                    },
                    "streaming": {
                        "target_chunk_ms": self.target_chunk_ms,
                        "single_utterance": self.single_utterance,
                        "interim_results": self.interim_results,
                    },
                    "backend": {},
                }
            }
        )
        if not saved:
            raise RuntimeError("Google voice settings were not saved")

    def to_runtime_settings_dict(self) -> dict[str, Any]:
        return {
            "google_credentials_path": self.google_credentials_path,
            "language": self.language,
            "model": self.model,
            "sample_rate": self.sample_rate,
            "mode": self.mode,
            "use_backend": self.use_backend,
        }


@dataclass(frozen=True)
class YandexRecognizerSettingsViewModel:
    mode: str = str(_default("voice_recognition.yandex.mode"))
    api_key: str = ""
    iam_token: str = ""
    folder_id: str = ""
    language_code: str = str(_default("voice_recognition.yandex.language_code"))
    model: str = str(_default("voice_recognition.yandex.model"))
    audio_format: str = str(_default("voice_recognition.yandex.audio_format"))
    sample_rate_hertz: int = int(
        _default("voice_recognition.yandex.sample_rate_hertz")
    )
    use_backend: bool = bool(_default("voice_recognition.yandex.use_backend"))
    auth_method: str = str(_default("voice_recognition.yandex.auth_method"))
    user_token: str = ""
    target_chunk_ms: int = int(
        _default("voice_recognition.streaming.target_chunk_ms")
    )
    limit_enabled: bool = bool(
        _default("voice_recognition.streaming.limit_enabled")
    )
    max_session_seconds: int = int(
        _default("voice_recognition.streaming.max_session_seconds")
    )
    auto_reload_enabled: bool = bool(
        _default("voice_recognition.streaming.auto_reload_enabled")
    )
    soft_session_seconds: int = int(
        _default("voice_recognition.streaming.soft_session_seconds")
    )
    max_duration: int = int(_default("voice_recognition.yandex.max_duration"))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        load_secret: Callable[[str], str] | None = None,
    ) -> "YandexRecognizerSettingsViewModel":
        yandex_settings = settings_manager.get_setting(
            "voice_recognition.yandex",
            {},
        ) or {}
        streaming_settings = settings_manager.get_setting(
            "voice_recognition.streaming",
            {},
        ) or {}

        api_key = str(load_secret("api_key") or "") if callable(load_secret) else ""
        iam_token = (
            str(load_secret("iam_token") or "") if callable(load_secret) else ""
        )
        folder_id = (
            str(load_secret("folder_id") or "") if callable(load_secret) else ""
        )
        user_token = (
            str(load_secret("user_token") or "") if callable(load_secret) else ""
        )

        auth_method = str(yandex_settings.get("auth_method", "") or "").strip()
        if not auth_method:
            auth_method = (
                "iam"
                if (not api_key and iam_token)
                else str(_default("voice_recognition.yandex.auth_method"))
            )

        return cls(
            mode=str(
                yandex_settings.get("mode", _default("voice_recognition.yandex.mode"))
                or _default("voice_recognition.yandex.mode")
            ),
            api_key=api_key,
            iam_token=iam_token,
            folder_id=folder_id,
            language_code=str(
                yandex_settings.get(
                    "language_code",
                    _default("voice_recognition.yandex.language_code"),
                )
                or _default("voice_recognition.yandex.language_code")
            ),
            model=str(
                yandex_settings.get("model", _default("voice_recognition.yandex.model"))
                or _default("voice_recognition.yandex.model")
            ),
            audio_format=str(
                yandex_settings.get(
                    "audio_format",
                    _default("voice_recognition.yandex.audio_format"),
                )
                or _default("voice_recognition.yandex.audio_format")
            ),
            sample_rate_hertz=int(
                yandex_settings.get(
                    "sample_rate_hertz",
                    _default("voice_recognition.yandex.sample_rate_hertz"),
                )
            ),
            use_backend=bool(
                yandex_settings.get(
                    "use_backend",
                    _default("voice_recognition.yandex.use_backend"),
                )
            ),
            auth_method=auth_method,
            user_token=user_token,
            target_chunk_ms=int(
                streaming_settings.get(
                    "target_chunk_ms",
                    _default("voice_recognition.streaming.target_chunk_ms"),
                )
            ),
            limit_enabled=bool(
                streaming_settings.get(
                    "limit_enabled",
                    _default("voice_recognition.streaming.limit_enabled"),
                )
            ),
            max_session_seconds=int(
                streaming_settings.get(
                    "max_session_seconds",
                    _default("voice_recognition.streaming.max_session_seconds"),
                )
            ),
            auto_reload_enabled=bool(
                streaming_settings.get(
                    "auto_reload_enabled",
                    _default("voice_recognition.streaming.auto_reload_enabled"),
                )
            ),
            soft_session_seconds=int(
                streaming_settings.get(
                    "soft_session_seconds",
                    _default("voice_recognition.streaming.soft_session_seconds"),
                )
            ),
            max_duration=int(
                settings_manager.get_setting(
                    "voice_recognition.yandex.max_duration",
                    _default("voice_recognition.yandex.max_duration"),
                    expected_type=int,
                )
            ),
        )

    def persist(
        self,
        settings_manager: Any,
        *,
        save_secrets: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        if callable(save_secrets):
            save_secrets(
                {
                    "api_key": self.api_key,
                    "iam_token": self.iam_token,
                    "folder_id": self.folder_id,
                    "user_token": self.user_token,
                }
            )

        saved = settings_manager.update_settings(
            {
                "voice_recognition": {
                    "yandex": {
                        "mode": self.mode,
                        "language_code": self.language_code,
                        "model": self.model,
                        "audio_format": self.audio_format,
                        "sample_rate_hertz": self.sample_rate_hertz,
                        "use_backend": self.use_backend,
                        "auth_method": self.auth_method,
                        "max_duration": self.max_duration,
                    },
                    "streaming": {
                        "target_chunk_ms": self.target_chunk_ms,
                        "limit_enabled": self.limit_enabled,
                        "max_session_seconds": self.max_session_seconds,
                        "auto_reload_enabled": self.auto_reload_enabled,
                        "soft_session_seconds": self.soft_session_seconds,
                    },
                    "backend": {},
                }
            }
        )
        if not saved:
            raise RuntimeError("Yandex voice settings were not saved")

    def to_runtime_settings_dict(self) -> dict[str, Any]:
        config = {
            "mode": self.mode,
            "api_key": self.api_key,
            "iam_token": self.iam_token,
            "folder_id": self.folder_id,
            "language_code": self.language_code,
            "model": self.model,
            "audio_format": self.audio_format,
            "sample_rate_hertz": (
                int(self.sample_rate_hertz) if int(self.sample_rate_hertz) > 0 else None
            ),
        }
        return {key: value for key, value in config.items() if value is not None}


@dataclass(frozen=True)
class VoskRecognizerSettingsViewModel:
    model_path: str = str(_default("voice_recognition.vosk.model_path"))
    language: str = str(_default("voice_recognition.vosk.language"))
    sample_rate: int = int(_default("voice_recognition.vosk.sample_rate"))
    mode: str = str(_default("voice_recognition.vosk.mode"))
    punctuation_enabled: bool = bool(
        _default("voice_recognition.vosk.punctuation_enabled")
    )
    punctuation_model_path: str = str(
        _default("voice_recognition.vosk.punctuation_model_path")
    )
    max_duration: int = int(_default("voice_recognition.vosk.max_duration"))

    @classmethod
    def load(cls, settings_manager: Any) -> "VoskRecognizerSettingsViewModel":
        vosk_settings = (
            settings_manager.get_setting("voice_recognition.vosk", {}) or {}
        )
        return cls(
            model_path=str(
                vosk_settings.get("model_path", _default("voice_recognition.vosk.model_path"))
                or _default("voice_recognition.vosk.model_path")
            ),
            language=str(
                vosk_settings.get("language", _default("voice_recognition.vosk.language"))
                or _default("voice_recognition.vosk.language")
            ),
            sample_rate=int(
                vosk_settings.get(
                    "sample_rate",
                    _default("voice_recognition.vosk.sample_rate"),
                )
            ),
            mode=str(
                vosk_settings.get("mode", _default("voice_recognition.vosk.mode"))
                or _default("voice_recognition.vosk.mode")
            ),
            punctuation_enabled=bool(
                vosk_settings.get(
                    "punctuation_enabled",
                    _default("voice_recognition.vosk.punctuation_enabled"),
                )
            ),
            punctuation_model_path=str(
                vosk_settings.get(
                    "punctuation_model_path",
                    _default("voice_recognition.vosk.punctuation_model_path"),
                )
                or _default("voice_recognition.vosk.punctuation_model_path")
            ),
            max_duration=int(
                settings_manager.get_setting(
                    "voice_recognition.vosk.max_duration",
                    _default("voice_recognition.vosk.max_duration"),
                    expected_type=int,
                )
            ),
        )

    def persist(self, settings_manager: Any) -> None:
        saved = settings_manager.update_settings(
            {
                "voice_recognition": {
                    "vosk": {
                        "model_path": self.model_path,
                        "language": self.language,
                        "sample_rate": self.sample_rate,
                        "mode": self.mode,
                        "punctuation_enabled": self.punctuation_enabled,
                        "punctuation_model_path": self.punctuation_model_path,
                        "max_duration": self.max_duration,
                    }
                }
            }
        )
        if not saved:
            raise RuntimeError("Vosk voice settings were not saved")

    def to_runtime_settings_dict(self) -> dict[str, Any]:
        return {
            "model_path": self.model_path,
            "language": self.language,
            "sample_rate": self.sample_rate,
            "mode": self.mode,
            "punctuation_enabled": self.punctuation_enabled,
            "punctuation_model_path": self.punctuation_model_path,
        }
