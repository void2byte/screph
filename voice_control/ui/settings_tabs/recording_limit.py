"""Shared helpers for provider-specific recording duration controls."""

from __future__ import annotations

from PySide6.QtWidgets import QFormLayout, QLabel, QSpinBox, QWidget

from settings_modules.settings_manager import SettingsManager

DEFAULT_MAX_RECORDING_DURATION_SEC = 300
MIN_MAX_RECORDING_DURATION_SEC = 10
MAX_MAX_RECORDING_DURATION_SEC = 3600


def _clamp_duration(value: int) -> int:
    return max(
        MIN_MAX_RECORDING_DURATION_SEC,
        min(MAX_MAX_RECORDING_DURATION_SEC, int(value)),
    )


def add_recording_limit_row(
    owner: QWidget,
    form_layout: QFormLayout,
    *,
    default_seconds: int = DEFAULT_MAX_RECORDING_DURATION_SEC,
) -> None:
    spin = QSpinBox(owner)
    spin.setRange(MIN_MAX_RECORDING_DURATION_SEC, MAX_MAX_RECORDING_DURATION_SEC)
    spin.setSingleStep(30)
    spin.setValue(_clamp_duration(default_seconds))

    label = QLabel(owner)
    owner.recording_max_duration_spin = spin
    owner.label_recording_max_duration = label
    form_layout.addRow(label, spin)
    retranslate_recording_limit_row(owner)


def retranslate_recording_limit_row(owner: QWidget) -> None:
    label = getattr(owner, "label_recording_max_duration", None)
    spin = getattr(owner, "recording_max_duration_spin", None)
    if label is None or spin is None:
        return
    label.setText(owner.tr("Макс. длительность записи:"))
    spin.setSuffix(owner.tr(" сек"))
    spin.setToolTip(
        owner.tr(
            "Максимальная длительность одной записи перед автоматической остановкой."
        )
    )


def load_recording_limit(
    owner: QWidget,
    settings_manager: SettingsManager,
    recognizer_type: str,
    *,
    default_seconds: int = DEFAULT_MAX_RECORDING_DURATION_SEC,
) -> None:
    spin = getattr(owner, "recording_max_duration_spin", None)
    if spin is None:
        return
    value = settings_manager.get_setting(
        f"voice_recognition.{recognizer_type}.max_duration",
        default_seconds,
        expected_type=int,
    )
    spin.setValue(_clamp_duration(value or default_seconds))


def save_recording_limit(
    settings_manager: SettingsManager,
    recognizer_type: str,
    value: int,
) -> int:
    normalized = _clamp_duration(value)
    settings_manager.update_settings(
        {
            "voice_recognition": {
                recognizer_type: {
                    "max_duration": normalized,
                }
            },
        }
    )
    return normalized
