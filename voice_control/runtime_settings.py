"""Typed runtime snapshots for reusable voice_control settings consumers."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from typing import Any

from voice_control.settings_defaults import get_voice_control_default_settings
from voice_control.utils.vosk_paths import resolve_vosk_model_path


logger = logging.getLogger(__name__)

_VOICE_DEFAULTS = get_voice_control_default_settings()
_SUPPORTED_RECOGNIZERS = {"vosk", "yandex", "google", "openai", "chatgpt"}
_DEFAULT_VOSK_SAMPLE_RATE_HZ = 16_000
_MIN_VOSK_SAMPLE_RATE_HZ = 8_000
_MAX_VOSK_SAMPLE_RATE_HZ = 48_000


def _default(key: str) -> Any:
    current: Any = _VOICE_DEFAULTS
    for part in str(key).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _read_setting(
    settings_manager: Any,
    key: str,
    default: Any = None,
    *,
    expected_type: type | None = None,
) -> Any:
    if settings_manager is None:
        return default

    if isinstance(settings_manager, dict):
        current: Any = settings_manager
        for part in str(key).split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current.get(part)
        return default if current is None else current

    getter = getattr(settings_manager, "get_setting", None)
    if callable(getter):
        try:
            value = getter(key, default, expected_type=expected_type)
            return default if value is None else value
        except TypeError:
            try:
                value = getter(key, default)
                return default if value is None else value
            except TypeError:
                try:
                    value = getter(key)
                    return default if value is None else value
                except Exception:
                    logger.debug("Failed to read voice setting %s", key, exc_info=True)
                    return default
            except Exception:
                logger.debug("Failed to read voice setting %s", key, exc_info=True)
                return default
        except Exception:
            logger.debug("Failed to read voice setting %s", key, exc_info=True)
            return default

    getter = getattr(settings_manager, "get", None)
    if callable(getter):
        try:
            value = getter(key, default)
            return default if value is None else value
        except Exception:
            logger.debug("Failed to read local voice setting %s", key, exc_info=True)
            return default

    return default


def _read_dict(settings_manager: Any, key: str) -> dict[str, Any]:
    value = _read_setting(settings_manager, key, {})
    return value if isinstance(value, dict) else {}


def _normalize_choice(
    value: Any,
    *,
    choices: set[str],
    default: str,
) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in choices else default


def _normalize_recognizer_type(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in _SUPPORTED_RECOGNIZERS:
        return normalized
    return str(_default("voice_recognition.recognizer_type") or "vosk")


def _normalize_vosk_sample_rate(value: Any) -> int:
    try:
        sample_rate = int(value)
    except (TypeError, ValueError):
        return _DEFAULT_VOSK_SAMPLE_RATE_HZ
    if not _MIN_VOSK_SAMPLE_RATE_HZ <= sample_rate <= _MAX_VOSK_SAMPLE_RATE_HZ:
        return _DEFAULT_VOSK_SAMPLE_RATE_HZ
    return sample_rate


def _load_secret(secret_name: str, env_name: str = "") -> str:
    try:
        from utils.secrets_config import secrets
    except ImportError as exc:
        from utils.secret_types import SecretBackendError

        raise SecretBackendError(secret_name, str(exc)) from exc

    # SecretBackendError intentionally propagates. An unavailable keyring must
    # never be interpreted as a missing key and replaced by an environment alias.
    secret_value = str(secrets.get(secret_name, "") or "").strip()
    if secret_value:
        return secret_value

    if env_name:
        return str(os.environ.get(env_name, "") or "").strip()
    return ""


@dataclass(frozen=True)
class VoiceRecognizerRuntimeState:
    recognizer_type: str = str(_default("voice_recognition.recognizer_type") or "vosk")
    yandex_mode: str = str(_default("voice_recognition.yandex.mode") or "sdk")
    yandex_use_backend: bool = bool(
        _default("voice_recognition.yandex.use_backend")
    )
    google_mode: str = str(_default("voice_recognition.google.mode") or "streaming")
    google_use_backend: bool = bool(
        _default("voice_recognition.google.use_backend")
    )
    openai_mode: str = str(
        _default("voice_recognition.openai.mode") or "batch"
    )
    vosk_mode: str = str(_default("voice_recognition.vosk.mode") or "streaming")
    streaming_target_chunk_ms: int = int(
        _default("voice_recognition.streaming.target_chunk_ms") or 400
    )
    recognition_commit_mode: int = 0

    @classmethod
    def load(cls, settings_manager: Any) -> "VoiceRecognizerRuntimeState":
        yandex_settings = _read_dict(settings_manager, "voice_recognition.yandex")
        google_settings = _read_dict(settings_manager, "voice_recognition.google")
        openai_settings = _read_dict(settings_manager, "voice_recognition.openai")
        vosk_settings = _read_dict(settings_manager, "voice_recognition.vosk")
        streaming_settings = _read_dict(settings_manager, "voice_recognition.streaming")
        return cls(
            recognizer_type=_normalize_recognizer_type(
                _read_setting(
                    settings_manager,
                    "voice_recognition.recognizer_type",
                    _default("voice_recognition.recognizer_type"),
                    expected_type=str,
                )
            ),
            yandex_mode=str(
                yandex_settings.get("mode", _default("voice_recognition.yandex.mode"))
                or _default("voice_recognition.yandex.mode")
            ),
            yandex_use_backend=bool(
                yandex_settings.get(
                    "use_backend",
                    _default("voice_recognition.yandex.use_backend"),
                )
            ),
            google_mode=str(
                google_settings.get("mode", _default("voice_recognition.google.mode"))
                or _default("voice_recognition.google.mode")
            ),
            google_use_backend=bool(
                google_settings.get(
                    "use_backend",
                    _default("voice_recognition.google.use_backend"),
                )
            ),
            openai_mode=str(
                openai_settings.get(
                    "mode",
                    _default("voice_recognition.openai.mode"),
                )
                or _default("voice_recognition.openai.mode")
            ),
            vosk_mode=str(
                vosk_settings.get("mode", _default("voice_recognition.vosk.mode"))
                or _default("voice_recognition.vosk.mode")
            ),
            streaming_target_chunk_ms=int(
                streaming_settings.get(
                    "target_chunk_ms",
                    _default("voice_recognition.streaming.target_chunk_ms"),
                )
            ),
            recognition_commit_mode=int(
                _read_setting(
                    settings_manager,
                    "main.recognition_mode",
                    0,
                    expected_type=int,
                )
            ),
        )

    def is_streaming_selected(self) -> bool:
        if self.recognizer_type == "chatgpt":
            return True
        if self.recognizer_type == "vosk":
            return self.vosk_mode == "streaming"
        if self.recognizer_type == "yandex":
            return (not self.yandex_use_backend) and self.yandex_mode == "streaming"
        if self.recognizer_type == "google":
            return (not self.google_use_backend) and self.google_mode == "streaming"
        if self.recognizer_type == "openai":
            return self.openai_mode == "streaming"
        return False

    def uses_backend(self) -> bool:
        if self.recognizer_type == "yandex":
            return self.yandex_use_backend
        if self.recognizer_type == "google":
            return self.google_use_backend
        return False


@dataclass(frozen=True)
class VoiceAnnotationRuntimeSettings:
    recognizer_type: str = str(_default("voice_recognition.recognizer_type") or "vosk")
    max_duration_sec: int = 300
    auto_recognition_enabled: bool = bool(
        _default("voice_annotation.auto_recognition")
    )
    audio_quality: str = str(_default("voice_annotation.audio_quality") or "medium")
    vosk_model_size: str = str(_default("voice_recognition.model_size") or "small")
    streaming_target_chunk_ms: int = int(
        _default("voice_recognition.streaming.target_chunk_ms") or 400
    )
    recognition_commit_mode: int = 0

    @classmethod
    def load(cls, settings_manager: Any) -> "VoiceAnnotationRuntimeSettings":
        selection = VoiceRecognizerRuntimeState.load(settings_manager)
        max_duration_key = (
            f"voice_recognition.{selection.recognizer_type}.max_duration"
            if selection.recognizer_type in _SUPPORTED_RECOGNIZERS
            else ""
        )
        max_duration_default = int(
            _default(f"voice_recognition.{selection.recognizer_type}.max_duration")
            or 300
        )
        return cls(
            recognizer_type=selection.recognizer_type,
            max_duration_sec=max(
                1,
                int(
                    _read_setting(
                        settings_manager,
                        max_duration_key,
                        max_duration_default,
                        expected_type=int,
                    )
                ),
            ),
            auto_recognition_enabled=bool(
                _read_setting(
                    settings_manager,
                    "voice_annotation.auto_recognition",
                    _default("voice_annotation.auto_recognition"),
                    expected_type=bool,
                )
            ),
            audio_quality=str(
                _read_setting(
                    settings_manager,
                    "voice_annotation.audio_quality",
                    _default("voice_annotation.audio_quality"),
                    expected_type=str,
                )
                or _default("voice_annotation.audio_quality")
            ),
            vosk_model_size=str(
                _read_setting(
                    settings_manager,
                    "voice_recognition.model_size",
                    _default("voice_recognition.model_size"),
                    expected_type=str,
                )
                or _default("voice_recognition.model_size")
            ),
            streaming_target_chunk_ms=selection.streaming_target_chunk_ms,
            recognition_commit_mode=selection.recognition_commit_mode,
        )


@dataclass(frozen=True)
class VoiceStreamingRuntimeSettings:
    target_chunk_ms: int = int(
        _default("voice_recognition.streaming.target_chunk_ms") or 400
    )
    single_utterance: bool = bool(
        _default("voice_recognition.streaming.single_utterance")
    )
    interim_results: bool = bool(
        _default("voice_recognition.streaming.interim_results")
    )
    limit_enabled: bool = bool(_default("voice_recognition.streaming.limit_enabled"))
    max_session_seconds: int = int(
        _default("voice_recognition.streaming.max_session_seconds") or 300
    )
    auto_reload_enabled: bool = bool(
        _default("voice_recognition.streaming.auto_reload_enabled")
    )
    soft_session_seconds: int = int(
        _default("voice_recognition.streaming.soft_session_seconds") or 290
    )

    @classmethod
    def load(cls, settings_manager: Any) -> "VoiceStreamingRuntimeSettings":
        streaming_settings = _read_dict(settings_manager, "voice_recognition.streaming")
        return cls(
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
        )


@dataclass(frozen=True)
class OpenAIRecognizerRuntimeSettings:
    model: str = str(_default("voice_recognition.openai.model") or "whisper-1")
    mode: str = str(_default("voice_recognition.openai.mode") or "batch")
    realtime_model: str = str(
        _default("voice_recognition.openai.realtime_model")
        or "gpt-live-transcribe"
    )
    realtime_delay: str = str(
        _default("voice_recognition.openai.realtime_delay") or "high"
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
    language: str = str(_default("voice_recognition.openai.language") or "auto")
    use_separate_key: bool = bool(
        _default("voice_recognition.openai.use_separate_key")
    )
    voice_api_key_override: str = ""
    api_key: str = ""
    provider_api_key: str = ""
    api_base: str = str(_default("voice_recognition.openai.api_base") or "")
    api_version: str = str(_default("voice_recognition.openai.api_version") or "")
    custom_llm_provider: str = str(
        _default("voice_recognition.openai.custom_llm_provider") or ""
    )
    max_retries: int = int(_default("voice_recognition.openai.max_retries") or 0)

    @classmethod
    def load(cls, settings_manager: Any) -> "OpenAIRecognizerRuntimeSettings":
        from voice_control.session.adapters.openai import (
            normalize_openai_hint_values,
            normalize_openai_realtime_transcription_model,
        )
        from voice_control.utils.openai_speech import (
            is_openai_transcription_model,
            resolve_litellm_provider_api_key,
            resolve_openai_voice_api_key,
        )

        settings = _read_dict(settings_manager, "voice_recognition.openai")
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
        uses_openai_model = is_openai_transcription_model(model)
        provider_api_key = ""
        if not uses_openai_model:
            provider_key_resolution = resolve_litellm_provider_api_key(
                model_id=model,
                custom_llm_provider=custom_llm_provider,
                override_key=str(settings.get("provider_api_key", "") or ""),
            )
            provider_api_key = provider_key_resolution.api_key
        use_separate_key = bool(
            settings.get(
                "use_separate_key",
                _default("voice_recognition.openai.use_separate_key"),
            )
        )
        voice_key_resolution = resolve_openai_voice_api_key(
            use_separate_key=use_separate_key,
            override_key=str(settings.get("voice_api_key_override", "") or ""),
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
            realtime_final_review=_normalize_choice(
                settings.get(
                    "realtime_final_review",
                    _default("voice_recognition.openai.realtime_final_review"),
                ),
                choices={"off", "suspicious", "always"},
                default="suspicious",
            ),
            realtime_final_model=str(
                settings.get(
                    "realtime_final_model",
                    _default("voice_recognition.openai.realtime_final_model"),
                )
                or "gpt-transcribe"
            ).strip(),
            language=str(
                settings.get("language", _default("voice_recognition.openai.language"))
                or _default("voice_recognition.openai.language")
            ),
            use_separate_key=use_separate_key,
            voice_api_key_override=(
                voice_key_resolution.api_key if use_separate_key else ""
            ),
            api_key=str(voice_key_resolution.api_key or ""),
            provider_api_key=provider_api_key,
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
        )

    def to_loader_config(self) -> dict[str, Any]:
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
class GoogleRecognizerRuntimeSettings:
    google_credentials_path: str = str(
        _default("voice_recognition.google.google_credentials_path") or ""
    )
    language: str = str(_default("voice_recognition.google.language") or "ru-RU")
    model: str = str(_default("voice_recognition.google.model") or "default")
    sample_rate: int = int(_default("voice_recognition.google.sample_rate") or 16000)
    mode: str = str(_default("voice_recognition.google.mode") or "streaming")
    use_backend: bool = bool(_default("voice_recognition.google.use_backend"))

    @classmethod
    def load(cls, settings_manager: Any) -> "GoogleRecognizerRuntimeSettings":
        settings = _read_dict(settings_manager, "voice_recognition.google")
        return cls(
            google_credentials_path=str(
                settings.get(
                    "google_credentials_path",
                    _default("voice_recognition.google.google_credentials_path"),
                )
                or _default("voice_recognition.google.google_credentials_path")
            ),
            language=str(
                settings.get("language", _default("voice_recognition.google.language"))
                or _default("voice_recognition.google.language")
            ),
            model=str(
                settings.get("model", _default("voice_recognition.google.model"))
                or _default("voice_recognition.google.model")
            ),
            sample_rate=int(
                settings.get(
                    "sample_rate",
                    _default("voice_recognition.google.sample_rate"),
                )
                or _default("voice_recognition.google.sample_rate")
            ),
            mode=str(
                settings.get("mode", _default("voice_recognition.google.mode"))
                or _default("voice_recognition.google.mode")
            ),
            use_backend=bool(
                settings.get(
                    "use_backend",
                    _default("voice_recognition.google.use_backend"),
                )
            ),
        )

    def to_loader_config(self) -> dict[str, Any]:
        return {
            "google_credentials_path": self.google_credentials_path,
            "language": self.language,
            "model": self.model,
            "sample_rate": self.sample_rate,
            "mode": self.mode,
            "use_backend": self.use_backend,
        }


@dataclass(frozen=True)
class YandexRecognizerRuntimeSettings:
    mode: str = str(_default("voice_recognition.yandex.mode") or "sdk")
    use_backend: bool = bool(_default("voice_recognition.yandex.use_backend"))
    auth_method: str = str(_default("voice_recognition.yandex.auth_method") or "api")
    language_code: str = str(
        _default("voice_recognition.yandex.language_code") or "ru-RU"
    )
    model: str = str(_default("voice_recognition.yandex.model") or "general")
    audio_format: str = str(_default("voice_recognition.yandex.audio_format") or "lpcm")
    sample_rate_hertz: int = int(
        _default("voice_recognition.yandex.sample_rate_hertz") or 16000
    )
    api_key: str = ""
    iam_token: str = ""
    folder_id: str = ""

    @classmethod
    def load(cls, settings_manager: Any) -> "YandexRecognizerRuntimeSettings":
        settings = _read_dict(settings_manager, "voice_recognition.yandex")
        api_key = _load_secret("YANDEX_API_KEY", "YANDEX_API_KEY")
        iam_token = _load_secret("YANDEX_IAM_TOKEN", "YC_IAM_TOKEN")
        folder_id = _load_secret("YANDEX_FOLDER_ID", "YANDEX_FOLDER_ID")
        auth_method = str(
            settings.get(
                "auth_method",
                _default("voice_recognition.yandex.auth_method"),
            )
            or ""
        ).strip()
        if not auth_method:
            auth_method = "iam" if (not api_key and iam_token) else "api"
        return cls(
            mode=str(
                settings.get("mode", _default("voice_recognition.yandex.mode"))
                or _default("voice_recognition.yandex.mode")
            ),
            use_backend=bool(
                settings.get(
                    "use_backend",
                    _default("voice_recognition.yandex.use_backend"),
                )
            ),
            auth_method=auth_method,
            language_code=str(
                settings.get(
                    "language_code",
                    _default("voice_recognition.yandex.language_code"),
                )
                or _default("voice_recognition.yandex.language_code")
            ),
            model=str(
                settings.get("model", _default("voice_recognition.yandex.model"))
                or _default("voice_recognition.yandex.model")
            ),
            audio_format=str(
                settings.get(
                    "audio_format",
                    _default("voice_recognition.yandex.audio_format"),
                )
                or _default("voice_recognition.yandex.audio_format")
            ),
            sample_rate_hertz=int(
                settings.get(
                    "sample_rate_hertz",
                    _default("voice_recognition.yandex.sample_rate_hertz"),
                )
                or _default("voice_recognition.yandex.sample_rate_hertz")
            ),
            api_key=api_key,
            iam_token=iam_token,
            folder_id=folder_id,
        )

    def has_required_local_credentials(self) -> bool:
        if self.use_backend:
            return True
        if self.auth_method == "iam":
            return bool(self.iam_token)
        return bool(self.api_key)

    def requires_folder_id(self) -> bool:
        return self.auth_method == "iam" and bool(self.iam_token) and not bool(
            self.folder_id
        )

    def to_loader_config(self, audio_quality: str) -> dict[str, Any]:
        audio_format = self.audio_format
        sample_rate = self.sample_rate_hertz

        if audio_quality == "low":
            audio_format = "lpcm"
            sample_rate = 8000
        elif audio_quality == "high":
            audio_format = "oggopus"
            sample_rate = 48000

        return {
            "api_key": self.api_key,
            "iam_token": self.iam_token,
            "folder_id": self.folder_id,
            "language_code": self.language_code,
            "model": self.model,
            "audio_format_hint": audio_format,
            "sample_rate_hertz": sample_rate,
        }


@dataclass(frozen=True)
class VoskRecognizerRuntimeSettings:
    model_path: str = str(_default("voice_recognition.vosk.model_path") or "")
    language: str = str(_default("voice_recognition.vosk.language") or "ru")
    sample_rate: int = _normalize_vosk_sample_rate(
        _default("voice_recognition.vosk.sample_rate")
    )
    mode: str = str(_default("voice_recognition.vosk.mode") or "streaming")
    punctuation_enabled: bool = bool(
        _default("voice_recognition.vosk.punctuation_enabled")
    )
    punctuation_model_path: str = str(
        _default("voice_recognition.vosk.punctuation_model_path") or ""
    )

    @classmethod
    def load(cls, settings_manager: Any) -> "VoskRecognizerRuntimeSettings":
        settings = _read_dict(settings_manager, "voice_recognition.vosk")
        model_path = str(
            settings.get("model_path", _default("voice_recognition.vosk.model_path"))
            or _default("voice_recognition.vosk.model_path")
        )
        punctuation_model_path = str(
            settings.get(
                "punctuation_model_path",
                _default("voice_recognition.vosk.punctuation_model_path"),
            )
            or _default("voice_recognition.vosk.punctuation_model_path")
        )
        return cls(
            model_path=resolve_vosk_model_path(model_path),
            language=str(
                settings.get("language", _default("voice_recognition.vosk.language"))
                or _default("voice_recognition.vosk.language")
            ),
            sample_rate=_normalize_vosk_sample_rate(
                settings.get(
                    "sample_rate",
                    _default("voice_recognition.vosk.sample_rate"),
                )
            ),
            mode=str(
                settings.get("mode", _default("voice_recognition.vosk.mode"))
                or _default("voice_recognition.vosk.mode")
            ),
            punctuation_enabled=bool(
                settings.get(
                    "punctuation_enabled",
                    _default("voice_recognition.vosk.punctuation_enabled"),
                )
            ),
            punctuation_model_path=resolve_vosk_model_path(punctuation_model_path),
        )

    def to_loader_config(self) -> dict[str, Any]:
        return {
            "model_path": self.model_path,
            "language": self.language,
            "sample_rate": self.sample_rate,
            "punctuation_enabled": self.punctuation_enabled,
            "punctuation_model_path": self.punctuation_model_path,
        }
