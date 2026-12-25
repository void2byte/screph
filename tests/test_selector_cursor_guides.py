from types import SimpleNamespace

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from screen_selector.cursor_guides import (
    CURSOR_GUIDES_CURSOR_MODE_COUPLED,
    CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
)
from screen_selector.selector.ui.canvas.rendering.projection_builder import (_cursor_guides_payload)
from screen_selector.selector.ui.canvas.rendering.cursor_guides_renderer import (CursorGuidesRenderer)
from screen_selector.shared.enums import InteractionMode


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


def _controller(mode: InteractionMode, values=None):
    return SimpleNamespace(
        mode=mode,
        current_mouse_pos=QPointF(20, 15),
        main_window_logic=SimpleNamespace(
            settings_manager=_SettingsManager(values)
        ),
    )


def test_cursor_guides_payload_is_visible_only_in_creation_modes():
    creation_payload = _cursor_guides_payload(
        _controller(InteractionMode.CREATE_MAGNETIC_LASSO)
    )
    select_payload = _cursor_guides_payload(_controller(InteractionMode.SELECT))

    assert creation_payload["enabled"] is True
    assert creation_payload["cursor_mode"] == CURSOR_GUIDES_CURSOR_MODE_SYSTEM
    assert creation_payload["horizontal"] is True
    assert creation_payload["vertical"] is True
    assert "point" not in creation_payload
    assert select_payload["enabled"] is False


def test_cursor_guides_resolve_global_event_point_in_current_view(qapp):
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view.scale_factor = 2.0
    view.cursor_guides_payload = {
        "enabled": True,
        "cursor_mode": CURSOR_GUIDES_CURSOR_MODE_COUPLED,
    }

    global_point = view.mapToGlobal(QPoint(46, 34))
    view.set_cursor_guides_global_point(QPointF(global_point))

    assert view._cursor_guides_draw_payload()["point"] == QPointF(23, 17)


def test_system_cursor_mode_samples_live_pointer_when_overlay_is_painted(qapp):
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view.scale_factor = 2.0
    view.cursor_guides_payload = {
        "enabled": True,
        "cursor_mode": CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
    }
    view.underMouse = lambda: True
    live_global_point = view.mapToGlobal(QPoint(46, 34))
    view._system_cursor_global_point = lambda: QPointF(live_global_point)
    stored_global_point = view.mapToGlobal(QPoint(10, 12))
    view.set_cursor_guides_global_point(QPointF(stored_global_point))

    assert view._cursor_guides_draw_payload()["point"] == QPointF(23, 17)


def test_cursor_guides_queue_only_the_lightweight_overlay(qapp):
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view.cursor_guides_payload = {"enabled": True, "cursor_mode": CURSOR_GUIDES_CURSOR_MODE_SYSTEM}
    overlay_updates = []
    full_canvas_updates = []
    view._interaction_overlay.update = lambda: overlay_updates.append(True)
    view.update = lambda: full_canvas_updates.append(True)

    global_point = view.mapToGlobal(QPoint(31, 19))
    view.set_cursor_guides_global_point(QPointF(global_point))

    assert overlay_updates == [True]
    assert full_canvas_updates == []


def test_pointer_move_without_guides_leaves_the_overlay_alone(qapp):
    """The translucent overlay covers the pane: its update repaints the scene.

    Without guides or a synthetic cursor nothing in it follows the pointer, so
    a plain move must not queue it (one full Canvas paint per move).
    """
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    view = CanvasWidgetView()
    view.cursor_guides_payload = {"enabled": False}
    overlay_updates = []
    full_canvas_updates = []
    view._interaction_overlay.update = lambda: overlay_updates.append(True)
    view.update = lambda: full_canvas_updates.append(True)

    for x in (31, 32, 40):
        view.set_cursor_guides_global_point(QPointF(view.mapToGlobal(QPoint(x, 19))))

    assert overlay_updates == []
    assert full_canvas_updates == []


def test_cursor_guides_deliver_queued_overlay_paint_on_next_event_cycle(qtbot):
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.resize(320, 240)
    view.show()
    qtbot.waitUntil(view.isVisible)
    qtbot.wait(0)  # Drain the initial show paint before observing pointer updates.

    paints = []

    class PaintCounter(QObject):
        def eventFilter(self, _watched, event):
            if event.type() == QEvent.Type.Paint:
                paints.append(True)
            return False

    counter = PaintCounter(view)
    view._interaction_overlay.installEventFilter(counter)
    global_point = view.mapToGlobal(QPoint(31, 19))
    view.set_cursor_guides_global_point(QPointF(global_point))
    assert paints == []
    qtbot.waitUntil(lambda: bool(paints), timeout=2000)


def test_unchanged_projection_does_not_force_repeated_overlay_repaints(qapp):
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
    view = CanvasWidgetView()
    paints = []
    view._interaction_overlay.repaint = lambda: paints.append(True)
    guides = dict(view.cursor_guides_payload, enabled=True)
    view._set_cursor_guides_payload(guides)
    view._set_cursor_guides_payload(dict(guides))
    draft = {"geometry_type": "rect", "bbox": [1, 2, 30, 40]}
    view.set_region_draft_overlay(draft)
    view.set_region_draft_overlay(dict(draft))
    assert paints == [True, True]


