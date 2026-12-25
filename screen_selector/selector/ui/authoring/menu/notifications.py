"""Subject menu responsibility: notifications."""

from __future__ import annotations
from .component import MenuComponent


class NotificationsMenuActions(MenuComponent):
    def __init__(self, context):
        super().__init__(context)

    def _mark_graph_changed(self) -> None:
        owner = self.context
        canvas = owner.canvas
        if canvas and hasattr(canvas, "elements_changed_signal"):
            canvas.elements_changed_signal.emit()
        if canvas and hasattr(canvas, "update_view"):
            canvas.update_view()
        data_manager = getattr(canvas, "data_manager", None) if canvas else None
        if data_manager and hasattr(data_manager, "trigger_auto_save"):
            data_manager.trigger_auto_save()
        if (
            getattr(owner.main_window, "project_undo_service", None) is None
            and owner.main_window
        ):
            owner.main_window.mark_dirty()
        owner.refresh_element_tree()
