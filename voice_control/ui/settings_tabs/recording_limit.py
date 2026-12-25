"""Shared helpers for provider-specific recording duration controls."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFormLayout, QLabel, QSpinBox, QWidget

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
    label.setText(QCoreApplication.translate("RecordingLimit", "Макс. длительность записи:"))
    spin.setSuffix(QCoreApplication.translate("RecordingLimit", " сек"))
    spin.setToolTip(
        QCoreApplication.translate(
            "RecordingLimit",
            "Максимальная длительность одной записи перед автоматической остановкой."
        )
    )