def test_enabled_guides_couple_cross_cursor_to_the_overlay(qapp):
    from PySide6.QtCore import Qt
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view._set_cursor_guides_payload(
        {
            "enabled": True,
            "cursor_mode": CURSOR_GUIDES_CURSOR_MODE_COUPLED,
        }
    )
    view.set_custom_cursor(Qt.CursorShape.CrossCursor)
    global_point = view.mapToGlobal(QPoint(31, 19))
    view.set_cursor_guides_global_point(QPointF(global_point))

    assert view.cursor().shape() == Qt.CursorShape.BlankCursor
    assert view._cursor_guides_draw_payload()["draw_cursor"] is True

    view.set_input_cursor_override(Qt.CursorShape.OpenHandCursor)
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor
    assert view._cursor_guides_draw_payload()["draw_cursor"] is False

    view.set_input_cursor_override(None)
    assert view.cursor().shape() == Qt.CursorShape.BlankCursor
    view.set_cursor_guides_global_point(None)
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor


def test_system_cursor_mode_preserves_native_crosshair(qapp):
    from PySide6.QtCore import Qt
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view._set_cursor_guides_payload(
        {
            "enabled": True,
            "cursor_mode": CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
        }
    )
    view.set_custom_cursor(Qt.CursorShape.CrossCursor)
    global_point = view.mapToGlobal(QPoint(31, 19))
    view.set_cursor_guides_global_point(QPointF(global_point))

    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    assert view._cursor_guides_draw_payload()["draw_cursor"] is False


def test_pointer_frames_repaint_only_the_lightweight_overlay(qapp):
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    overlay_repaints = []
    full_canvas_updates = []
    view._interaction_overlay.repaint = lambda: overlay_repaints.append(True)
    view.update = lambda: full_canvas_updates.append(True)

    view.set_region_draft_overlay(
        {"type": "rect", "bbox": {"x": 3, "y": 4, "w": 20, "h": 10}}
    )
    view.set_object_marquee_overlay(
        {"enabled": True, "rect": (2, 3, 18, 14)}
    )

    assert overlay_repaints == [True, True]
    assert full_canvas_updates == []


def test_input_cursor_override_restores_tool_crosshair_without_arrow_frame(qapp):
    from PySide6.QtCore import Qt
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

    view = CanvasWidgetView()
    view.set_custom_cursor(Qt.CursorShape.CrossCursor)
    view.set_input_cursor_override(Qt.CursorShape.OpenHandCursor)
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor

    view.set_input_cursor_override(None)

    assert view.cursor().shape() == Qt.CursorShape.CrossCursor


def test_cursor_guides_payload_respects_visibility_and_axis_settings():
    payload = _cursor_guides_payload(
        _controller(
            InteractionMode.CREATE,
            {
                "selection.geometry.cursor_guides_enabled": False,
                "selection.geometry.cursor_guides_cursor_mode": (
                    CURSOR_GUIDES_CURSOR_MODE_COUPLED
                ),
                "selection.geometry.cursor_guides_horizontal": False,
                "selection.geometry.cursor_guides_vertical": True,
                "selection.geometry.cursor_guides_color": "#123456",
            },
        )
    )

    assert payload["enabled"] is False
    assert payload["cursor_mode"] == CURSOR_GUIDES_CURSOR_MODE_COUPLED
    assert payload["horizontal"] is False
    assert payload["vertical"] is True
    assert payload["color"] == "#123456"


def test_cursor_guides_renderer_draws_both_lines_through_cursor():
    image = QImage(40, 30, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    try:
        drawn = CursorGuidesRenderer().draw(
            painter,
            {
                "enabled": True,
                "horizontal": True,
                "vertical": True,
                "point": QPointF(20, 15),
                "color": "#ff0000",
                "width": 1.0,
                "opacity_percent": 100,
                "dashed": False,
            },
            bounds=QRectF(0, 0, 40, 30),
            scale_factor=1.0,
        )
    finally:
        painter.end()

    assert drawn
    assert image.pixelColor(20, 5).red() > 200
    assert image.pixelColor(5, 15).red() > 200
    assert image.pixelColor(5, 5) == QColor("white")


def test_cursor_guides_renderer_skips_disabled_payload():
    image = QImage(20, 20, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    try:
        drawn = CursorGuidesRenderer().draw(
            painter,
            {"enabled": False, "point": QPointF(10, 10)},
            bounds=QRectF(0, 0, 20, 20),
            scale_factor=1.0,
        )
    finally:
        painter.end()

    assert not drawn
    assert image.pixelColor(10, 10) == QColor("white")


def test_cursor_guides_renderer_draws_coupled_cursor_at_the_guide_point():
    background = QColor("#334455")
    image = QImage(50, 40, QImage.Format.Format_ARGB32)
    image.fill(background)
    painter = QPainter(image)
    try:
        drawn = CursorGuidesRenderer().draw(
            painter,
            {
                "enabled": True,
                "horizontal": False,
                "vertical": False,
                "point": QPointF(25, 20),
                "draw_cursor": True,
            },
            bounds=QRectF(0, 0, 50, 40),
            scale_factor=1.0,
        )
    finally:
        painter.end()

    assert drawn
    assert image.pixelColor(25, 20).red() > 200
    assert image.pixelColor(33, 20) != background
