"""The small Canvases of one Selector: shared frames and tools, and one document for them and the main Canvas."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer, Signal, Slot

from ui_common.application_surfaces import live_window

from .controller import EmbeddedCanvasController, drop_deleted_selection
from .frames import EmbeddedFrames
from .tools import EmbeddedTools

# Their listeners work with the document, whichever view has changed it. The selection, the mode and
# the creation of an object are not here: the main window would follow them with its own selection.
_OF_DOCUMENT = ("elements_changed_signal", "features_changed_signal", "edges_changed_signal",
                "markup_groups_changed_signal", "element_visibility_changed", "canvas_object_state_changed",
                "area_membership_requested", "tree_expansion_requested", "voice_annotation_requested_on_canvas",
                "element_geometry_edit_pending")
_CHANGES = _OF_DOCUMENT[:6]
_REFRESH_MS = 30


class EmbeddedCanvases(QObject):
    timeline_changed = Signal()
    closing = Signal()  # of the window: its small views end with it, whoever shows them
    document_replaced = Signal()  # another project is open: its frames and objects are others

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window, self.primary = window, window.canvas_controller
        self.frames = EmbeddedFrames(window)
        self._tools: EmbeddedTools | None = None
        self._views: list = []
        self._changed_here = False  # by a small view: the main Canvas has not drawn it yet
        self._refresh = QTimer(self, singleShot=True, interval=_REFRESH_MS, timeout=self._show_changes)
        self._timeline = QTimer(self, singleShot=True, interval=500, timeout=self._timeline_changed)
        for name in _CHANGES:
            getattr(self.primary, name).connect(self._schedule)
        window.project_undo_service.state_changed.connect(self._schedule)
        self.primary.project_data_loaded.connect(self._replaced)
        self.primary.canvas_layer_controller.state_changed.connect(self._layers_changed)
        self.primary.canvas_layer_controller.stack_changed.connect(self._layers_changed)
        self.frames._manager.timeline_revision_changed.connect(self._timeline_touched)
        window.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Hide and watched is self.window and live_window(self.window) is None:
            self.closing.emit()
        return False

    @property
    def views(self) -> tuple:
        return tuple(self._views)

    def tools(self, canvas):
        if self._tools is None:
            self._tools = EmbeddedTools(self.window)
            self._tools.panel.creation_spec_changed.connect(self._tool_changed)
        return self._tools.serve(canvas)

    @Slot()
    def _tool_changed(self, *_args) -> None:
        for view in self.views:
            view.sync_strip()

    def attach(self, view) -> EmbeddedCanvasController:
        """Make the controller of a small view and join it to the document."""
        canvas = EmbeddedCanvasController(self.primary, view.view, view.host, parent=view)
        view.host.canvas = canvas
        for name in _OF_DOCUMENT:
            getattr(canvas, name).connect(getattr(self.primary, name))
        for name in _CHANGES:
            getattr(canvas, name).connect(self._change_here)
        canvas.element_geometry_committed.connect(self._geometry_committed)
        canvas.element_controller.element_created.connect(self._element_created)
        view.view.set_canvas_layer_stack(self.primary.canvas_layer_controller.stack)
        self._views.append(view)
        return canvas

    def detach(self, view) -> None:
        if view in self._views:
            self._views.remove(view)
            if self._tools is not None:
                self._tools.release(view.canvas)

    def before_edit(self) -> None:
        """An unfinished change of the main Canvas is settled before another view changes the document."""
        self.primary.finalize_pending_geometry_edit(trigger="embedded_canvas")

    # -- from a small view to the window

    @Slot(object)
    def _geometry_committed(self, change) -> None:
        # The panels of the window read the frame of the main Canvas in it.
        element = str(dict(change.get("current") or {}).get("element_id") or "")
        self.primary.element_geometry_committed.emit(
            {**change, "current": self.primary.build_selection_context_token(element).to_dict()})
        self._change_here()

    @Slot(str)
    def _element_created(self, _element_id: str) -> None:
        self.window.info_panel_controller.refresh_element_tree()
        self.primary.elements_changed_signal.emit()
        self._change_here()

    @Slot()
    def _change_here(self, *_args) -> None:
        self._changed_here = True
        self._schedule()

    # -- from the document to every view

    @Slot()
    def _schedule(self, *_args) -> None:
        if not self._refresh.isActive():
            self._refresh.start()

    @Slot()
    def _show_changes(self) -> None:
        if self.primary.data_manager.project_load_blocked:
            return
        if self._changed_here:
            self._changed_here = False
            drop_deleted_selection(self.primary)
            self.primary.update_view()
        for view in self.views:
            drop_deleted_selection(view.canvas)
            view.document_changed()

    @Slot()
    def _layers_changed(self, *_args) -> None:
        for view in self.views:
            view.view.set_canvas_layer_stack(self.primary.canvas_layer_controller.stack)

    @Slot()
    def _timeline_touched(self, *_args) -> None:
        if not self._timeline.isActive():
            self._timeline.start()

    @Slot()
    def _timeline_changed(self) -> None:
        self.frames.forget_problems()
        for view in self.views:
            view.rebind()
        self.timeline_changed.emit()

    @Slot()
    def _replaced(self) -> None:
        self.frames.clear()
        self.document_replaced.emit()


def embedded_canvases(window) -> EmbeddedCanvases:
    """The owner for this Selector, made with the first small view."""
    owner = window.findChild(EmbeddedCanvases)
    return owner if owner is not None else EmbeddedCanvases(window)


__all__ = ["EmbeddedCanvases", "embedded_canvases"]
