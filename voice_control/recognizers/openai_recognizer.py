"""OpenAI Speech recognizer for voice_control."""

from __future__ import annotations

import io
import hashlib
import logging
import os
import time
import wave
from typing import Any, Dict, List, Union

from voice_control.recognizers.base_recognizer import BaseRecognizer
from voice_control.utils.openai_speech import (
    get_litellm_provider_id,
    is_openai_transcription_model,
    list_visible_openai_speech_models,
    normalize_openai_transcription_language,
    resolve_litellm_provider_api_key,
    resolve_openai_speech_model,
    resolve_openai_voice_api_key,
    to_litellm_transcription_model,
)
from voice_control.utils.litellm_connection_probe import (
    classify_litellm_connection_error,
)
from voice_control.utils.litellm_transcription_usage import (
    LiteLLMTranscriptionUsageEvent,
    LiteLLMTranscriptionUsageStore,
)
from voice_control.utils.litellm_logging import suppress_litellm_payload_logging
from screph_process.messages import translate

logger = logging.getLogger(__name__)


def _api_key_fingerprint(value: str | None) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return "missing"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


class OpenAISpeechRecognizer(BaseRecognizer):
    """Cloud speech recognizer backed by LiteLLM audio transcription."""

    def __init__(self, config: Dict[str, Any]):
        self.config = dict(config or {})
        super().__init__(self.config)

        self.language = normalize_openai_transcription_language(
            self.config.get("language", "auto")
        )
        self.requested_model = str(
            self.config.get("model", "whisper-1") or "whisper-1"
        ).strip()
        self.use_separate_key = bool(self.config.get("use_separate_key", False))
        self._override_key = str(
            self.config.get("voice_api_key_override", "") or ""
        ).strip()
        self.timeout_s = float(self.config.get("timeout_s", 60.0) or 60.0)
        self.max_retries = int(self.config.get("max_retries", 0) or 0)
        self.api_base = str(self.config.get("api_base", "") or "").strip() or None
        self.api_version = (
            str(self.config.get("api_version", "") or "").strip() or None
        )
        self.custom_llm_provider = (
            str(self.config.get("custom_llm_provider", "") or "").strip() or None
        )
        self.provider_api_key = str(
            self.config.get("provider_api_key", "") or ""
        ).strip()
        self.parent_widget = self.config.get("parent_widget")
        self.usage_store = LiteLLMTranscriptionUsageStore()

        primary_target = self._resolve_cloud_target(self.requested_model)
        self.uses_openai_credentials = bool(primary_target["uses_openai_credentials"])
        self.provider_id = str(primary_target["provider_id"] or "")
        self.visible_models = list(primary_target["visible_models"])
        self.api_key = (
            str(primary_target["api_key"] or "").strip() or None
        )
        self.api_key_source = str(primary_target["api_key_source"] or "missing")
        self.model = str(primary_target["model"] or "").strip()
        logger.info(
            "OpenAI Speech recognizer resolved: requested_model=%s, runtime_model=%s, "
            "provider_id=%s, key_source=%s, has_key=%s, key_fingerprint=%s",
            self.requested_model,
            self.model,
            self.provider_id or "openai",
            self.api_key_source,
            bool(self.api_key),
            _api_key_fingerprint(self.api_key),
        )

    def _resolve_cloud_target(self, requested_model: str) -> dict[str, Any]:
        model_id = str(requested_model or "").strip()
        if not model_id:
            raise ValueError("Speech model is not configured")

        custom_llm_provider = str(self.custom_llm_provider or "")
        provider_id = get_litellm_provider_id(
            model_id,
            custom_llm_provider=custom_llm_provider,
        )
        uses_openai_credentials = is_openai_transcription_model(model_id)
        visible_models: list[str] = []
        api_key = str(self.provider_api_key or "").strip() or None  # pragma: allowlist secret
        api_key_source = (  # pragma: allowlist secret
            "provider_override" if api_key else "missing"
        )
        resolved_model = model_id

        if uses_openai_credentials:
            key_resolution = resolve_openai_voice_api_key(
                use_separate_key=self.use_separate_key,
                override_key=self._override_key,
            )
            api_key = key_resolution.api_key
            api_key_source = key_resolution.source
            if not api_key:
                logger.error(
                    "OpenAI Speech key is missing: use_separate_key=%s, "
                    "override_present=%s, requested_model=%s, provider_id=%s",
                    self.use_separate_key,
                    bool(self._override_key),
                    model_id,
                    provider_id,
                )
                raise ValueError(
                    "OpenAI API key is not configured for voice recognition"
                )

            visible_models, error_message = list_visible_openai_speech_models(api_key)
            if error_message:
                raise ValueError(error_message)

            resolved_model = resolve_openai_speech_model(model_id, visible_models)
            if not resolved_model:
                raise ValueError(
                    f"Requested OpenAI speech model '{model_id}' is not visible for this key"
                )
        else:
            provider_key_resolution = resolve_litellm_provider_api_key(
                model_id=model_id,
                custom_llm_provider=custom_llm_provider,
                override_key=self.provider_api_key,
            )
            api_key = str(provider_key_resolution.api_key or "").strip() or None
            api_key_source = provider_key_resolution.source

        model = to_litellm_transcription_model(resolved_model)
        if not model:
            raise ValueError("Speech model is not configured")

        return {
            "requested_model": model_id,
            "resolved_model": resolved_model,
            "model": model,
            "provider_id": provider_id,
            "api_key": api_key,
            "api_key_source": api_key_source,
            "uses_openai_credentials": uses_openai_credentials,
            "visible_models": visible_models,
        }

    def _build_runtime_error_message(
        self, exc: Exception, target: dict[str, Any] | None = None
    ) -> tuple[str, str]:
        status, detail = classify_litellm_connection_error(exc)
        status_code = getattr(exc, "status_code", None)
        provider_label = str(
            (target or {}).get("provider_id", self.provider_id) or "openai"
        ).strip() or "openai"
        model_label = str(
            (target or {}).get("model", self.model) or self.requested_model or ""
        ).strip() or "unknown"
        if status_code:
            message = (
                f"Speech transcription failed "
                f"[status={status}, provider={provider_label}, model={model_label}, http={status_code}]."
            )
        else:
            message = (
                f"Speech transcription failed "
                f"[status={status}, provider={provider_label}, model={model_label}]."
            )
        if detail:
            message = f"{message} {detail}"
        return status, message

    def _transcribe_payload(
        self,
        *,
        file_name: str,
        file_bytes: bytes,
        content_type: str,
        target: dict[str, Any],
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if not file_bytes:
            return []

        started = time.perf_counter()
        logger.info(
            "OpenAI Speech transcription request: provider_id=%s, model=%s, "
            "key_source=%s, key_fingerprint=%s",
            str(target.get("provider_id") or "openai"),
            str(target.get("model") or self.model),
            str(target.get("api_key_source") or self.api_key_source),
            _api_key_fingerprint(target.get("api_key")),
        )
        try:
            request_kwargs: dict[str, Any] = {
                "model": target["model"],
                "file": (file_name, file_bytes, content_type),
                "timeout": self.timeout_s,
            }
            if self.language:
                request_kwargs["language"] = self.language
            if target.get("api_key"):
                request_kwargs["api_key"] = target["api_key"]
            if self.api_base:
                request_kwargs["api_base"] = self.api_base
            if self.api_version:
                request_kwargs["api_version"] = self.api_version
            if self.max_retries > 0:
                request_kwargs["max_retries"] = self.max_retries
            if self.custom_llm_provider:
                request_kwargs["custom_llm_provider"] = self.custom_llm_provider

            with suppress_litellm_payload_logging():
                from litellm import transcription

                response = transcription(
                    **request_kwargs,
                )
        except Exception as exc:
            error_status, message = self._build_runtime_error_message(exc, target)
            self._append_usage_event(
                status="error",
                provider_id=str(target.get("provider_id") or ""),
                model=str(target.get("model") or ""),
                latency_ms=int((time.perf_counter() - started) * 1000),
                error_code=error_status,
            )
            raise RuntimeError(message)

        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = self._extract_transcription_usage(response)
        self._append_usage_event(
            status="ok",
            provider_id=str(target.get("provider_id") or ""),
            model=str(target.get("model") or ""),
            duration_seconds=usage["duration_seconds"],
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            total_tokens=usage["total_tokens"],
            cost_usd=self._extract_transcription_cost(response),
            latency_ms=latency_ms,
        )

        text = str(
            getattr(response, "text", None)
            or (
                response.get("text")
                if isinstance(response, dict)
                else ""
            )
            or ""
        ).strip()
        if not text:
            return []

        return [{"text": text, "confidence": 1.0, "words": []}]

    def _append_usage_event(
        self,
        *,
        status: str,
        provider_id: str,
        model: str,
        duration_seconds: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float | None = None,
        latency_ms: int = 0,
        error_code: str = "",
    ) -> None:
        try:
            self.usage_store.append(
                LiteLLMTranscriptionUsageEvent(
                    timestamp=time.time(),
                    provider_id=str(provider_id or ""),
                    model=str(model or ""),
                    duration_seconds=int(duration_seconds or 0),
                    input_tokens=int(input_tokens or 0),
                    output_tokens=int(output_tokens or 0),
                    total_tokens=int(total_tokens or 0),
                    cost_usd=cost_usd,
                    latency_ms=int(latency_ms or 0),
                    status=str(status or "ok"),
                    error_code=str(error_code or ""),
                )
            )
        except Exception:
            logger.debug("Failed to append LiteLLM transcription usage", exc_info=True)

    @staticmethod
    def _extract_transcription_usage(response: Any) -> dict[str, int]:
        usage = _get_attr_or_item(response, "usage", None) or {}
        usage_type = str(_get_attr_or_item(usage, "type", "") or "").strip().lower()
        if usage_type == "duration":
            return {
                "duration_seconds": _to_int(_get_attr_or_item(usage, "seconds", 0)),
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
            }
        return {
            "duration_seconds": 0,
            "input_tokens": _to_int(_get_attr_or_item(usage, "input_tokens", 0)),
            "output_tokens": _to_int(_get_attr_or_item(usage, "output_tokens", 0)),
            "total_tokens": _to_int(_get_attr_or_item(usage, "total_tokens", 0)),
        }

    @staticmethod
    def _extract_transcription_cost(response: Any) -> float | None:
        hidden = _get_attr_or_item(response, "_hidden_params", {}) or {}
        for key in ("response_cost", "cost"):
            value = _get_attr_or_item(hidden, key, None)
            if value is not None:
                try:
                    return float(value)
                except Exception:
                    pass
        value = _get_attr_or_item(response, "response_cost", None)
        if value is not None:
            try:
                return float(value)
            except Exception:
                return None
        return None

    @staticmethod
    def _normalize_recognition_result(
        result: Any,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            results = result.get("results")
            if isinstance(results, list):
                return results
            text = str(result.get("text", "") or "").strip()
            if text:
                return [
                    {
                        "text": text,
                        "confidence": float(result.get("confidence", 1.0) or 1.0),
                        "words": list(result.get("words") or []),
                    }
                ]
        return []

    def _show_runtime_error_dialog(self, error_message: str) -> None:
        try:
            from PySide6.QtCore import QCoreApplication, QThread
            from PySide6.QtWidgets import QApplication, QMessageBox

            app = QApplication.instance()
            if app is None:
                return
            try:
                app_thread = app.thread()
                if app_thread is not None and QThread.currentThread() is not app_thread:
                    logger.warning(
                        "OpenAI speech runtime error dialog requested from non-GUI thread; "
                        "caller-owned recognition error UI will handle the visible error."
                    )
                    return
            except Exception:
                logger.debug(
                    "Failed to verify Qt thread before showing OpenAI speech error dialog",
                    exc_info=True,
                )
            if self.parent_widget is None:
                logger.warning(
                    "OpenAI speech runtime error dialog requested without an explicit "
                    "parent widget; caller-owned recognition error UI will handle the "
                    "visible error."
                )
                return
            parent = self.parent_widget
            msg_box = QMessageBox(parent)
            msg_box.setIcon(QMessageBox.Icon.Critical)
            msg_box.setWindowTitle(
                QCoreApplication.translate(
                    "OpenAISpeechRecognizer", "Ошибка распознавания речи"
                )
            )
            msg_box.setText(
                QCoreApplication.translate(
                    "OpenAISpeechRecognizer",
                    "Не удалось распознать речь через OpenAI Speech / LiteLLM.",
                )
            )
            msg_box.setInformativeText(
                QCoreApplication.translate(
                    "OpenAISpeechRecognizer",
                    "Проверьте модель, ключи и параметры поставщика распознавания речи в настройках.",
                )
            )
            msg_box.setDetailedText(str(error_message or "").strip())
            open_settings_btn = msg_box.addButton(
                translate("VoiceMessages", "Открыть настройки"), QMessageBox.ButtonRole.AcceptRole
            )
            msg_box.addButton(QMessageBox.StandardButton.Close)
            msg_box.setDefaultButton(open_settings_btn)
            from ui_common.non_blocking_dialogs import show_non_blocking_action_message

            show_non_blocking_action_message(
                msg_box, {open_settings_btn: self._open_openai_settings}
            )
        except Exception:
            logger.warning("Failed to show OpenAI runtime error dialog", exc_info=True)

    def _open_openai_settings(self) -> None:
        for candidate in self._iter_settings_hosts():
            open_openai = getattr(candidate, "open_openai_settings", None)
            if callable(open_openai):
                open_openai()
                return
            open_settings = getattr(candidate, "open_settings_dialog", None)
            if callable(open_settings):
                open_settings()
                return
            recognizer_type_combo = getattr(candidate, "recognizer_type_combo", None)
            settings_pages = getattr(candidate, "settings_pages", None)
            stacked_widget = getattr(candidate, "stacked_widget", None)
            if recognizer_type_combo and isinstance(settings_pages, dict) and stacked_widget:
                index = recognizer_type_combo.findData("openai")
                if index != -1:
                    recognizer_type_combo.setCurrentIndex(index)
                page = settings_pages.get("openai")
                if page is not None:
                    stacked_widget.setCurrentWidget(page)
                    return

    def _iter_settings_hosts(self):
        seen: set[int] = set()
        current = self.parent_widget
        while current is not None:
            identity = id(current)
            if identity not in seen:
                seen.add(identity)
                yield current
            current = current.parent() if hasattr(current, "parent") else None

        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            active_window = app.activeWindow() if app is not None else None
        except Exception:
            active_window = None
        current = active_window
        while current is not None:
            identity = id(current)
            if identity not in seen:
                seen.add(identity)
                yield current
            current = current.parent() if hasattr(current, "parent") else None

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            if not file_path or not os.path.exists(file_path):
                return []
            with open(file_path, "rb") as audio_file:
                file_bytes = audio_file.read()
            file_name = os.path.basename(file_path) or "audio.wav"
            content_type = (
                "audio/wav" if str(file_name).lower().endswith(".wav") else "application/octet-stream"
            )
            return self._transcribe_payload(
                file_name=file_name,
                file_bytes=file_bytes,
                content_type=content_type,
                target=self._resolve_cloud_target(self.requested_model),
            )
        except Exception as exc:
            logger.error("OpenAI speech file recognition failed: %s", exc)
            self._show_runtime_error_dialog(str(exc))
            raise

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int,
        channels: int,
        sample_width: int,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            if not audio_data:
                return []

            wav_buffer = io.BytesIO()
            with wave.open(wav_buffer, "wb") as wav_file:
                wav_file.setnchannels(int(channels or 1))
                wav_file.setsampwidth(int(sample_width or 2))
                wav_file.setframerate(int(sample_rate or 16000))
                wav_file.writeframes(audio_data)

            wav_bytes = wav_buffer.getvalue()
            return self._transcribe_payload(
                file_name="audio.wav",
                file_bytes=wav_bytes,
                content_type="audio/wav",
                target=self._resolve_cloud_target(self.requested_model),
            )
        except Exception as exc:
            logger.error("OpenAI speech in-memory recognition failed: %s", exc)
            self._show_runtime_error_dialog(str(exc))
            raise

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        return [
            {"code": "auto", "name": "Auto"},
            {"code": "ru", "name": "Russian"},
            {"code": "en", "name": "English"},
            {"code": "de", "name": "German"},
            {"code": "fr", "name": "French"},
            {"code": "es", "name": "Spanish"},
        ]

    @staticmethod
    def get_available_models(language_code: str = "") -> List[Dict[str, str]]:
        del language_code
        return []

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "model": {"type": "string", "default": "whisper-1"},
                "language": {"type": "string", "default": "auto"},
                "use_separate_key": {"type": "boolean", "default": False},
            },
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        return {
            "format": "wav",
            "sample_rate_hz": 16000,
            "channels": 1,
            "encoding": "pcm_s16le",
        }


def _get_attr_or_item(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0
