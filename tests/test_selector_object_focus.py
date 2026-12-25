import math
import os

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.view_transform_controller import (
    ViewTransformController,
)
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    return QApplication.instance() or QApplication([])


def _canvas_in_scroll_area():
    app = _app()
    image = QImage(1000, 800, QImage.Format.Format_RGBA8888)
    image.fill(QColor(1, 2, 3))
    view = CanvasWidgetView()
    view.set_base_pixmap(QPixmap.fromImage(image))
    scroll = QScrollArea()
    scroll.resize(400, 300)
    scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()
    return app, view, scroll


def test_fit_bounds_scales_and_centers_object_in_viewport():
    app, view, scroll = _canvas_in_scroll_area()
    viewport = scroll.viewport()
    viewport_width = viewport.width()
    viewport_height = viewport.height()

    scale = ZoomManager().fit_bounds_to_viewport(
        view,
        scroll,
        (200.0, 100.0, 100.0, 50.0),
    )
    expected_scale = min(
        (viewport_width - 64.0) / 100.0,
        (viewport_height - 64.0) / 50.0,
    )

    assert math.isclose(scale, expected_scale)
    assert math.isclose(view.scale_factor, expected_scale)
    expected_h = round(250.0 * scale - viewport.width() / 2.0)
    expected_v = round(125.0 * scale - viewport.height() / 2.0)
    assert abs(scroll.horizontalScrollBar().value() - expected_h) <= 1
    assert abs(scroll.verticalScrollBar().value() - expected_v) <= 1
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(
    "bounds",
    [
        (0.0, 0.0, 10.0, -1.0),
        (0.0, 0.0, math.inf, 10.0),
        (0.0, 0.0),
    ],
)
def test_fit_bounds_rejects_invalid_bounds(bounds):
    app, view, scroll = _canvas_in_scroll_area()

    with pytest.raises(ValueError):
        ZoomManager().fit_bounds_to_viewport(view, scroll, bounds)

    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_fit_bounds_accepts_point_and_line_objects():
    app, view, scroll = _canvas_in_scroll_area()

    scale = ZoomManager().fit_bounds_to_viewport(
        view,
        scroll,
        (200.0, 100.0, 0.0, 0.0),
    )

    assert 1.0 < scale <= CANVAS_ZOOM.maximum
    assert scroll.horizontalScrollBar().value() > 0
    assert scroll.verticalScrollBar().value() > 0
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_focus_canvas_bounds_reports_applied_scale():
    class MainWindow:
        status = ""

        def update_status_bar(self, text):
            self.status = text

    class ZoomManagerStub:
        def fit_bounds_to_viewport(self, canvas_view, scroll_area, bounds):
            assert bounds == (10.0, 20.0, 30.0, 40.0)
            return 2.5

    main_window = MainWindow()
    controller = ViewTransformController(
        main_window,
        object(),
        object(),
        ZoomManagerStub(),
    )

    controller.focus_canvas_bounds((10.0, 20.0, 30.0, 40.0))

    assert main_window.status == "Объект в фокусе. Масштаб: 2.50x"
