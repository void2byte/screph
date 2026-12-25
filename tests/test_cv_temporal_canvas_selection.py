from PySide6.QtCore import QPoint, Qt

from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)


def test_canvas_temporal_overlay_click_emits_stable_track_id(qtbot):
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.resize(200, 200)
    view.set_temporal_cv_overlay({
        "regions": [{"x": 10, "y": 10, "width": 50, "height": 40, "track_id": "track_7"}]
    })
    clicks = []
    view.temporal_overlay_clicked.connect(lambda track_id, payload: clicks.append((track_id, payload)))

    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))

    assert clicks[0][0] == "track_7"
