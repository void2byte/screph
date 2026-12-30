"""What the small Canvas sees instead of the main window."""

from __future__ import annotations

from collections.abc import Callable

from screen_selector.selector.ui.canvas.interaction.quick_commands import move_project_history
from screen_selector.selector.ui.view_transform_controller import ViewTransformController

_OTHER_FRAME = ("learning_workspace", "learning_workspace_coordinator", "deferred_cv_binding")


class EmbeddedCanvasHost:
    """The main window, except for what follows the pointer, the camera or the tool of the main Canvas."""

    # The CV panel reads clicks and results of the main Canvas, a snipped piece moves on it.
    cv_panel = cv_panel_widget = frame_pieces_controller = None

    def __init__(self, window, view, scroll_area, *, tools: Callable, report: Callable[[str], None]) -> None:
        self._window, self._tools, self._report = window, tools, report
        self.canvas = None  # the small one, set by its owner; ``canvas_controller`` is the main one
        self.scroll_area = self.active_scroll_area = scroll_area
        self.view_transform = ViewTransformController(self, view, scroll_area, window.zoom_manager)
        self.view_transform.smooth_wheel.setParent(view)  # a zoom still moving ends with its view
        for name in ("zoom_in", "zoom_out", "reset_zoom", "smooth_wheel_zoom_at"):
            setattr(self, name, getattr(self.view_transform, name))
        self.fit_zoom = self.view_transform.fit_to_viewport

    def __getattr__(self, name: str):
        if name in _OTHER_FRAME and not self._same_frame():
            return None  # these owners take their pixels from the main Canvas
        return getattr(self._window, name)

    def _same_frame(self) -> bool:
        ours, theirs = self.canvas, self._window.canvas_controller
        return ours is not None and (
            ours.geometry_source_revision_token() == theirs.geometry_source_revision_token())

    @property
    def tools_panel(self):
        return self._tools(self.canvas)

    def update_status_bar(self, message: str) -> None:
        self._report(str(message or ""))

    def undo(self) -> None:
        move_project_history(self._window, -1)

    def redo(self) -> None:
        move_project_history(self._window, 1)


__all__ = ["EmbeddedCanvasHost"]
