from PySide6.QtWidgets import QApplication

from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)


_APP = QApplication.instance() or QApplication([])


def test_canvas_view_keeps_none_base_pixmap_as_no_image_source():
    view = CanvasWidgetView()

    view.set_base_pixmap(None)

    assert view.base_pixmap is None
