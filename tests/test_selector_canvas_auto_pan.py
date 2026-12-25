import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.ui.canvas.interaction.auto_pan import (SelectionAutoPanController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)


_APP = QApplication.instance() or QApplication([])


class _SettingsManager:
    def __init__(self, *, enabled=True, speed_percent=100):
        self._enabled = bool(enabled)
        self._speed_percent = int(speed_percent)

    def get_setting(self, key, default=None, expected_type=None):
        values = {
            "selection.geometry.auto_pan_enabled": self._enabled,
            "selection.geometry.auto_pan_speed_percent": self._speed_percent,
        }
        value = values.get(str(key), default)
        return expected_type(value) if expected_type is not None else value


class _Event:
    def __init__(self, x: float, y: float):
        self._position = QPointF(float(x), float(y))

    def position(self):
        return QPointF(self._position)

    def buttons(self):
        return Qt.MouseButton.LeftButton

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier


def _make_auto_pan(*, enabled=True, speed_percent=100):
    view = CanvasWidgetView()
    view.resize(500, 400)

    scroll_area = QScrollArea()
    scroll_area.setWidgetResizable(False)
    scroll_area.setWidget(view)
    scroll_area.resize(120, 100)
    scroll_area.horizontalScrollBar().setRange(0, 380)
    scroll_area.verticalScrollBar().setRange(0, 300)
    scroll_area.show()
    _APP.processEvents()

    element_controller = SimpleNamespace(
        is_creating_element=True,
        is_creating_lasso=False,
        is_moving_element=False,
        is_resizing_element=False,
    )
    main_window = SimpleNamespace(
        settings_manager=_SettingsManager(
            enabled=enabled,
            speed_percent=speed_percent,
        ),
        scroll_area=scroll_area,
        update_status_bar=lambda _message: None,
    )
    canvas_controller = SimpleNamespace(
        view=view,
        element_controller=element_controller,
        feature_controller=None,
        main_window_logic=main_window,
    )
    return SelectionAutoPanController(canvas_controller), scroll_area


def test_selection_auto_pan_moves_scrollbar_near_viewport_edge():
    auto_pan, scroll_area = _make_auto_pan(speed_percent=100)

    step = auto_pan._scroll_step_for_event(_Event(118, 50))

    assert step.x() > 0
    assert step.y() == 0
    assert auto_pan._scroll_by(step) is True
    assert scroll_area.horizontalScrollBar().value() > 0


def test_selection_auto_pan_speed_setting_scales_step():
    normal, _normal_scroll = _make_auto_pan(speed_percent=100)
    fast, _fast_scroll = _make_auto_pan(speed_percent=200)

    normal_step = normal._scroll_step_for_event(_Event(118, 50))
    fast_step = fast._scroll_step_for_event(_Event(118, 50))

    assert fast_step.x() > normal_step.x()


def test_selection_auto_pan_disabled_returns_zero_step():
    auto_pan, _scroll_area = _make_auto_pan(enabled=False)

    auto_pan.update_from_mouse_move(_Event(118, 50))

    assert not auto_pan._timer.isActive()


def test_selection_auto_pan_uses_active_workspace_scroll_area():
    auto_pan, primary_scroll = _make_auto_pan()
    active_scroll = QScrollArea()
    auto_pan._canvas_controller.main_window_logic.active_scroll_area = active_scroll

    assert auto_pan._scroll_area() is active_scroll
    assert auto_pan._scroll_area() is not primary_scroll


def test_selection_auto_pan_timer_rejects_stale_interaction_revision():
    auto_pan, _scroll = _make_auto_pan()
    auto_pan._canvas_controller.interaction_context = SimpleNamespace(
        interaction_revision=9
    )
    auto_pan._interaction_revision = 8
    auto_pan.stop = MagicMock()

    auto_pan._on_timeout()

    auto_pan.stop.assert_called_once_with()
