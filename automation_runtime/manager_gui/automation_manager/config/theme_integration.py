"""Automation Manager integration with the application-owned theme authority."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from gui.theme import (
    apply_global_theme,
    attach_theme_settings_manager,
    install_titlebar_auto_apply,
)


def apply_theme(app: QApplication, settings_manager=None) -> None:
    """Apply the same system/light/dark palette used by the main application."""

    if settings_manager is not None:
        attach_theme_settings_manager(app, settings_manager)
    apply_global_theme(app, settings_manager=settings_manager)
    install_titlebar_auto_apply(app)


__all__ = ["apply_theme"]
