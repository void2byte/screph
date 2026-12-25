"""Shared compact layout helpers for mode-specific CV workspaces."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy


MODE_WORKSPACE_ACTION_MAX_WIDTH = 360


def configure_mode_action_button(button: QPushButton) -> None:
    button.setMaximumWidth(MODE_WORKSPACE_ACTION_MAX_WIDTH)
    button.setSizePolicy(
        QSizePolicy.Policy.Maximum,
        QSizePolicy.Policy.Fixed,
    )


def mode_action_row(*buttons: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    for button in buttons:
        configure_mode_action_button(button)
        row.addWidget(button)
    row.addStretch(1)
    return row

