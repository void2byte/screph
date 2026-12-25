"""The margin around the Canvas image: limits, centring and zoom at the pointer."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import time

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QResizeEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QScrollArea

from screen_selector.selector.application.canvas.projection.hub import CanvasProjectionHub
from screen_selector.selector.application.canvas.workspace.viewport_link_controller import (
    CanvasViewportLinkController,
)
from screen_selector.selector.application.canvas.workspace.viewport_update import (
    place_canvas_point_at_viewport_position,
)
from screen_selector.selector.application.navigator_controller import NavigatorController
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM, covering_pixels
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.interaction.events import handle_mouse_wheel
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.canvas.widgets.pasteboard import edge_pull, scroll_range
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget
from screen_selector.selector.ui.image_inspection.navigator_overlay import CanvasNavigatorOverlay
from screen_selector.selector.ui.view_transform_controller import ViewTransformController
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager


def _source(image_size=(1000, 800)):
    image = QImage(*image_size, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    return CanvasImageSource.from_qimage(image, source_ref="pasteboard.png")


def _pane(qtbot, image_size=(1000, 800), area_size=(400, 300)):
    view = CanvasWidgetView()
    area = QScrollArea()
    qtbot.addWidget(area)
    area.setWidget(view)
    area.resize(*area_size)
    area.show()
    qtbot.waitExposed(area)
    # As in the Selector: the image arrives in a Canvas already on screen.
    view.set_image_source(_source(image_size))
    transform = ViewTransformController(
        SimpleNamespace(update_status_bar=lambda _message: None), view, area, ZoomManager(),
    )
    # The Selector routes the Canvas wheel to handle_mouse_wheel and pans to pan_by.
    controller = SimpleNamespace(main_window_logic=transform)
    view.mouse_wheel_signal.connect(lambda event: handle_mouse_wheel(controller, event))
    view.pan_delta_signal.connect(transform.pan_by)
    _TRANSFORMS[id(view)] = transform
    return view, area, transform


_TRANSFORMS = {}


def _settle(view) -> None:
    """A wheel notch is an eased zoom level: wait until it has arrived."""
    transform = _TRANSFORMS.get(id(view))
    deadline = time.monotonic() + 3
    while transform is not None and transform.smooth_wheel.running and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def _under(view, area, viewport_point: QPointF) -> QPointF:
    """The canvas point shown at a viewport point, also on the margin."""
    return view.map_widget_to_canvas(QPointF(view.mapFrom(area.viewport(), viewport_point)))


def _wheel(view, area, viewport_point: QPointF, delta: int) -> None:
    widget_point = QPointF(view.mapFrom(area.viewport(), viewport_point))
    view.wheelEvent(QWheelEvent(
        widget_point, QPointF(view.mapToGlobal(widget_point)), QPoint(), QPoint(0, delta),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
        False,
    ))
    _settle(view)


def _gaps(view, area) -> tuple[int, int, int, int]:
    """Empty viewport pixels left, above, right and below the image."""
    viewport, geometry = area.viewport(), view.geometry()
    return (
        geometry.x(), geometry.y(),
        viewport.width() - (geometry.x() + geometry.width()),
        viewport.height() - (geometry.y() + geometry.height()),
    )


def _assert_still(before: QPointF, after: QPointF, scale: float) -> None:
    # Scroll values are whole pixels: half a screen pixel of rounding.
    tolerance = 0.5 / scale + 1e-6
    assert after.x() == pytest.approx(before.x(), abs=tolerance)
    assert after.y() == pytest.approx(before.y(), abs=tolerance)


def test_the_margin_rule_keeps_the_image_on_screen():
    # Larger than the viewport: at most a quarter of the viewport empty.
    assert scroll_range(0, 1000, 400) == (-100, 700)
    # As large as the viewport: both rules give a quarter either way.
    assert scroll_range(0, 400, 400) == (-100, 100)
    assert scroll_range(0, 399, 400) == (-101, 100)
    # Smaller: up to a quarter of the viewport out of view, never more than
    # three quarters of the image.
    assert scroll_range(0, 200, 400) == (-300, 100)
    assert scroll_range(0, 40, 400) == (-390, 30)
    # A shown part starting inside the widget.
    assert scroll_range(300, 1300, 400) == (200, 1000)


def test_a_larger_image_scrolls_a_quarter_of_the_viewport_past_each_edge(qtbot):
    view, area, _transform = _pane(qtbot)
    horizontal, vertical = area.horizontalScrollBar(), area.verticalScrollBar()
    assert horizontal.isVisible() and vertical.isVisible()  # always shown: the viewport keeps its size
    width, height = area.viewport().width(), area.viewport().height()
    assert (horizontal.minimum(), horizontal.maximum()) == (
        -(width // 4), 1000 - width + width // 4)
    assert (vertical.minimum(), vertical.maximum()) == (
        -(height // 4), 800 - height + height // 4)

    # Scrolling and panning stop with the image corner a quarter of the
    # viewport diagonal from the viewport corner.
    horizontal.setValue(-100000)
    vertical.setValue(-100000)
    assert _gaps(view, area)[:2] == (width // 4, height // 4)
    horizontal.setValue(100000)
    vertical.setValue(100000)
    assert _gaps(view, area)[2:] == (width // 4, height // 4)


def test_a_new_smaller_image_is_centred_and_stays_on_screen(qtbot):
    view, area, transform = _pane(qtbot, image_size=(200, 100))
    viewport = area.viewport()
    width, height = viewport.width(), viewport.height()
    assert view.size().toTuple() == (200, 100)
    assert abs(view.x() * 2 + 200 - width) <= 1 and abs(view.y() * 2 + 100 - height) <= 1

    # Zooming out around the viewport centre keeps it centred.
    transform.zoom_out()
    assert abs(view.x() * 2 + view.width() - width) <= 1
    assert abs(view.y() * 2 + view.height() - height) <= 1
    transform.reset_zoom()

    # It may leave the view by a quarter of the viewport, never by more than
    # three quarters of itself.
    area.horizontalScrollBar().setValue(-100000)
    area.verticalScrollBar().setValue(100000)
    assert view.x() + 200 - width == min(width // 4, 150)
    assert -view.y() == min(height // 4, 75)

    # A frame of the same size keeps the view; another image is centred.
    position = view.pos()
    view.set_image_source(_source((200, 100)))
    assert view.pos() == position
    view.set_image_source(_source((300, 150)))
    assert abs(view.x() * 2 + 300 - width) <= 1 and abs(view.y() * 2 + 150 - height) <= 1


INNER_POINTS = [
    # (image point as a share of the image, pointer as a share of the viewport),
    # the pointer away from the bands along the viewport edges.
    ((0.5, 0.5), (0.5, 0.5)),
    ((0.1, 0.1), (0.3, 0.3)),
    ((0.9, 0.9), (0.7, 0.7)),
    ((0.2, 0.8), (0.35, 0.65)),
]


@pytest.mark.parametrize(("image_share", "viewport_share"), INNER_POINTS)
def test_wheel_zoom_keeps_the_point_under_the_pointer_at_any_size(
    qtbot, image_share, viewport_share,
):
    view, area, _transform = _pane(qtbot)
    viewport = area.viewport()
    pointer = QPointF(viewport_share[0] * viewport.width(), viewport_share[1] * viewport.height())
    anchor = QPointF(image_share[0] * 1000, image_share[1] * 800)
    place_canvas_point_at_viewport_position(view, area, anchor, pointer)
    _assert_still(anchor, _under(view, area, pointer), 1.0)

    # In, out until the image is smaller than the viewport, and in again.
    smaller = False
    # One notch is one zoom level (x2): in, out below the viewport, and back to 1.
    for delta in (120,) * 2 + (-120,) * 5 + (120,) * 3:
        before = _under(view, area, pointer)
        _wheel(view, area, pointer, delta)
        _assert_still(before, _under(view, area, pointer), view.scale_factor)
        smaller |= view.width() < viewport.width() and view.height() < viewport.height()
    assert smaller
    assert view.scale_factor == pytest.approx(1.0)


@pytest.mark.parametrize("corner", ["top-left", "bottom-right"])
def test_zooming_with_the_pointer_in_a_viewport_corner_zooms_into_the_image_corner(
    qtbot, corner,
):
    # After "Fit" the image touches two viewport edges. With the pointer in a
    # viewport corner the zoom brings that image corner a quarter of the
    # viewport diagonal in and keeps it there, a quarter left empty.
    view, area, transform = _pane(qtbot)
    transform.fit_to_viewport()
    viewport = area.viewport()
    width, height = viewport.width(), viewport.height()
    pointer = QPointF(2, 2) if corner == "top-left" else QPointF(width - 2, height - 2)
    for step in range(6):
        _wheel(view, area, pointer, 120)
        if step >= 2:
            gaps = _gaps(view, area)
            near = gaps[:2] if corner == "top-left" else gaps[2:]
            assert near == (width // 4, height // 4), step
    assert view.width() > width and view.height() > height


def test_zooming_with_the_pointer_at_a_viewport_edge_brings_that_image_edge_in(qtbot):
    view, area, transform = _pane(qtbot)
    transform.fit_to_viewport()
    viewport = area.viewport()
    width, height = viewport.width(), viewport.height()
    pointer = QPointF(2, height / 2)
    for _ in range(5):
        _wheel(view, area, pointer, 120)
    left, top, _right, bottom = _gaps(view, area)
    assert left == width // 4
    assert top < 0 and bottom < 0 and abs(top - bottom) <= 2  # zoomed about the middle


def test_the_pull_fades_into_the_viewport_and_ignores_far_edges():
    # Pointer on the viewport edge: the whole way to the quarter line.
    assert edge_pull(-50.0, 900.0, 400.0, 0.0) == pytest.approx(150.0)
    # Half way through the quarter band: a quarter of the way.
    assert edge_pull(-50.0, 900.0, 400.0, 50.0) == pytest.approx(37.5)
    # Outside the band, or with the edge already in: nothing.
    assert edge_pull(-50.0, 900.0, 400.0, 100.0) == 0.0
    assert edge_pull(120.0, 900.0, 400.0, 0.0) == 0.0
    # The right edge comes in towards the left.
    assert edge_pull(-500.0, 450.0, 400.0, 400.0) == pytest.approx(-150.0)
    # An edge two viewports away is not what the pointer asks for.
    assert edge_pull(-800.0, 900.0, 400.0, 0.0) == 0.0
    # A zoom anchored outside the viewport is not a pointer at its edge.
    assert edge_pull(-50.0, 900.0, 400.0, -10.0) == 0.0
    assert edge_pull(-500.0, 450.0, 400.0, 410.0) == 0.0


def test_wheel_on_the_margin_keeps_the_nearest_image_corner_and_ctrl_wheel_scrolls(qtbot):
    view, area, _transform = _pane(qtbot)
    viewport = area.viewport()
    area.horizontalScrollBar().setValue(area.horizontalScrollBar().minimum())
    area.verticalScrollBar().setValue(area.verticalScrollBar().minimum())
    margin_point = QPointF(20, 20)
    assert not view.geometry().contains(margin_point.toPoint())
    corner = QPoint(view.pos())

    def turn(delta, modifiers=Qt.KeyboardModifier.NoModifier):
        event = QWheelEvent(
            margin_point, QPointF(viewport.mapToGlobal(margin_point)), QPoint(), QPoint(0, delta),
            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(viewport, event)
        _settle(view)

    # The image does not run away from the pointer on the margin.
    turn(120)
    assert view.scale_factor == pytest.approx(2.0)
    assert view.pos() == corner
    turn(-120)
    turn(-120)
    assert view.scale_factor == pytest.approx(0.5)
    assert view.pos() == corner

    vertical = area.verticalScrollBar().value()
    turn(-120, Qt.KeyboardModifier.ControlModifier)
    assert view.scale_factor == pytest.approx(0.5)
    assert area.verticalScrollBar().value() > vertical


def test_wheel_zoom_keeps_the_pointer_point_in_the_linked_workspace(qtbot):
    # The workspace restores a pane's centre when its viewport is resized,
    # and a restore pending from a resize must not bring back the centre
    # from before a later zoom.
    view = CanvasWidgetView()
    area = QScrollArea()
    area.setWidget(view)
    pane = CanvasPaneWidget(pane_id="primary", canvas_view=view, scroll_area=area)
    workspace = CanvasWorkspaceWidget(primary_pane=pane)
    hub = CanvasProjectionHub()
    hub.register_pane("primary", view, visibility_owner=pane)
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(workspace)
    window.resize(700, 500)
    CanvasViewportLinkController(workspace=workspace, projection_hub=hub, parent=window)
    window.show()
    qtbot.waitExposed(window)
    source = _source()
    hub.publish_source(source, source.context, source_revision=1, context_revision=1)
    transform = ViewTransformController(
        SimpleNamespace(update_status_bar=lambda _message: None), view, area, ZoomManager(),
    )
    transform.fit_to_viewport()
    qtbot.wait(60)
    viewport = area.viewport()
    pointer = QPointF(viewport.width() * 0.6, viewport.height() * 0.6)
    for _ in range(3):
        before = _under(view, area, pointer)
        transform.wheel_zoom_at(QPointF(view.mapFrom(viewport, pointer)), 120)
        qtbot.wait(60)  # queued layout and any centre restore
        _assert_still(before, _under(view, area, pointer), view.scale_factor)

    # A resize notice queues a centre restore; the zoom right after it wins.
    QApplication.sendEvent(viewport, QResizeEvent(viewport.size(), viewport.size()))
    before = _under(view, area, pointer)
    transform.wheel_zoom_at(QPointF(view.mapFrom(viewport, pointer)), 120)
    qtbot.wait(60)
    _assert_still(before, _under(view, area, pointer), view.scale_factor)


def test_middle_drag_on_the_margin_pans_and_a_click_keeps_the_canvas_focus(qtbot):
    view, area, _transform = _pane(qtbot)
    viewport = area.viewport()
    horizontal, vertical = area.horizontalScrollBar(), area.verticalScrollBar()
    horizontal.setValue(horizontal.minimum())
    vertical.setValue(vertical.minimum())
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    start = QPoint(10, 10)
    QTest.mousePress(viewport, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, start)
    assert view.input_state().is_panning
    assert viewport.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    QTest.mouseMove(viewport, start + QPoint(-60, -40))
    QTest.mouseRelease(
        viewport, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier,
        start + QPoint(-60, -40),
    )
    assert (horizontal.value(), vertical.value()) == (
        horizontal.minimum() + 60, vertical.minimum() + 40)
    assert not view.input_state().is_panning
    # Back to the idle cursor of the margin: the open hand that drags the view.
    assert viewport.cursor().shape() == Qt.CursorShape.OpenHandCursor

    # A left click on the margin starts no tool and does not move the focus.
    pressed = []
    view.mouse_press_signal.connect(pressed.append)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    assert pressed == []
    assert view.hasFocus()


def test_left_drag_on_the_margin_pans_and_starts_no_tool(qtbot):
    view, area, _transform = _pane(qtbot)
    viewport = area.viewport()
    horizontal, vertical = area.horizontalScrollBar(), area.verticalScrollBar()
    horizontal.setValue(horizontal.minimum())
    vertical.setValue(vertical.minimum())
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    pressed, moved = [], []
    view.mouse_press_signal.connect(pressed.append)
    view.mouse_move_signal.connect(moved.append)
    start = QPoint(12, 14)
    assert not view.geometry().contains(start)
    # The empty field shows that it can be dragged before any press.
    assert viewport.cursor().shape() == Qt.CursorShape.OpenHandCursor

    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    assert view.input_state().is_panning
    assert viewport.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    QTest.mouseMove(viewport, start + QPoint(-50, -30))
    QTest.mouseRelease(
        viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        start + QPoint(-50, -30),
    )

    assert (horizontal.value(), vertical.value()) == (
        horizontal.minimum() + 50, vertical.minimum() + 30)
    assert not view.input_state().is_panning
    assert viewport.cursor().shape() == Qt.CursorShape.OpenHandCursor
    # The drag never reached the tools of the image.
    assert pressed == [] and moved == []
    assert view.hasFocus()

    # A press over the image still belongs to the current tool.
    inside = view.rect().center()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, inside)
    assert len(pressed) == 1 and not view.input_state().is_panning
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, inside)


def test_space_drag_on_the_margin_pans(qtbot):
    view, area, _transform = _pane(qtbot)
    viewport = area.viewport()
    horizontal = area.horizontalScrollBar()
    horizontal.setValue(horizontal.minimum())
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    QTest.keyPress(view, Qt.Key.Key_Space)
    start = QPoint(10, 100)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(viewport, start + QPoint(-30, 0))
    QTest.mouseRelease(
        viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        start + QPoint(-30, 0),
    )
    QTest.keyRelease(view, Qt.Key.Key_Space)
    assert horizontal.value() == horizontal.minimum() + 30


def test_hundred_percent_and_buttons_zoom_around_the_viewport_centre(qtbot):
    view, area, transform = _pane(qtbot)
    viewport = area.viewport()
    area.horizontalScrollBar().setValue(area.horizontalScrollBar().minimum() + 40)
    centre = QPointF(viewport.rect().center())
    for command in (transform.zoom_in, transform.zoom_in, transform.reset_zoom):
        before = _under(view, area, centre)
        command()
        _assert_still(before, _under(view, area, centre), view.scale_factor)
    assert view.scale_factor == 1.0


@pytest.mark.parametrize("command", ["fit_to_viewport", "reset_zoom", "zoom_out"])
def test_explicit_canvas_zoom_cancels_the_wheel_in_flight(qtbot, command):
    view, area, transform = _pane(qtbot)
    transform.smooth_wheel_zoom_at(QPointF(90, 60), 120)
    assert transform.smooth_wheel.running
    expected = getattr(transform, command)()
    assert not transform.smooth_wheel.running
    assert view.scale_factor == pytest.approx(expected)


def test_fit_centres_the_image(qtbot):
    view, area, transform = _pane(qtbot)
    viewport = area.viewport()
    size = viewport.size()
    area.horizontalScrollBar().setValue(area.horizontalScrollBar().minimum())
    transform.fit_to_viewport()
    qtbot.wait(20)
    assert viewport.size() == size  # the scroll bars stay, the viewport keeps its size
    assert view.width() <= viewport.width() and view.height() <= viewport.height()
    assert min(viewport.width() - view.width(), viewport.height() - view.height()) == 0
    assert abs(view.x() * 2 + view.width() - viewport.width()) <= 1
    assert abs(view.y() * 2 + view.height() - viewport.height()) <= 1


def test_the_navigator_shows_only_the_image_part_of_the_viewport(qtbot):
    view, area, transform = _pane(qtbot)
    overlay = CanvasNavigatorOverlay(area.viewport())
    navigator = NavigatorController(canvas_view=view, scroll_area=area, overlay=overlay)
    navigator.set_source(_source())
    area.horizontalScrollBar().setValue(area.horizontalScrollBar().minimum())
    area.verticalScrollBar().setValue(0)
    state = navigator.update_state()
    width = area.viewport().width()
    assert state.visible_image_rect[0] == 0.0
    assert state.visible_image_rect[2] == pytest.approx(width - width // 4)
    assert state.has_overflow

    # A fitted image has nothing to navigate to, although it can still move.
    transform.fit_to_viewport()
    assert not navigator.update_state().has_overflow


def test_a_canvas_without_an_image_keeps_the_plain_scroll_area():
    view = CanvasWidgetView()
    area = QScrollArea()
    area.setWidget(view)
    area.resize(300, 200)
    area.show()
    QApplication.processEvents()
    bar = area.horizontalScrollBar()
    assert bar.minimum() == 0 and bar.maximum() == view.width() - area.viewport().width()
    bar.setValue(30)
    assert view.x() == -30
    # Without an image the viewport is not a handle: no hand and no drag.
    viewport = area.viewport()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(viewport.width() - 5, viewport.height() - 5))
    assert not view.input_state().is_panning
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       QPoint(viewport.width() - 5, viewport.height() - 5))
    area.close()


def test_wheel_zoom_is_proportional_to_the_turn():
    # One notch is one zoom level, as on web maps.
    assert CANVAS_ZOOM.wheel_scale(1.0, 120) == pytest.approx(2.0)
    assert CANVAS_ZOOM.wheel_scale(1.0, -120) == pytest.approx(0.5)
    half = CANVAS_ZOOM.wheel_scale(1.0, 60)
    assert half == pytest.approx(2.0 ** 0.5)
    assert CANVAS_ZOOM.wheel_scale(half, 60) == pytest.approx(2.0)
    assert CANVAS_ZOOM.wheel_scale(2.0, 0) == 2.0
    assert CANVAS_ZOOM.wheel_scale(60.0, 1200) == CANVAS_ZOOM.maximum
    with pytest.raises(ValueError):
        CANVAS_ZOOM.wheel_scale(1.0, "up")


def test_a_fitted_length_is_not_a_pixel_longer_from_float_noise():
    assert 800 * (498 / 800) > 498
    assert covering_pixels(800 * (498 / 800)) == 498
    assert covering_pixels(498.2) == 499
