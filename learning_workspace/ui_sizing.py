"""Sizing rules shared by Learning workspace controls."""

from __future__ import annotations

from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget


def make_push_button_compact(button: QPushButton) -> None:
    """Keep an action at its content-derived width inside expanding layouts."""

    policy = button.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Maximum)
    policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
    button.setSizePolicy(policy)


def make_child_push_buttons_compact(root: QWidget) -> None:
    for button in root.findChildren(QPushButton):
        make_push_button_compact(button)


__all__ = ["make_child_push_buttons_compact", "make_push_button_compact"]
