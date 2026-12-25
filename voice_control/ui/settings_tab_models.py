"""Typed models and persistence helpers for voice recognizer settings UI."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from contextlib import nullcontext
from typing import Any, Mapping

from voice_control.settings_defaults import get_voice_control_default_settings
from screph_process.messages import translate


logger = logging.getLogger(__name__)

_VOICE_DEFAULTS = get_voice_control_default_settings()
_DEFAULT_RECOGNIZER_TYPE = str(
    _VOICE_DEFAULTS.get("voice_recognition", {}).get("recognizer_type", "vosk")
)


@dataclass(frozen=True)
class VoiceRecognizerSelectionViewModel:
    recognizer_type: str = _DEFAULT_RECOGNIZER_TYPE
    notice_title: str | None = None
    notice_message: str | None = None

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        available_types: tuple[str, ...],
    ) -> "VoiceRecognizerSelectionViewModel":
        recognizer_type = settings_manager.get_setting(
            "voice_recognition.recognizer_type",
            _DEFAULT_RECOGNIZER_TYPE,
            expected_type=str,
        )
        normalized = str(recognizer_type or _DEFAULT_RECOGNIZER_TYPE).strip()
        if not normalized:
            normalized = _DEFAULT_RECOGNIZER_TYPE

        if normalized == "google_web":
            fallback = _select_available_recognizer(available_types)
            return cls(
                recognizer_type=fallback,
                notice_title=translate("VoiceMessages", "Google Web больше не поддерживается"),
                notice_message=(
                    translate(
                        "VoiceMessages",
                        "Google Web распознавание больше не поддерживается и отключено. "
                        "Используется распознаватель '{fallback}'.",
                    ).format(fallback=fallback)
                ),
            )

        if normalized not in available_types:
            fallback = _select_available_recognizer(available_types)
            return cls(
                recognizer_type=fallback,
                notice_title=translate("VoiceMessages", "Недоступный распознаватель"),
                notice_message=(
                    translate(
                        "VoiceMessages",
                        "Сохраненный тип распознавателя '{normalized}' недоступен. "
                        "Используется '{fallback}'.",
                    ).format(normalized=normalized, fallback=fallback)
                ),
            )

        return cls(recognizer_type=normalized)


class VoiceRecognizerSettingsTabService:
    """Persistence orchestration for the recognizer settings parent tab."""

    def __init__(self, settings_manager: Any) -> None:
        self._settings_manager = settings_manager

    def load_selection(
        self,
        *,
        available_types: tuple[str, ...],
    ) -> VoiceRecognizerSelectionViewModel:
        return VoiceRecognizerSelectionViewModel.load(
            self._settings_manager,
            available_types=available_types,
        )

    def persist_selection(self, recognizer_type: str) -> bool:
        return bool(
            self._settings_manager.set_setting(
                "voice_recognition.recognizer_type",
                recognizer_type,
            )
        )

    def save_active_widget_settings(
        self,
        recognizer_type: str,
        widget: Any | None,
    ) -> None:
        transaction_factory = getattr(
            self._settings_manager,
            "transaction",
            None,
        )
        transaction = (
            transaction_factory()
            if callable(transaction_factory)
            else nullcontext()
        )
        with transaction:
            if widget is None:
                raise ValueError(f"No settings widget for recognizer type '{recognizer_type}'")

            saver = getattr(widget, "save_specific_settings", None)
            if not callable(saver):
                raise TypeError(
                    f"Settings widget for '{recognizer_type}' must implement "
                    "save_specific_settings(settings_manager)."
                )
            if saver(self._settings_manager) is False:
                raise RuntimeError("Voice settings backend declined provider settings.")
            if not self.persist_selection(recognizer_type):
                raise RuntimeError(
                    "Voice settings backend declined recognizer selection."
                )
        flush = getattr(self._settings_manager, "flush_pending_save", None)
        if callable(flush) and flush() is False:
            raise RuntimeError("Voice settings backend could not flush changes.")
        logger.info(
            "Specific settings for '%s' were saved by the widget method.",
            recognizer_type,
        )

    def load_all_widget_settings(self, settings_widgets: Mapping[str, Any]) -> None:
        for recognizer_type, widget in settings_widgets.items():
            self.load_widget_settings(recognizer_type, widget)

    def load_widget_settings(self, recognizer_type: str, widget: Any) -> None:
        loader = getattr(widget, "load_specific_settings", None)
        if not callable(loader):
            raise TypeError(
                f"Settings widget for '{recognizer_type}' must implement "
                "load_specific_settings(settings_manager)."
            )
        loader(self._settings_manager)
        logger.info(
            "Specific settings for '%s' were loaded by the widget method.",
            recognizer_type,
        )


class VoiceMainSettingsService:
    """Small persistence adapter for the voice main settings tab."""

    def __init__(self, settings_manager: Any) -> None:
        self._settings_manager = settings_manager

    def apply(self, payload: Mapping[str, Any]) -> bool:
        return bool(self._settings_manager.update_settings(dict(payload)))


def _select_available_recognizer(available_types: tuple[str, ...]) -> str:
    if _DEFAULT_RECOGNIZER_TYPE in available_types:
        return _DEFAULT_RECOGNIZER_TYPE
    if available_types:
        return available_types[0]
    return _DEFAULT_RECOGNIZER_TYPE
