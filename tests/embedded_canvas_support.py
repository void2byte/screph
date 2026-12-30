"""A window with the owners a small Canvas works with: Canvas, project history, timeline and tools."""

from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QMainWindow, QScrollArea

from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from screen_selector.selector.application.undo import ProjectUndoService, UndoContextRegistry, UndoRouter
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.controller import CanvasController
from screen_selector.selector.ui.canvas.embedded.frames import EmbeddedFrames
from screen_selector.selector.ui.canvas.embedded.place import CanvasPlace
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager


class Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if key == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None and value is not None else value

    def set_setting(self, *_args, **_values):
        pass


class Info(QObject):
    refreshed = Signal()

    def refresh_element_tree(self):
        self.refreshed.emit()


class SelectorWindow(QMainWindow):
    def __init__(self, tmp_path, *, frames=4, size=(640, 400)):
        super().__init__()
        self.settings_manager, self.translation_manager = Settings(), None
        self.ui_manager = SimpleNamespace(auto_finalize_if_pending=lambda: None)
        self.selection_manager = GraphManager()
        self.zoom_manager, self.info_panel_controller = ZoomManager(), Info(self)
        self.said, self.saved = [], []
        self.unsaved_changes = False
        self.project_undo_service = ProjectUndoService(parent=self)
        self.undo_context_registry = UndoContextRegistry(project_generation=0, parent=self)
        self.undo_router = UndoRouter(self.undo_context_registry, action_parent=self, parent=self)
        self.undo_context_registry.register(
            self.project_undo_service.adapter, root_widget=self, project_fallback=True)
        self.capture = ScreenCaptureModel()
        self.screen_capture_widget = SimpleNamespace(
            controller=SimpleNamespace(model=self.capture), is_project_timeline_restored=lambda: True)
        self.frame_service = SimpleNamespace(startup_pending=False)
        self.canvas_image_history = SimpleNamespace(standalone_images=lambda: ())
        for number in range(frames):
            self.capture.frame_manager.add_frame(picture(number, size))
        self.canvas_view = CanvasWidgetView()
        self.scroll_area = QScrollArea(self)
        self.canvas_controller = CanvasController(
            self.canvas_view, self.selection_manager, self.selection_manager, self.selection_manager.elements, self,
            default_projects_dir=str(tmp_path / "projects"), parent=self)
        self.scroll_area.setWidget(self.canvas_view)
        self.setCentralWidget(self.scroll_area)
        self.canvas_controller.data_manager.trigger_auto_save = lambda *_a, **_k: self.saved.append(1)
        self.canvas_controller.canvas_layer_controller = CanvasLayerController(
            canvas_view=self.canvas_view, canvas_controller=self.canvas_controller, parent=self)
        self.tools_panel = ToolsPanel(self, settings_manager=self.settings_manager)
        self.tools_panel.hide()
        self.resize(900, 700)

    def finish(self):
        """A running timer of the frame store must not reach the collector in a thread of the next test."""
        for owner in (self.capture.statistics_manager, self.capture.frame_manager):
            for timer in owner.findChildren(QTimer):
                timer.stop()

    def update_status_bar(self, message):
        self.said.append(message)

    def fit_zoom(self):
        self.zoom_manager.fit_to_viewport(self.canvas_view, self.scroll_area)

    def mark_dirty(self):
        self.unsaved_changes = True

    def address(self, number):
        ref = self.capture.frame_manager.timeline_mapping_service().resolve_placement(number).source_frame_ref
        return f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}"

    def show_frame(self, number):
        """What the preview of Capture does."""
        frames = self.findChild(EmbeddedFrames) or EmbeddedFrames(self)
        from PySide6.QtTest import QTest

        while (source := frames.source(self.address(number))) is None:
            assert not frames.problem(self.address(number))
            QTest.qWait(5)
        self.canvas_controller.set_image_source(source)

    def add_region(self, number, box, name=""):
        x, y, width, height = box
        element = ScreenElement(x, y, x + width, y + height, properties={
            "geometry_source_frame_ref": self.address(number)})
        element.name = name
        self.selection_manager.add_element(element)
        self.canvas_controller.element_controller.add_element_programmatically(element, skip_signal=True)
        return element

    def place(self, number, *elements, **more):
        return CanvasPlace(self.address(number), objects=tuple(("element", str(item.id)) for item in elements), **more)


def picture(number, size=(640, 400)):
    image = QPixmap(*size)
    image.fill(QColor.fromHsv(40 * number % 360, 60, 235))
    painter = QPainter(image)
    for x in range(20, size[0] - 80, 110):
        for y in range(20, size[1] - 40, 70):
            painter.fillRect(x, y, 80, 40, QColor.fromHsv((40 * number + x) % 360, 90, 180))
    painter.end()
    return image
