"""Exercise the companion camera with the real Canvas, pasteboard and viewport links."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import QApplication, QMainWindow, QScrollArea

from screen_selector.selector.application.canvas.projection.hub import CanvasProjectionHub
from screen_selector.selector.application.canvas.workspace.viewport_link_controller import (
    CanvasViewportLinkController,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.companion_camera import CompanionCamera
from screen_selector.selector.ui.canvas.interaction.events import handle_mouse_wheel
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget
from screen_selector.selector.ui.view_transform_controller import ViewTransformController
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager


_BOX = QRectF(600.25, 300.5, 28.5, 18)


def _publish(hub, revision):
    image = QImage(1000, 800, QImage.Format.Format_RGB32)
    image.fill(revision)
    source = CanvasImageSource.from_qimage(image, source_ref=f"{revision}.png")
    hub.publish_source(source, source.context, source_revision=revision, context_revision=revision)


@pytest.fixture
def scene(qtbot):
    view, area = CanvasWidgetView(), QScrollArea()
    pane = CanvasPaneWidget(pane_id="primary", canvas_view=view, scroll_area=area)
    workspace = CanvasWorkspaceWidget(primary_pane=pane)
    hub = CanvasProjectionHub()
    hub.register_pane("primary", view, visibility_owner=pane)
    window = QMainWindow()
    qtbot.addWidget(window)
    window.canvas_workspace = workspace
    window.canvas_controller = SimpleNamespace(projection_hub=hub)
    window.canvas_map_layer = SimpleNamespace(covers_image=False)
    window.view_transform = ViewTransformController(window, view, area, ZoomManager())
    controller = SimpleNamespace(main_window_logic=window.view_transform)
    view.mouse_wheel_signal.connect(lambda event: handle_mouse_wheel(controller, event))
    window.setCentralWidget(workspace)
    window.resize(850, 600)
    CanvasViewportLinkController(workspace=workspace, projection_hub=hub, parent=window)
    with qtbot.waitExposed(window, timeout=30000):
        window.show()
    _publish(hub, 1)
    window.view_transform.fit_to_viewport()
    QApplication.processEvents()
    camera = CompanionCamera(window, window)
    return camera, window, view, area


def _advance(camera, progress):
    animation = camera._animation
    animation.setCurrentTime(round(animation.duration() * progress))


def _distance(view, area, point):
    viewport = area.viewport()
    position = view.mapTo(viewport, view.map_canvas_to_widget(point))
    return (position - QRectF(viewport.rect()).center()).manhattanLength()


def test_approach_and_idle_return_keep_the_target_in_view_and_leave_focus_alone(scene):
    camera, window, view, area = scene
    initial = view.scale_factor, view.pos()
    focus = QApplication.focusWidget()
    assert not camera.fit()
    assert camera.focus(_BOX) and camera.moving
    scales, distances = [], []
    for progress in (0, .1, .5, .9, 1):
        _advance(camera, progress)
        scales.append(view.scale_factor)
        distances.append(_distance(view, area, _BOX.center()))
    assert not camera.moving
    assert all(a < b for a, b in zip(scales, scales[1:]))
    assert all(a > b for a, b in zip(distances, distances[1:]))
    assert distances[-1] <= 1
    assert camera.fit() and camera.moving
    _advance(camera, .5)
    assert initial[0] < view.scale_factor < scales[-1]
    _advance(camera, 1)
    assert (view.scale_factor, view.pos()) == initial
    assert not camera.moving and not camera.fit()
    assert not window.view_transform.camera_commanded
    assert QApplication.focusWidget() is focus


def test_retarget_during_approach_at_same_scale_and_during_return(scene):
    camera, _, view, area = scene
    start = view.scale_factor
    other = _BOX.translated(-210, 135)
    assert camera.focus(_BOX)
    _advance(camera, .6)
    before = view.scale_factor, view.pos()
    assert camera.focus(other)
    assert (view.scale_factor, view.pos()) == before
    _advance(camera, 1)
    assert _distance(view, area, other.center()) <= 1
    assert camera.focus(_BOX)
    _advance(camera, 1)
    assert _distance(view, area, _BOX.center()) <= 1
    assert camera.fit()
    _advance(camera, .4)
    assert camera.focus(other)
    _advance(camera, 1)
    assert _distance(view, area, other.center()) <= 1
    assert camera.fit()
    _advance(camera, 1)
    assert view.scale_factor == start


def test_a_large_new_selection_releases_a_previous_closeup(scene):
    camera, _, view, _ = scene
    initial = view.scale_factor, view.pos()
    assert camera.focus(_BOX)
    _advance(camera, .7)
    assert camera.focus(QRectF(10, 10, 900, 600))
    _advance(camera, 1)
    assert (view.scale_factor, view.pos()) == initial
    assert not camera.fit()


def test_confirming_a_proposal_preserves_the_trip_and_hover_still_allows_fit(scene):
    camera, _, view, _ = scene
    initial = view.scale_factor
    assert camera.focus(_BOX)
    _advance(camera, .5)
    halfway = camera._animation.currentTime()
    assert camera.focus(_BOX) and camera._animation.currentTime() == halfway
    _advance(camera, 1)
    assert camera.focus(_BOX) and not camera.moving
    assert camera.fit()
    _advance(camera, .45)
    camera.hold()
    assert not camera.moving and view.scale_factor > initial
    assert camera.fit()
    _advance(camera, 1)
    assert view.scale_factor == initial
    assert not camera.fit()


@pytest.mark.parametrize("action", ["click", "scroll", "zoom", "wheel", "frame", "cancel"])
def test_interruption_gives_up_the_return_as_well(qtbot, scene, action):
    camera, window, view, area = scene
    interruptions = []
    camera.interrupted.connect(lambda: interruptions.append(True))
    assert camera.focus(_BOX)
    _advance(camera, .5)
    if action == "click":
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton)
    elif action == "scroll":
        _advance(camera, 1)
        bar = area.horizontalScrollBar()
        bar.setValue(bar.value() + 3)
    elif action == "zoom":
        window.view_transform.zoom_out()
    elif action == "wheel":
        assert camera.fit()
        _advance(camera, .35)
        point = view.mapFrom(area.viewport(), QPointF(100, 100))
        view.wheelEvent(QWheelEvent(
            point, view.mapToGlobal(point), QPoint(), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
            False,
        ))
        assert window.view_transform.smooth_wheel.running
        assert not camera.focus(_BOX)
        window.view_transform.smooth_wheel.stop()
    elif action == "frame":
        _publish(window.canvas_controller.projection_hub, 2)
    else:
        camera.cancel()
    assert not camera.moving and not camera.fit()
    assert len(interruptions) == (0 if action == "cancel" else 1)
    assert not window.view_transform.camera_commanded


def test_declines_large_or_invalid_target_and_other_views(scene):
    camera, window, view, _ = scene
    for bounds in (QRectF(), QRectF(-1, 0, 12, 12), QRectF(10, 10, 900, 600)):
        assert not camera.focus(bounds)
    window.canvas_map_layer.covers_image = True
    assert not camera.focus(_BOX)
    window.canvas_map_layer.covers_image = False
    view.set_image_crop_rect((0, 0, 900, 500))
    assert not camera.focus(_BOX)
    assert not camera.moving and not camera.fit()
