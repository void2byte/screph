"""Compatibility wrapper for the Trae window interaction transport."""

from .window_interaction_autoit import (
    WindowInteraction,
    activate_window,
    get_window_pos,
    load_window_info,
    main,
    send_text_to_target_window,
    send_text_to_window,
    window_exists,
)

__all__ = [
    "WindowInteraction",
    "activate_window",
    "get_window_pos",
    "load_window_info",
    "main",
    "send_text_to_target_window",
    "send_text_to_window",
    "window_exists",
]
