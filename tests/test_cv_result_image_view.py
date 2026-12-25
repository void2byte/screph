from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.cv.widgets.result_image_view import ResultImageView


def _image(width: int = 80, height: int = 60) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(17, 34, 51, 128))
    image.setPixelColor(2, 3, QColor(200, 100, 50, 77))
    return image


def _shown_view(qtbot, *, size=(400, 300)) -> ResultImageView:
    view = ResultImageView()
    qtbot.addWidget(view)
    view.resize(*size)
    view.show()
    qtbot.waitExposed(view)
    return view


def _send_wheel(view: ResultImageView, delta: int) -> None:
    position = QPointF(view.viewport().rect().center())
    event = QWheelEvent(
        position,
        view.viewport().mapToGlobal(position.toPoint()),
        QPoint(),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(view.viewport(), event)


def _send_mouse_move(view: ResultImageView, position: QPoint) -> None:
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(position),
        QPointF(view.viewport().mapToGlobal(position)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.viewport(), event)


def test_result_image_view_retains_detached_pixels_and_resets_empty_state(qtbot):
    view = _shown_view(qtbot)
    source = _image()

    view.set_image(source)
    source.fill(QColor("red"))
    returned = view.image
    assert returned is not None
    assert returned.pixelColor(2, 3).getRgb() == (200, 100, 50, 77)
    returned.fill(QColor("blue"))
    assert view.image is not None
    assert view.image.pixelColor(2, 3).getRgb() == (200, 100, 50, 77)
    assert len(view.scene().items()) == 1

    view.zoom_by(2.0)
    view.set_image(None, empty_text="Result is unavailable")

    assert view.image is None
    assert view.scene().items() == []
    assert math.isclose(view.transform().m11(), 1.0)
    assert view.findChild(QLabel, "resultImageViewEmptyText").text() == "Result is unavailable"
    assert view._empty_label.isVisible()


def test_result_image_view_wraps_long_empty_text_at_usable_viewport_width(qtbot):
    view = _shown_view(qtbot)
    long_text = "A localized status message " * 30
    view.set_image(None, empty_text=long_text)

    minimum = view.minimumSizeHint()
    assert minimum.width() == 240
    assert minimum.height() >= view._empty_label.heightForWidth(minimum.width())


def test_result_image_view_refits_on_resize_only_in_fit_mode(qtbot):
    view = _shown_view(qtbot, size=(400, 300))
    view.set_image(_image(1600, 800))
    fit_scale = view.transform().m11()

    view.resize(800, 300)
    qtbot.waitUntil(lambda: not math.isclose(view.transform().m11(), fit_scale))
    wider_fit_scale = view.transform().m11()

    view.actual_size()
    view.resize(500, 300)
    assert math.isclose(view.transform().m11(), 1.0)
    assert wider_fit_scale > fit_scale


def test_result_image_view_wheel_and_keyboard_navigation_emit_current_scale(qtbot):
    view = _shown_view(qtbot)
    view.set_image(_image(1000, 800))
    scales: list[float] = []
    view.zoom_changed.connect(scales.append)
    fit_scale = view.transform().m11()

    _send_wheel(view, 120)
    wheel_scale = view.transform().m11()
    assert wheel_scale > fit_scale
    assert scales[-1] == wheel_scale

    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_1)
    assert math.isclose(view.transform().m11(), 1.0)
    QTest.keyClick(view, Qt.Key.Key_Plus)
    assert view.transform().m11() > 1.0
    QTest.keyClick(view, Qt.Key.Key_0)
    assert math.isclose(view.transform().m11(), fit_scale)

    view.actual_size()
    view.zoom_by(float("nan"))
    view.zoom_by(float("inf"))
    assert math.isclose(view.transform().m11(), 1.0)


def test_result_image_view_maps_hover_to_original_pixel_coordinates(qtbot):
    view = _shown_view(qtbot)
    view.set_image(_image(8, 6))
    view.actual_size()
    hovered: list[object] = []
    view.pixel_hovered.connect(hovered.append)

    inside = view.mapFromScene(QPointF(2.2, 3.2))
    _send_mouse_move(view, inside)
    assert hovered[-1] == (2, 3, 200, 100, 50, 77)

    outside = view.mapFromScene(QPointF(-1.0, -1.0))
    _send_mouse_move(view, outside)
    assert hovered[-1] is None


def test_result_image_view_uses_source_pixels_as_scene_units_at_high_dpr(qtbot):
    view = _shown_view(qtbot)
    image = _image(8, 6)
    image.setDevicePixelRatio(2.0)

    view.set_image(image)
    view.actual_size()

    scene_rect = view.scene().sceneRect()
    assert scene_rect.width() == 8.0
    assert scene_rect.height() == 6.0
    assert math.isclose(view.transform().m11(), 1.0)


def test_result_image_view_preview_replacement_preserves_zoom_and_pan(qtbot):
    view = _shown_view(qtbot)
    view.set_image(_image(1600, 1000))
    view.actual_size()
    view.zoom_by(1.5)
    view.centerOn(1100, 650)
    transform = view.transform()
    center = view.mapToScene(view.viewport().rect().center())
    item = view.scene().items()[0]

    replacement = _image(1600, 1000)
    replacement.fill(QColor("red"))
    view.set_image(replacement, preserve_view=True)

    assert view.transform() == transform
    assert view.mapToScene(view.viewport().rect().center()) == center
    assert view.scene().items()[0] is item
    assert not view._fit_mode
    assert view.image.pixelColor(2, 3) == QColor("red")

    view.set_image(_image(800, 600), preserve_view=True)
    assert view._fit_mode
