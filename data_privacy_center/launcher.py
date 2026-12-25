"""Lazy launcher that keeps the Center out of application startup imports."""

from __future__ import annotations


def open_data_privacy_center(parent=None, *, area_id=""):
    """``area_id``: open the cleanup controls of this data area at once."""
    window = getattr(parent, "_data_privacy_center_window", None)
    if window is None:
        from .ui import DataPrivacyCenterWindow

        controller = getattr(parent, "canvas_controller", None)
        entry = getattr(controller, "current_project_file_path", None)
        window = DataPrivacyCenterWindow(
            parent=parent, project_entries=(entry,) if entry else ()
        )
        if parent is not None:
            setattr(parent, "_data_privacy_center_window", window)
    if area_id:
        window.select_data_area(area_id)
    window.show()
    window.raise_()
    window.activateWindow()
    return window


__all__ = ["open_data_privacy_center"]
