from __future__ import annotations

from screen_selector.selector.domain.selection_area import is_selection_area


def is_image_capture_frame(element: object | None) -> bool:
    """Return whether an element represents a crop-capable image frame."""
    return element is not None and not is_selection_area(element)
