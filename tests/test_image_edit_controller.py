"""Image edit draft on Canvas: tools panel block, preview overlay and commit."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.selector.application.canvas.interaction.document_interaction import (
    CanvasDocumentPointerEvent,
    CanvasPointerPhase,
)
from screen_selector.selector.application.image_edit_controller import (
    IMAGE_EDIT_PREVIEW,
    ImageEditController,
)
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (
    IMAGE_EDIT_LAYER,
    CanvasViewAidDrawContext,
    CanvasViewAidRegistry,
)
from screen_selector.selector.ui.tools.panel import ToolsPanel


class _Hub:
    def __init__(self):
        self.overlays = []

    def publish_overlay(self, name, payload):
        self.overlays.append((name, payload))


class _Canvas(QObject):
    source_image_changed = Signal(object)

    def __init__(self, image: QImage):
        super().__init__()
        context = CanvasImageContext.from_capture_context(
            {"capture_origin": {"x": 10, "y": 20}, "source_image_hash": "b" * 64},
            image_size_px={"w": image.width(), "h": image.height()},
        )
        self.image_source = CanvasImageSource.from_qimage(
            image, context=context, source_ref="asset@1", frame_ref="asset@1:0"
        )
        self.source_revision = 3
        self._project_generation = 1
        self.projection_hub = _Hub()
        self.document_tool_handler = None
        self.selection_subject = None
        self.elements_cache = {}

    def set_document_tool_handler(self, handler):
        if self.document_tool_handler is not None and handler is not self.document_tool_handler:
            assert self.document_tool_handler.cancel_canvas_interaction("document_tool_changed")
        self.document_tool_handler = handler

    def last_overlay(self):
        name, payload = self.projection_hub.overlays[-1]
        assert name == IMAGE_EDIT_PREVIEW
        return payload


class _Capture:
    def __init__(self, accepts=True):
        self.accepts = accepts
        self.frames = []

    def accepts_derived_frame(self):
        return self.accepts

    def add_derived_frame(self, image, *, metadata=None):
        self.frames.append((image, metadata))
        return True


def _image(width=40, height=30):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(200, 30, 30, 255))
    return image


def _event(phase, x, y):
    return CanvasDocumentPointerEvent(
        phase=phase, pane_id="main", canvas_x=x, canvas_y=y, button=1,
        buttons=1, modifiers=0, source_revision=3, context_revision=0,
    )


class _Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = {SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value}.get(key, default)
        return expected_type(value) if expected_type is not None and value is not None else value

    def set_setting(self, key, value):
        pass


def _panel(qtbot):
    panel = ToolsPanel(settings_manager=_Settings())
    qtbot.addWidget(panel)
    return panel


def test_block_is_collapsed_between_tools_and_actions(qtbot):
    panel = _panel(qtbot)
    layout = panel.layout
    index = layout.indexOf(panel.image_edit_group)
    assert layout.indexOf(panel.modes_group) == index - 1
    assert layout.indexOf(panel.actions_group) == index + 1
    block = panel.image_edit_group
    assert not block.expanded and block.body.isHidden()
    collapsed = panel.minimumSizeHint().height()
    qtbot.mouseClick(block.toggle, Qt.MouseButton.LeftButton)
    assert block.expanded and not block.body.isHidden()
    assert panel.minimumSizeHint().height() > collapsed
    # Unbound: no Canvas source to edit, every operation is unavailable.
    assert not any(button.isEnabled() for button in block._buttons.values())
    for key, button in block._buttons.items():
        assert button.objectName() == f"ToolsPanelImageEdit_{key}"
        assert button.accessibleName() and button.toolTip()


def test_operations_preview_on_canvas_and_commit_as_new_frame(qtbot):
    canvas = _Canvas(_image())
    capture = _Capture()
    messages = []
    controller = ImageEditController(
        canvas_controller=canvas, capture_widget=capture, notify=messages.append
    )
    panel = _panel(qtbot)
    panel.bind_image_edit_controller(controller, canvas)
    block = panel.image_edit_group
    block.set_expanded(True)
    assert block._buttons["grayscale"].isEnabled()
    assert not block._buttons["crop"].isEnabled()

    qtbot.mouseClick(block._buttons["grayscale"], Qt.MouseButton.LeftButton)
    assert controller.active and len(controller.session.recipe) == 1
    preview = canvas.last_overlay()
    assert preview["target"] == (0.0, 0.0, 40.0, 30.0)
    color = preview["image"].pixelColor(5, 5)
    assert color.red() == color.green() == color.blue()
    # The Canvas source itself is untouched.
    assert canvas.image_source.image.pixelColor(5, 5) == QColor(200, 30, 30, 255)

    qtbot.mouseClick(block._buttons["select"], Qt.MouseButton.LeftButton)
    tool = canvas.document_tool_handler
    assert tool is not None and controller.tool_mode == "rect"
    assert tool.try_begin_canvas_pointer(_event(CanvasPointerPhase.PRESS, 5, 6))
    tool.handle_canvas_pointer_event(_event(CanvasPointerPhase.PRESS, 5, 6))
    tool.handle_canvas_pointer_event(_event(CanvasPointerPhase.MOVE, 15, 16))
    tool.handle_canvas_pointer_event(_event(CanvasPointerPhase.RELEASE, 25, 21))
    assert controller.session.rect.to_dict() == {"x": 5, "y": 6, "w": 20, "h": 15}
    assert block._buttons["crop"].isEnabled()
    qtbot.mouseClick(block._buttons["crop"], Qt.MouseButton.LeftButton)
    assert controller.session.size() == (20, 15)
    # Crop keeps the preview aligned with the original pixels.
    assert canvas.last_overlay()["target"] == (5.0, 6.0, 20.0, 15.0)

    qtbot.mouseClick(block._buttons["opacity"], Qt.MouseButton.LeftButton)
    assert block._param_kind == "opacity" and controller.session.pending is not None
    block._rows[0].spin.setValue(40)
    block._pending_timer.timeout.emit()
    assert canvas.last_overlay()["image"].pixelColor(0, 0).alpha() == 102
    qtbot.mouseClick(block.confirm_button, Qt.MouseButton.LeftButton)
    assert len(controller.session.recipe) == 3 and block.params.isHidden()

    qtbot.mouseClick(block.commit_button, Qt.MouseButton.LeftButton)
    assert not controller.active
    assert canvas.last_overlay() == {}
    image, metadata = capture.frames[-1]
    assert (image.width(), image.height()) == (20, 15)
    assert image.pixelColor(0, 0).alpha() == 102
    assert metadata["capture_origin"] == {"x": 15, "y": 26}
    assert [step["kind"] for step in metadata["image_edit"]["operations"]] == [
        "grayscale", "crop", "opacity",
    ]
    assert metadata["image_edit"]["derived_from"]["frame_ref"] == "asset@1:0"
    assert "новым кадром" in messages[-1]


def test_rotated_preview_is_fitted_and_maps_pointer_back(qtbot):
    canvas = _Canvas(_image(40, 20))
    controller = ImageEditController(canvas_controller=canvas, capture_widget=_Capture())
    from screen_selector.selector.domain.image_edit import Rotate

    assert controller.apply(Rotate(1))
    target = canvas.last_overlay()["target"]
    # 20x40 does not fit the 40x20 frame: it is scaled into it and centred.
    assert target == (15.0, 0.0, 10.0, 20.0)
    assert controller.preview_point(20.0, 10.0) == (10.0, 20.0)
    assert controller.preview_point(1.0, 1.0) is None


def test_source_change_closes_draft_and_object_frame_uses_selection(qtbot):
    canvas = _Canvas(_image())
    messages = []
    controller = ImageEditController(
        canvas_controller=canvas, capture_widget=_Capture(accepts=False),
        notify=messages.append,
    )
    from screen_selector.selector.domain.models import ScreenElement
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    canvas.elements_cache["e1"] = ScreenElement(4, 5, 14, 12, id="e1")
    canvas.selection_subject = SelectionSubject(SelectionSubjectKind.ELEMENT, "e1")
    assert controller.use_selected_object_rect()
    assert controller.session.rect.to_dict() == {"x": 4, "y": 5, "w": 10, "h": 7}
    controller.trim()  # uniform image: nothing to trim, draft stays
    assert controller.active
    from screen_selector.selector.domain.image_edit import Invert

    controller.apply(Invert())
    assert not controller.commit_to_timeline()  # file/video timeline: keep the draft
    assert controller.active and "файл" in messages[-1]

    # Same pixels, new identity (e.g. Save): the draft follows.
    canvas.source_image_changed.emit(canvas.image_source)
    assert controller.active
    canvas.source_revision += 1
    canvas.source_image_changed.emit(canvas.image_source)
    assert not controller.active and canvas.last_overlay() == {}


def test_save_to_file_keeps_transparency(qtbot, tmp_path):
    canvas = _Canvas(_image())
    controller = ImageEditController(canvas_controller=canvas, capture_widget=_Capture())
    from screen_selector.selector.domain.image_edit import ColorToAlpha

    controller.apply(ColorToAlpha((200, 30, 30), 0))
    path = tmp_path / "template.png"
    assert controller.save_to_file(str(path))
    saved = QImage(str(path))
    assert saved.hasAlphaChannel() and saved.pixelColor(3, 3).alpha() == 0


def test_preview_view_aid_draws_checker_and_result(qtbot):
    registry = CanvasViewAidRegistry()
    preview = QImage(10, 10, QImage.Format.Format_RGBA8888)
    preview.fill(QColor(0, 0, 255, 255))
    registry.apply(IMAGE_EDIT_PREVIEW, {
        "image": preview, "target": (5, 5, 10, 10), "frame": (20, 20), "rect": (6, 6, 2, 2),
    })
    canvas = QImage(20, 20, QImage.Format.Format_ARGB32)
    canvas.fill(QColor(255, 255, 255))
    painter = QPainter(canvas)
    registry.draw_layer(IMAGE_EDIT_LAYER, painter, context=CanvasViewAidDrawContext(1.0))
    painter.end()
    assert canvas.pixelColor(10, 10) == QColor(0, 0, 255)
    veil = canvas.pixelColor(1, 1)
    assert veil.red() < 100 and veil.blue() < 120
    registry.apply(IMAGE_EDIT_PREVIEW, {})
    assert registry.payload(IMAGE_EDIT_PREVIEW) == {}


def test_capture_appends_derived_frame_losslessly_with_alpha(qtbot, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path, fmt="JPEG", strip_alpha=True)
    first = QImage(8, 8, QImage.Format.Format_RGB32)
    first.fill(QColor("red"))
    manager.add_frame(QPixmap.fromImage(first), metadata={"kind": "screen"})
    edited = QImage(8, 8, QImage.Format.Format_RGBA8888)
    edited.fill(QColor(10, 20, 30, 0))
    edited.setPixelColor(1, 1, QColor(10, 20, 30, 128))
    index = manager.add_derived_frame(edited, metadata={"image_edit": {"schema": "x"}})
    assert index == 1
    manager.flush_storage()
    path = Path(manager.get_frame_path(index))
    assert path.suffix.lower() == ".png"
    stored = QImage(str(path))
    assert stored.hasAlphaChannel()
    assert stored.pixelColor(0, 0).alpha() == 0
    assert stored.pixelColor(1, 1).alpha() == 128
    assert Path(manager.get_frame_path(0)).suffix.lower() in {".jpg", ".jpeg"}
    assert manager.get_frame_metadata(1) == {"image_edit": {"schema": "x"}}
    manager.clear_frames()
    manager.cleanup_storage()


def test_real_canvas_projection_shows_and_clears_the_draft(qtbot):
    from screen_selector.selector.domain.graph import GraphManager
    from screen_selector.selector.domain.image_edit import Grayscale
    from screen_selector.selector.ui.canvas.controller import CanvasController
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    class _Ui:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    class _Window:
        settings_manager = _Settings()
        ui_manager = _Ui()

        def update_status_bar(self, _message):
            pass

    graph = GraphManager()
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    canvas = CanvasController(
        view=view, graph_manager=graph, selection_manager=graph,
        elements_cache=graph.elements, main_window_logic=_Window(), parent=view,
    )
    image = _image(32, 24)
    context = CanvasImageContext.from_capture_context(
        {"source_image_hash": "c" * 64}, image_size_px={"w": 32, "h": 24}
    )
    canvas.set_image_source(CanvasImageSource.from_qimage(image, context=context))
    controller = ImageEditController(canvas_controller=canvas, capture_widget=_Capture())
    assert controller.apply(Grayscale())
    payload = view._view_aids.payload(IMAGE_EDIT_PREVIEW)
    assert payload["target"] == (0.0, 0.0, 32.0, 24.0)
    view.resize(32, 24)
    rendered = view.grab().toImage()
    pixel = rendered.pixelColor(8, 8)
    assert pixel.red() == pixel.green() == pixel.blue()

    canvas.set_image_source(CanvasImageSource.from_qimage(_image(16, 16), context=context))
    assert not controller.active
    assert not view._view_aids.payload(IMAGE_EDIT_PREVIEW)
