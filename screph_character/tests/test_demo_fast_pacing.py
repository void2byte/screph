"""Actual adaptive cursor, guarded Qt click and actor share one step budget."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QStackedWidget, QWidget

from screph_character.tests.test_demo_navigation_guard import navigation, ControlledPause


class ElapsedClock:
    def __init__(self, wall):
        self.wall = wall
        self.origin = wall.now

    def start(self):
        self.origin = self.wall.now

    def elapsed(self):
        return round((self.wall.now-self.origin)*1000)


def test_short_adaptive_cursor_does_not_wait_for_character_before_shared_hold(navigation, monkeypatch):
    surface = navigation
    wall = SimpleNamespace(now=100.)
    monkeypatch.setattr("screph_character.demos.robot_scenario.monotonic", lambda: wall.now)
    monkeypatch.setattr("screph_character.robot_actor.monotonic", lambda: wall.now)
    surface.actor.last_tick = wall.now
    surface.cursor.clock = ElapsedClock(wall)
    surface.cursor._has_position = True
    surface.cursor.position = QPointF(surface.viewport.mapTo(surface.host, surface.region().center()))
    flow = surface.execution._click_navigation(surface.viewport, surface.region, target_name="nearby-row")
    surface.flows.append(flow)
    travel = next(flow)
    assert surface.cursor.duration == pytest.approx(120.)
    wall.now += .12
    surface.actor._tick()
    assert travel.predicate()
    assert not surface.actor.approach_state.point_ready
    # No actor wait or second attention hold may be inserted here.
    before_click = next(flow)
    assert isinstance(before_click, ControlledPause)
    assert before_click.seconds == surface.execution.timing.before_click
    assert surface.observer.events == []
    wall.now += before_click.seconds
    # Simulate a delayed frame: the press path itself samples the actor clock.
    held = next(flow)
    assert held.seconds == surface.execution.timing.click_hold
    assert surface.actor.approach_state.point_ready
    assert len(surface.observer.events) == 1
    wall.now += held.seconds
    assert next(flow).seconds == surface.execution.timing.feedback
    assert len(surface.clicked) == 1
    flow.close()


def test_scene_crt_relocation_finishes_inside_existing_click_feedback(navigation, monkeypatch):
    surface = navigation
    host, execution = surface.host, surface.execution
    surface.container.move(0, 90)
    host.nav_list = surface.nav
    host._nav_items = [(item, index) for index, item in enumerate(surface.rows)]
    host._page_specs = [{"attr": name} for name in ("initial", "tray_app_tab", "last")]
    host.pages = QStackedWidget(host)
    host.pages.setGeometry(310, 0, 580, 700)
    for name in ("initial", "tray_app_tab", "last"):
        page = QWidget()
        setattr(host, name, page)
        host.pages.addWidget(page)
    host.pages.show()
    surface.nav.currentRowChanged.connect(host.pages.setCurrentIndex)
    surface.actor.raise_()
    captures = []
    monkeypatch.setattr(execution, "_capture", lambda name, **kw: captures.append(name))
    wall = SimpleNamespace(now=100.)
    monkeypatch.setattr("screph_character.demos.robot_scenario.monotonic", lambda: wall.now)
    monkeypatch.setattr("screph_character.robot_actor.monotonic", lambda: wall.now)
    surface.actor.last_tick = wall.now
    surface.cursor.clock = ElapsedClock(wall)
    flow = execution._navigate("tray_app_tab")
    surface.flows.append(flow)
    wall.now += next(flow).seconds
    travel = next(flow)
    wall.now += surface.cursor.duration/1000
    surface.actor._tick()
    assert travel.predicate()
    before_click = next(flow)
    assert before_click.seconds == execution.timing.before_click
    wall.now += before_click.seconds
    hold = next(flow)
    assert hold.seconds == execution.timing.click_hold
    wall.now += hold.seconds
    feedback = next(flow)
    assert feedback.seconds == execution.timing.feedback
    assert surface.clicked == [surface.item]
    assert host.pages.currentWidget() is host.tray_app_tab
    assert surface.actor.relocation.active
    assert surface.actor.relocation.phase == "disappearing"
    assert surface.actor.robot.pos() != QPointF(640, 200)
    wall.now += feedback.seconds
    with pytest.raises(StopIteration) as finished:
        next(flow)
    assert finished.value.value is host.tray_app_tab
    assert surface.actor.robot.pos() == QPointF(640, 200)
    assert surface.actor.power.state == "on"
    assert not surface.actor.relocation.active
    assert captures[-1] == "opened-tray_app_tab"
