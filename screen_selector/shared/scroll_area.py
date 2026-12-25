"""Deprecated import surface; shared scroll helpers live in :mod:`ui_common`."""

from ui_common.scroll_area import (
    install_scroll_area_content_guard,
    refresh_scroll_area_content_size,
    scroll_content_size_hint,
)

__all__ = [
    "install_scroll_area_content_guard",
    "refresh_scroll_area_content_size",
    "scroll_content_size_hint",
]
