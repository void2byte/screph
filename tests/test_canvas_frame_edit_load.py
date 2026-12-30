"""Work a frame edit must not repeat.

Each test pins one owner-level rule that removed repeated work on a large
project.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.shared.selection_context import SelectionContextToken


def _elements(names):
    return {
        key: ScreenElement(10 * index, 10, 10 * index + 8, 18, id=key, name=name)
        for index, (key, name) in enumerate(names.items())
    }


def test_tree_keeps_its_rows_when_only_geometry_changed(qtbot):
    from screen_selector.selector.ui.info_panel.views.element_tree_widget import ElementTreeWidget

    tree = ElementTreeWidget()
    qtbot.addWidget(tree)
    elements = _elements({"1": "Окно", "2": "Кнопка", "3": "Поле"})
    elements["2"].parent_id = "1"
    tree.update_tree(elements, "1")
    rows = dict(tree.element_item_map)

    # A drag or resize: same names, parents and statuses, other coordinates.
    elements["2"].x1, elements["2"].x2 = 50, 70
    tree.update_tree(elements, "2")

    assert tree.element_item_map == rows
    assert all(tree.element_item_map[key] is item for key, item in rows.items())
    assert tree.currentItem() is rows["2"]

    elements["3"].name = "Поле ввода"
    tree.update_tree(elements, "2")
    assert tree.element_item_map["3"] is not rows["3"]
    assert tree.element_item_map["3"].text(0).startswith("Поле ввода")

    rebuilt = tree.element_item_map["1"]
    tree.update_tree(elements, "2", hidden_element_ids={"1"})
    assert tree.element_item_map["1"] is not rebuilt

    tree.clear()
    tree.element_item_map.clear()
    tree.update_tree(elements, "2", hidden_element_ids={"1"})
    assert set(tree.element_item_map) == {"1", "2", "3"}


class _Compute(QObject):
    authored_apply = Signal(object)
    pending_changed = Signal(object)
    submitted = Signal(object)
    completed = Signal(object)


class _Panel(QObject):
    def __init__(self):
        super().__init__()
        self.automatic_compute = _Compute(self)
        self.context_builds = 0

    def current_selection_context_token(self):
        self.context_builds += 1
        return SelectionContextToken(element_id="7", geometry_revision=self.context_builds)


def test_cv_state_queries_of_one_pass_share_the_selection_context(qapp):
    from screen_selector.selector.application.deferred_cv_binding import (
        DeferredCVBindingController,
    )

    panel = _Panel()
    adapter = DeferredCVBindingController(SimpleNamespace(), panel)
    with adapter.selection_context_pass():
        first = adapter._current_context()
        with adapter.selection_context_pass():  # nested passes reuse the outer one
            assert adapter._current_context() is first
        assert adapter._current_context() is first
    assert panel.context_builds == 1
    # Outside a pass every query reads the live context.
    assert adapter._current_context() is not first
    assert panel.context_builds == 2


def test_gesture_moves_reuse_frame_annotations(monkeypatch):
    from screen_selector.selector.ui.authoring import presentation

    monkeypatch.setattr(presentation, "source_affinity", lambda controller, item: "current")
    queries = []
    passes = []

    class Adapter:
        def state_for(self, key):
            queries.append(key)
            return SimpleNamespace(state="ready", result_saved=True, result_applied=False)

        def selection_context_pass(self):
            passes.append(True)
            from contextlib import nullcontext
            return nullcontext()

    elements = _elements({"1": "a", "2": "b"})
    elements["1"].properties["cv_compute_binding"] = {"recipe": "x"}
    controller = SimpleNamespace(
        main_window_logic=SimpleNamespace(deferred_cv_binding=Adapter()),
        _selection_translation=None,
        _universal_resize_target=None,
    )

    presentation.annotations_for(controller, elements)
    presentation.annotations_for(controller, elements)
    assert queries == ["1", "1"]  # no gesture: always the live CV state

    gesture = object()
    controller._selection_translation = gesture
    first = presentation.annotations_for(controller, elements)
    for _ in range(5):
        assert presentation.annotations_for(controller, elements) is first
    assert queries == ["1", "1", "1"]
    assert first["1"]["cv_state"] == "ready"

    controller._selection_translation = None
    presentation.annotations_for(controller, elements)
    assert queries == ["1", "1", "1", "1"]
    assert len(passes) == 4


def test_gesture_routes_only_the_moved_relations(monkeypatch):
    from screen_selector.selector.ui.canvas.rendering import projection_builder
    from screen_selector.selector.ui.canvas.rendering.edge_layout import EdgeLayoutEngine

    elements = {
        "a": ScreenElement(0, 0, 20, 20, id="a"),
        "b": ScreenElement(100, 0, 120, 20, id="b"),
        "c": ScreenElement(100, 100, 120, 120, id="c"),
        "d": ScreenElement(0, 100, 20, 120, id="d"),
    }
    moved = Edge(EdgeEndpoint.element("a"), EdgeEndpoint.element("b"), id="ab", edge_type=EdgeType.HIERARCHY)
    still = Edge(EdgeEndpoint.element("c"), EdgeEndpoint.element("d"), id="cd", edge_type=EdgeType.HIERARCHY)
    edges = [moved, still]
    style = SimpleNamespace(fixed_thickness=True)
    gesture = SimpleNamespace(elements={"a": elements["a"]}, features={})
    controller = SimpleNamespace(
        edge_layout_engine=EdgeLayoutEngine(),
        _selection_translation=gesture,
        _universal_resize_target=None,
    )

    start = projection_builder._edge_layout(controller, edges, elements, {}, style, 1.0)
    elements["a"].x1, elements["a"].x2 = 30, 50
    during = projection_builder._edge_layout(controller, edges, elements, {}, style, 1.0)

    assert during.edge_paths["cd"] is start.edge_paths["cd"]  # kept from the gesture's start
    assert during.edge_paths["ab"][0] != start.edge_paths["ab"][0]  # re-routed

    controller._selection_translation = None
    final = projection_builder._edge_layout(controller, edges, elements, {}, style, 1.0)
    full = EdgeLayoutEngine().compute(edges, elements, {}, style, 1.0)
    assert {key: [p.toTuple() for p in path] for key, path in final.edge_paths.items()} == {
        key: [p.toTuple() for p in path] for key, path in full.edge_paths.items()
    }
    assert controller._gesture_edge_layout is None


def test_rerouted_relations_draw_over_a_bitmap_of_the_others(qtbot):
    import numpy as np
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView

    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(40)]
    paths = {edge.id: [QPointF(10 + index * 12, 20), QPointF(10 + index * 12, 140)]
             for index, edge in enumerate(edges)}
    renderer = EdgeRendererView()
    viewport = QRectF(0, 0, 500, 160)

    def painted(target, cached):
        image = QImage(500, 160, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            target.draw_edges(painter, edges, {}, {}, paths, 1.0,
                              viewport_rect=viewport if cached else None)
        finally:
            painter.end()
        return np.frombuffer(image.constBits(), dtype=np.uint8).copy()

    def expected():
        return painted(EdgeRendererView(), False)

    def same_picture(actual, reference):
        # Re-routed relations are drawn above the others instead of in their
        # original order, so a few pixels of overlapping strokes may differ.
        delta = np.abs(actual.astype(int) - reference.astype(int)).reshape(-1, 4)
        differing_pixels = int((delta > 1).any(axis=1).sum())
        assert differing_pixels <= 40  # of 80 000; a wrong layer differs by thousands

    painted(renderer, True)
    full_layer = renderer._layer_cache
    paths["5"][1] = QPointF(80, 150)  # the relation of a dragged frame
    same_picture(painted(renderer, True), expected())
    assert renderer._layer_cache is full_layer  # the full layer was kept
    static = renderer._static_layer
    assert static is not None
    assert len(renderer._last_drawn_edges) == 40  # hit targets of every relation

    paths["5"][1] = QPointF(90, 150)  # the next pointer move
    same_picture(painted(renderer, True), expected())
    assert renderer._static_layer is static

    for index in range(20):  # a large change rebuilds the full layer
        paths[str(index)][0] = QPointF(12 + index * 12, 25)
    same_picture(painted(renderer, True), expected())
    assert renderer._layer_cache is not full_layer
    assert renderer._static_layer is None


@pytest.mark.parametrize("ratio", [1.0, 2.0])
def test_relation_layer_survives_a_pane_resize_and_scroll(qtbot, ratio):
    """Changing a dock width or scrolling must not draw every relation again."""
    import numpy as np
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView

    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(40)]
    paths = {edge.id: [QPointF(10 + index * 15, 20), QPointF(30 + index * 15, 190)]
             for index, edge in enumerate(edges)}
    renderer = EdgeRendererView()

    def painted(target, viewport, cached):
        image = QImage(int(1000 * ratio), int(260 * ratio), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            target.draw_edges(painter, edges, {}, {}, paths, 1.0,
                              viewport_rect=viewport if cached else None)
        finally:
            painter.end()
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        left, top = int(viewport.x() * ratio), int(viewport.y() * ratio)
        return pixels[top:top + int(viewport.height() * ratio), left:left + int(viewport.width() * ratio)].copy()

    def same_picture(viewport):
        actual = painted(renderer, viewport, True)
        reference = painted(EdgeRendererView(), viewport, False)
        delta = np.abs(actual.astype(int) - reference.astype(int)).reshape(-1, 4)
        assert int((delta > 1).any(axis=1).sum()) <= 8

    same_picture(QRectF(0, 0, 500, 200))  # new content: a layer of the visible part
    exact = renderer._layer_cache
    same_picture(QRectF(0, 0, 540, 200))  # the pane starts to resize: a layer with a margin
    layer = renderer._layer_cache
    assert layer is not exact and layer.width() > exact.width()
    for viewport in (QRectF(0, 0, 560, 200), QRectF(0, 0, 470, 210),  # a dock got wider, narrower
                     QRectF(60, 20, 500, 200)):  # the pane scrolled
        same_picture(viewport)
        assert renderer._layer_cache is layer
    assert len(renderer._last_drawn_edges) == 40  # hit targets of every relation
    same_picture(QRectF(420, 0, 500, 200))  # beyond the margin: drawn again
    assert renderer._layer_cache is not layer


@pytest.mark.parametrize("ratio", [1.0, 2.0])
def test_frame_layer_serves_a_resized_pane_and_follows_every_change(qtbot, ratio):
    """A dock-width change copies the frames; any change of them draws again."""
    import numpy as np
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter, QPainterPath

    from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView

    scale = 0.8
    elements = {str(index): ScreenElement(30 + index % 8 * 140, 30 + index // 8 * 90,
                                          140 + index % 8 * 140, 100 + index // 8 * 90,
                                          id=str(index), name=f"frame {index}") for index in range(32)}
    renderer = ElementRendererView()
    state = {"selected": None, "reveal": None, "map": elements}

    def painted(target, viewport, cached):
        image = QImage(int(1000 * ratio), int(420 * ratio), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.scale(scale, scale)
            target.draw_elements(
                painter, state["map"], state["selected"], set(), scale_factor=scale,
                reveal_path=state["reveal"], viewport_rect=viewport if cached else None)
        finally:
            painter.end()
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        left, top = int(viewport.x() * ratio), int(viewport.y() * ratio)
        return pixels[top:top + int(viewport.height() * ratio), left:left + int(viewport.width() * ratio)].copy()

    def same_picture(viewport):
        actual = painted(renderer, viewport, True)
        reference = painted(ElementRendererView(), viewport, False)
        delta = np.abs(actual.astype(int) - reference.astype(int)).reshape(-1, 4)
        assert int((delta > 24).any(axis=1).sum()) <= 12

    viewport = QRectF(0, 0, 700, 300)
    same_picture(viewport)
    same_picture(viewport)  # twice in a row
    assert renderer._layer is None
    same_picture(viewport)  # the same content again: kept as a layer of the visible part
    assert renderer._layer is not None
    same_picture(QRectF(0, 0, 740, 300))  # the pane starts to resize: a layer with a margin
    layer = renderer._layer
    for moved in (QRectF(0, 0, 760, 300), QRectF(0, 0, 660, 320), QRectF(50, 30, 700, 300)):
        same_picture(moved)  # a dock-width change and a scroll
        assert renderer._layer is layer

    elements["3"].name = "renamed in place"
    same_picture(viewport)
    assert renderer._layer is not layer
    elements["5"].x2 += 40
    same_picture(viewport)
    state["selected"] = "7"
    same_picture(viewport)
    reveal = QPainterPath()
    reveal.addRect(QRectF(100, 100, 50, 50))
    state["reveal"] = reveal
    same_picture(viewport)
    for _ in range(3):
        same_picture(viewport)
    assert renderer._layer is not None
    state["map"] = dict(elements)  # a new projection draws directly first
    same_picture(viewport)
    assert renderer._layer is None


def test_pixel_values_are_laid_out_once_and_drawn_where_drawtext_put_them(qapp):
    """A deep zoom draws three numbers per pixel; each number is laid out once."""
    import numpy as np
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering.pixel_grid_renderer import PixelGridRenderer

    source = QImage(6, 4, QImage.Format.Format_RGB32)
    for x in range(6):
        for y in range(4):
            source.setPixelColor(x, y, QColor(40 * x, 60 * y, 255 - 30 * x))
    renderer, scale = PixelGridRenderer(), 48.0

    def painted(draw):
        image = QImage(int(6 * scale), int(4 * scale), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.black)
        painter = QPainter(image)
        try:
            renderer.configure_value_font(painter, scale)
            draw(painter)
        finally:
            painter.end()
        return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4).copy()

    def by_text(painter):  # the previous per-cell drawing
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        for y in range(4):
            for x in range(6):
                PixelGridRenderer.draw_rgb_value_sections(
                    painter, QRectF(x * scale, y * scale, scale, scale), source.pixelColor(x, y))

    actual = painted(lambda painter: renderer._draw_values(
        painter, image=source, scale=scale, left=0, top=0, right=6, bottom=4))
    reference = painted(by_text)
    text_pixels = int((reference[:, :, :3] > 40).any(axis=2).sum())
    differing = int((np.abs(actual.astype(int) - reference.astype(int)) > 40).any(axis=2).sum())
    assert text_pixels and differing <= 0.02 * text_pixels
    texts = dict(renderer._value_texts)
    distinct = {value for x in range(6) for y in range(4) for value in source.pixelColor(x, y).getRgb()[:3]}
    assert set(texts) == distinct  # each number measured once
    painted(lambda painter: renderer._draw_values(
        painter, image=source, scale=scale, left=0, top=0, right=6, bottom=4))
    assert all(renderer._value_texts[value] is known for value, known in texts.items())


def test_relations_outside_the_layer_are_neither_drawn_nor_hit(qapp):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView

    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(12)]
    # Six relations near the origin, six far away at a deep zoom.
    paths = {edge.id: ([QPointF(5 + index, 5), QPointF(5 + index, 30)] if index < 6
                       else [QPointF(4000 + index, 4000), QPointF(4000 + index, 4100)])
             for index, edge in enumerate(edges)}
    renderer = EdgeRendererView()
    image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        painter.scale(8.0, 8.0)
        renderer.draw_edges(painter, edges, {}, {}, paths, 8.0, viewport_rect=QRectF(0, 0, 400, 300))
    finally:
        painter.end()
    assert sorted(item["edge_id"] for item in renderer._last_drawn_edges) == [str(index) for index in range(6)]


def test_a_wheel_spin_rescales_the_markup_layers_and_ends_sharp(qtbot, monkeypatch):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering import raster_layer
    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView
    from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView

    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(12)]
    paths = {edge.id: [QPointF(40 + index * 20, 40), QPointF(40 + index * 20, 200)]
             for index, edge in enumerate(edges)}
    elements = {str(index): ScreenElement(30 + index * 40, 30, 60 + index * 40, 80, id=str(index))
                for index in range(8)}
    edge_renderer, frame_renderer = EdgeRendererView(), ElementRendererView()
    rescaled, rendered = [], []
    native = raster_layer.draw_rescaled
    monkeypatch.setattr(raster_layer, "draw_rescaled", lambda *args: (rescaled.append(1), native(*args))[1])
    edge_layer, frame_layer = EdgeRendererView._render_layer, ElementRendererView._render_layer
    monkeypatch.setattr(EdgeRendererView, "_render_layer",
                        lambda self, *args: (rendered.append("edges"), edge_layer(self, *args))[1])
    monkeypatch.setattr(ElementRendererView, "_render_layer",
                        lambda self, *args: (rendered.append("frames"), frame_layer(self, *args))[1])

    def paint(scale, preview):
        image = QImage(500, 300, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            viewport = QRectF(0, 0, 500, 300)
            frame_renderer.draw_elements(painter, elements, None, set(), scale_factor=scale,
                                         viewport_rect=viewport, zoom_preview=preview)
            edge_renderer.draw_edges(painter, edges, elements, {}, paths, scale,
                                     viewport_rect=viewport, zoom_preview=preview)
        finally:
            painter.end()

    paint(1.0, False)  # the picture before the spin: relations keep a layer, frames draw directly
    rendered.clear()
    paint(1.2, True)  # the second notch: relations rescaled, frames drawn sharp into a layer
    assert rendered == ["frames"] and len(rescaled) == 1
    rendered.clear()
    rescaled.clear()
    paint(1.44, True)  # the next notch: both layers rescaled, nothing drawn
    assert rendered == [] and len(rescaled) == 2
    assert len(edge_renderer._last_drawn_edges) == 12  # hit targets stay
    rescaled.clear()
    rendered.clear()
    paint(1.44, False)  # the spin ended: sharp at the current zoom
    assert not rescaled and {"edges", "frames"} <= set(rendered)
    paint(4.0, True)  # beyond the preview ratio: drawn sharp
    assert not rescaled


def test_zooming_out_of_a_fitted_image_rescales_its_markup(qtbot, monkeypatch):
    """Outside the image there is no markup: the pasteboard needs no layer."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from screen_selector.selector.ui.canvas.rendering import raster_layer
    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView

    edges = [Edge(id=str(index), source=EdgeEndpoint.element("a"), target=EdgeEndpoint.element("b"),
                  edge_type=EdgeType.HIERARCHY) for index in range(12)]
    paths = {edge.id: [QPointF(100 + index * 10, 100), QPointF(100 + index * 10, 160)]
             for index, edge in enumerate(edges)}
    renderer, rescaled = EdgeRendererView(), []
    native = raster_layer.draw_rescaled
    monkeypatch.setattr(raster_layer, "draw_rescaled", lambda *args: (rescaled.append(1), native(*args))[1])

    def paint(scale, preview):
        image = QImage(500, 300, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            renderer.draw_edges(painter, edges, {}, {}, paths, scale,
                                viewport_rect=QRectF(0, 0, 500, 300), zoom_preview=preview)
        finally:
            painter.end()

    paint(1.0, False)
    paint(1 / 1.2, True)  # the pane shows more than the layer, but no more markup
    assert rescaled == [1]


def test_a_zoom_change_previews_until_a_quiet_moment(qtbot):
    """Wheel notches and the frames of an animated zoom alike change the scale."""
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    view = CanvasWidgetView()
    qtbot.addWidget(view)
    repaints = []
    view.update = lambda *args: repaints.append(args)

    assert view.zoom_preview_active is False
    view.set_scale_factor(1.2)
    assert view.zoom_preview_active is True
    view.set_scale_factor(1.44)
    assert view.zoom_preview_active is True
    qtbot.waitUntil(lambda: view.zoom_preview_active is False, timeout=2000)
    assert repaints  # the quiet moment repaints sharp


def test_pointer_moves_do_not_repaint_for_an_absent_segment_line(qapp):
    """The cursor shape clears the contour segment line on every move.

    Without the check every pane repaints fully twice per pointer move, for a
    line that is not there (this pane and the shared overlay publication).
    """
    from PySide6.QtCore import QPointF

    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    view = CanvasWidgetView()
    updates = []
    published = []
    view.update = lambda *args: updates.append(args)
    view._publish_shared_overlay = lambda name, payload: published.append((name, payload))

    for _ in range(3):
        view.clear_active_segment_line()
    assert updates == [] and published == []

    view.set_active_segment_line(QPointF(1, 2), QPointF(3, 4))
    view.set_active_segment_line(QPointF(1, 2), QPointF(3, 4))  # the same vertex again
    assert len(updates) == 1 and len(published) == 1

    view.clear_active_segment_line()
    view.clear_active_segment_line()
    assert len(updates) == 2
    assert published[-1] == ("active_segment_line", None)
    assert view.active_segment_line is None


def test_histogram_is_not_rebuilt_for_the_same_pixels_and_channel(qtbot):
    """Pane activation (every press on the Canvas) re-applied the same transform."""
    from dataclasses import replace

    from PySide6.QtGui import QImage

    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.ui.image_inspection.histogram_widget import (
        HistogramDisplayWidget,
    )

    widget = HistogramDisplayWidget()
    qtbot.addWidget(widget)
    image = QImage(64, 32, QImage.Format.Format_RGBA8888)
    image.fill(0xFF336699)
    widget.set_source(CanvasImageSource.from_qimage(image))
    assert widget.image_item is None
    widget.show()
    builds = []
    original = widget.image_item.setImage

    def counted(*args, **kwargs):
        # pyqtgraph re-renders the existing image through setImage() without
        # data when levels change; only a call with pixels rebuilds it.
        if args:
            builds.append(True)
        return original(*args, **kwargs)

    widget.image_item.setImage = counted

    state = widget._state
    for _ in range(3):
        widget.set_transform(state)
    assert builds == []

    widget.set_transform(replace(state, low=10.0, high=200.0))  # levels only
    assert builds == []
    assert tuple(round(value) for value in widget.histogram.item.getLevels()) == (10, 200)

    widget.set_transform(replace(state, channel="red"))
    assert len(builds) == 1

    other = QImage(64, 32, QImage.Format.Format_RGBA8888)
    other.fill(0xFF112233)
    widget.set_source(CanvasImageSource.from_qimage(other))
    assert len(builds) == 2


def test_receipt_status_rebuilds_the_projection_only_when_it_changed(qapp):
    from PySide6.QtCore import QObject, Signal

    from screen_selector.selector.ui.canvas.adapters.frame_status import CanvasFrameStatus

    class Canvas(QObject):
        elements_changed_signal = Signal()
        features_changed_signal = Signal()
        project_data_loaded = Signal()
        element_geometry_committed = Signal(object)

    canvas = Canvas()
    receipts = SimpleNamespace(projection=lambda properties, geometry: dict(properties))
    canvas.main_window_logic = SimpleNamespace(canvas_dataset_receipts=receipts)
    canvas.elements_cache = _elements({"1": "a", "2": "b"})
    canvas._history_replaying = False
    status = CanvasFrameStatus(canvas)
    canvas.project_data_loaded.emit()  # binds the receipt source once
    rebuilds = []
    status.changed.connect(lambda: rebuilds.append(True))

    canvas.element_geometry_committed.emit({})  # publish_geometry rebuilds itself
    assert rebuilds == []
    canvas._history_replaying = True
    canvas.elements_changed_signal.emit()  # the replay rebuilt before notifying
    assert rebuilds == []
    canvas._history_replaying = False
    canvas.elements_changed_signal.emit()  # other emitters may rely on it
    assert rebuilds == [True]

    canvas.elements_cache["2"].properties["learning_dataset_receipt"] = {"id": "r"}
    canvas.element_geometry_committed.emit({})
    assert rebuilds == [True, True]
    assert status.receipts.get(SelectionSubject_element("2")) == {"learning_dataset_receipt": {"id": "r"}}


def SelectionSubject_element(key):
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    return SelectionSubject.element(key)


def test_focus_changes_reach_local_state_after_a_quiet_moment(qtbot, monkeypatch):
    from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView

    view = MainInfoPanelView(controller=None)
    qtbot.addWidget(view)
    saved = []
    monkeypatch.setattr(view._local_state_service, "save_info_panel_view_state",
                        lambda state: saved.append(state))

    for element_id in ("1", "2", "3"):
        view.set_focused_element_id(element_id)
    assert saved == []  # no file write inside the click
    assert view.persisted_focused_element_id() == "3"

    view.flush_view_state()
    assert [state.focused_element_id for state in saved] == ["3"]
    view.flush_view_state()
    assert len(saved) == 1

    view.set_focused_element_id("4")
    qtbot.waitUntil(lambda: len(saved) == 2, timeout=view.FOCUS_SAVE_DELAY_MS + 2000)
    assert saved[-1].focused_element_id == "4"


def test_marker_hit_test_matches_the_distance_rule(qapp):
    from PySide6.QtCore import QPointF

    from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import EdgeRendererView

    renderer = EdgeRendererView()
    renderer._last_drawn_markers = [
        {"pos": QPointF(10, 10), "type": "source"},
        {"pos": QPointF(40, 10), "type": "mid", "edge_id": "e"},
    ]
    radius = renderer.marker_radius + 2
    assert renderer.get_marker_at_pos(QPointF(10 + radius, 10), scale_factor=1.0)["type"] == "source"
    assert renderer.get_marker_at_pos(QPointF(10 + radius + 0.5, 10), scale_factor=1.0) is None
    assert renderer.get_marker_at_pos(QPointF(40, 10 + radius / 2), scale_factor=2.0)["type"] == "mid"
    assert renderer.get_marker_at_pos(QPointF(40, 10 + radius), scale_factor=2.0) is None
