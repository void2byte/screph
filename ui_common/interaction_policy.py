"""Read the shared interaction preference from the GUI host settings."""

from __future__ import annotations


def is_simplified_mode(settings=None) -> bool:
    """Use injected settings or the application host; unattached hosts stay full.

    Read on each interaction so switching the preference applies immediately.
    Validation and defaults belong to the GUI settings provider and façade.
    """
    if settings is None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        settings = getattr(app, "_screph_settings_manager", None)
        if settings is None:
            return False
    getter = getattr(settings, "get_setting", None)
    if not callable(getter):
        return False
    return getter("general.simplified_mode", expected_type=bool) is True
