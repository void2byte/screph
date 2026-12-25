"""Selector-owned policy for automatic voice annotation requests."""

from __future__ import annotations

from typing import Any


VOICE_ANNOTATION_AUTOSTART_SETTING_KEY = (
    "selection.voice_annotation_autostart_enabled"
)
DEFAULT_VOICE_ANNOTATION_AUTOSTART_ENABLED = True


def voice_annotation_autostart_enabled(settings_manager: Any) -> bool:
    """Return whether canvas actions may open Voice Annotation automatically."""

    return bool(
        settings_manager.get_setting(
            VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
            DEFAULT_VOICE_ANNOTATION_AUTOSTART_ENABLED,
            expected_type=bool,
        )
    )
