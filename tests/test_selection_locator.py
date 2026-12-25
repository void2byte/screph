from __future__ import annotations

from contextlib import contextmanager

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.interaction import (navigation as selection_navigation)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)

_APP = QApplication.instance() or QApplication([])
SelectionNavigationAnimator = selection_navigation.SelectionNavigationAnimator


class _ScrollBar:
    def __init__(self, value: int = 0) -> None:
        self._value = value

    def value(self) -> int:
        return self._value

    def setValue(self, value: int) -> None:
        self._value = int(value)


class _Viewport:
    def __init__(self, width: int, height: int) -> None:
        self._width = width
        self._height = height
        self._updates_enabled = True

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def updatesEnabled(self) -> bool:
        return self._updates_enabled

    def setUpdatesEnabled(self, enabled: bool) -> None:
        self._updates_enabled = bool(enabled)

    def update(self) -> None:
        pass


class _ScrollArea:
    def __init__(self, width: int = 100, height: int = 80) -> None:
        self.hbar = _ScrollBar()
        self.vbar = _ScrollBar()
        self._viewport = _Viewport(width, height)

    def viewport(self) -> _Viewport:
        return self._viewport

    def horizontalScrollBar(self) -> _ScrollBar:
        return self.hbar

    def verticalScrollBar(self) -> _ScrollBar:
        return self.vbar


class _ViewWithScale:
    def __init__(self) -> None:
        self.scale_factor = 1.0
        self.applied_scales: list[float] = []

    def set_scale_factor(self, scale: float) -> None:
        self.scale_factor = float(scale)
        self.applied_scales.append(float(scale))

    @contextmanager
    def defer_view_state_notifications(self):
        yield

    def publish_view_state(self) -> None:
        pass


def test_selection_locator_uses_minimum_visible_screen_rect_for_tiny_element():
    view = CanvasWidgetView()
    view.set_scale_factor(2.0)
    view.update_render_data(
        elements={"tiny": ScreenElement(100, 200, 102, 203, id="tiny")},
        selected_id="tiny",
    )

    rect = view.selection_locator_widget_rect_for_element("tiny")

    assert rect is not None
    assert rect.center().x() == pytest.approx(202.0)
    assert rect.center().y() == pytest.approx(403.0)
    assert rect.width() == pytest.approx(36.0)
    assert rect.height() == pytest.approx(36.0)


def test_selection_locator_pulse_extent_is_large_enough_to_find_tiny_element():
    view = CanvasWidgetView()
    view.update_render_data(
        elements={"tiny": ScreenElement(10, 10, 11, 11, id="tiny")},
        selected_id="tiny",
    )

    rect = view.selection_locator_widget_rect_for_element(
        "tiny",
        include_pulse_extent=True,
    )

    assert rect is not None
    assert rect.width() == pytest.approx(64.0)
    assert rect.height() == pytest.approx(64.0)


def test_selection_locator_jump_state_fades_out_completely():
    start_expansion, start_alpha, _start_corner = (
        CanvasWidgetView._locator_jump_state(0.0)
    )
    mid_expansion, mid_alpha, _mid_corner = (
        CanvasWidgetView._locator_jump_state(0.5)
    )
    end_expansion, end_alpha, _end_corner = (
        CanvasWidgetView._locator_jump_state(1.0)
    )

    assert start_alpha > mid_alpha > end_alpha
    assert end_alpha == 0
    assert start_expansion >= 4.0
    assert mid_expansion >= 4.0
    assert end_expansion == pytest.approx(4.0)


def test_far_selection_navigation_plan_temporarily_zooms_out():
    plan = SelectionNavigationAnimator.build_plan(
        element_id="far",
        start_center_canvas=QPointF(10.0, 10.0),
        target_center_canvas=QPointF(900.0, 700.0),
        start_scale=4.0,
        viewport_width=300.0,
        viewport_height=220.0,
    )

    assert plan is not None
    assert plan.zooms_out
    assert plan.overview_scale < plan.start_scale
    assert plan.final_scale == pytest.approx(4.0)
    assert plan.duration_ms >= 850
    scale_at = SelectionNavigationAnimator.scale_for_progress
    assert scale_at(plan, 0.0) == pytest.approx(plan.start_scale)
    assert scale_at(plan, 0.5) == pytest.approx(plan.overview_scale)
    assert scale_at(plan, 1.0) == pytest.approx(plan.final_scale)


def test_near_selection_navigation_plan_keeps_current_zoom():
    plan = SelectionNavigationAnimator.build_plan(
        element_id="near",
        start_center_canvas=QPointF(100.0, 100.0),
        target_center_canvas=QPointF(120.0, 110.0),
        start_scale=2.0,
        viewport_width=300.0,
        viewport_height=220.0,
    )

    assert plan is not None
    assert not plan.zooms_out
    assert plan.overview_scale == pytest.approx(2.0)
    scale_at = SelectionNavigationAnimator.scale_for_progress
    assert scale_at(plan, 0.5) == pytest.approx(2.0)


def test_navigation_frame_applies_scale_and_centers_viewport():
    view = _ViewWithScale()
    scroll_area = _ScrollArea(width=100, height=80)

    SelectionNavigationAnimator._apply_viewport_center(
        view,
        scroll_area,
        QPointF(50.0, 40.0),
        2.0,
    )

    assert view.scale_factor == pytest.approx(2.0)
    assert scroll_area.hbar.value() == 50
    assert scroll_area.vbar.value() == 40


def test_navigation_plan_is_skipped_when_target_center_is_current_center():
    plan = SelectionNavigationAnimator.build_plan(
        element_id="same",
        start_center_canvas=QPointF(100.0, 100.0),
        target_center_canvas=QPointF(100.0, 100.0),
        start_scale=3.0,
        viewport_width=300.0,
        viewport_height=220.0,
    )

    assert plan is None


def test_selection_locator_pulse_repaints_only_its_surroundings(qtbot):
    """A pulse tick must not redraw the whole frame for three seconds."""
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    view.resize(600, 400)
    view.elements_to_draw = {"target": ScreenElement(200, 150, 260, 190, id="target")}
    view.selected_element_id = "target"
    regions = []
    view.update = lambda *args: regions.append(args)

    view.start_selection_locator("target")
    assert regions == [()]  # a new locator repaints everything once

    locator = view._selection_locator
    regions.clear()
    locator._advance()
    assert len(regions) == 1 and len(regions[0]) == 1
    dirty = regions[0][0]
    target = view.selection_locator_widget_rect_for_element("target").toAlignedRect()
    assert dirty.contains(target)
    assert dirty.width() < 200 and dirty.height() < 200
    # Everything a pulse frame draws stays inside the repainted area.
    expansion = max(locator.jump_state(step / 200)[0] for step in range(201))
    reach = int(expansion) + 13  # halo offset and half of its pen
    assert dirty.contains(target.adjusted(-reach, -reach, reach, reach))

    regions.clear()
    locator._duration_ms = 0  # the pulse ends: erase the last frame everywhere
    locator._advance()
    assert regions == [()]
    assert not locator.active

    regions.clear()
    view.start_selection_locator("target")
    locator.clear()
    assert regions == [(), ()]
