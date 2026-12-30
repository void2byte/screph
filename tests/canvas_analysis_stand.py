"""Canvas analysis with real pane, presentation and pixel-source wiring."""

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QScrollArea

from screen_selector.selector.application.canvas.presentations.controller import (
    CanvasPresentationController,
)
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (
    CanvasPixelSourceResolver,
)
from screen_selector.selector.application.canvas.projection.hub import CanvasProjectionHub
from screen_selector.selector.application.image_analysis_controller import (
    ImageAnalysisController,
)
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget


class AnalysisCanvas(QObject):
    source_image_changed = Signal(object)

    def __init__(self, qtbot, source):
        super().__init__()
        self.projection_hub = CanvasProjectionHub(self)
        self.source_revision = self.context_revision = 0
        self.set_source(source)
        self.workspace = CanvasWorkspaceWidget(primary_pane=self._pane("primary", "A"))
        qtbot.addWidget(self.workspace)
        self.workspace.set_pane_factory(self._pane)
        self.primary = self.workspace.primary_pane().canvas_view
        self.presentations = CanvasPresentationController(
            canvas_controller=self, workspace=self.workspace, parent=self.workspace
        )
        self.analysis = ImageAnalysisController(
            canvas_view=self.primary,
            projection_hub=self.projection_hub,
            presentation_controller=self.presentations,
            pixel_source_resolver=CanvasPixelSourceResolver(
                source_provider=lambda: self.image_source,
                frame_provider=self.presentations.frame,
                revision_provider=lambda: (self.source_revision, self.context_revision),
            ),
            parent=self.workspace,
        )
        self.source_image_changed.connect(self.analysis.set_source)
        self.analysis.set_source(source)

    def _pane(self, pane_id, label):
        view = CanvasWidgetView()
        self.projection_hub.register_pane(pane_id, view)
        scroll = QScrollArea()
        scroll.setWidget(view)
        return CanvasPaneWidget(
            pane_id=pane_id, canvas_view=view, scroll_area=scroll, label=label
        )

    def set_source(self, source):
        self.image_source = source
        self.source_revision += 1
        self.context_revision += 1
        self.projection_hub.publish_source(
            source,
            source.context if source is not None else None,
            source_revision=self.source_revision,
            context_revision=self.context_revision,
        )
        self.source_image_changed.emit(source)
