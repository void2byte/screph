"""Selector-owned microphone pre-warm policy."""

from __future__ import annotations

MICROPHONE_PREWARM_DISABLED = "disabled"
MICROPHONE_PREWARM_SELECTION_START = "selection_start"
MICROPHONE_PREWARM_VOICE_UI_REQUESTED = "voice_ui_requested"

MICROPHONE_PREWARM_MODES = (
    MICROPHONE_PREWARM_DISABLED,
)

DEFAULT_MICROPHONE_PREWARM_MODE = MICROPHONE_PREWARM_DISABLED
MICROPHONE_PREWARM_SETTING_KEY = "selection.voice_microphone_prewarm_mode"


def normalize_microphone_prewarm_mode(_value: object) -> str:
    """Quarantine legacy values until pre-warm is owned by MicLease."""

    return MICROPHONE_PREWARM_DISABLED
