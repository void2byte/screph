"""Settings of the current process for saved work that runs without a window.

Windows and entry points pass their manager explicitly. A saved OCR or sequence
step can also start with no composition above it (a bot, a published project),
and then reads the persisted preferences of this process here. The consumers are
listed in ``tests/test_settings_singleton_allowlist.py``.
"""

from __future__ import annotations

from .settings_manager import SettingsManager


def process_settings_manager() -> SettingsManager:
    return SettingsManager.instance()
