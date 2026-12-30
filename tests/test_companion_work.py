"""An agent receipt, camera, character and the real source view share one stage."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.selector.ui.canvas.companion import CanvasCompanion
from screen_selector.selector.ui.canvas.companion_target import source_area, visible_canvas, work_area
from tests.test_companion_camera import scene


class _Agent(QObject):
    """The place of the agent on the Canvas and its row in the list, both without their owners."""

    anchors_changed = Signal()
    changed = Signal()
    lines = ()
    key, sign, words = "agent", "", ""

    def anchors(self):
        return ()

    def publish(self, place):
        self.lines = (SimpleNamespace(place=place, frame=3),) if place is not None else ()
        self.anchors_changed.emit()


def _finish(animation):
    animation.setCurrentTime(animation.duration())


@pytest.fixture
def stage(scene, tmp_path, monkeypatch):
    _, window, view, area = scene
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    pane = window.canvas_workspace.primary_pane()
    pane.set_navigation_widget(QWidget())
    window.canvas_map_layer.minimap = None
    window.capture_bridge = SimpleNamespace(pending_frame_publication=lambda: None)
    window.canvas_controller.image_source = SimpleNamespace(frame_ref="screen@v2:7", width=1000, height=800)
    agent = _Agent(window)
    clock = SimpleNamespace(now=50.)
    monkeypatch.setattr("screen_selector.selector.ui.canvas.companion.monotonic", lambda: clock.now)
    owner = CanvasCompanion(window, agent_view=agent, agent=agent)
    owner.button.setChecked(True)
    QApplication.processEvents()
    owner._follow()
    owner.actor.timer.stop()
    ref = TimelinePlacement("timeline", 1, "clip", 3, SourceFrameRef("screen", "v2", 7))
    window.canvas_controller.image_source.context = SimpleNamespace(
        metadata={"capture_timeline_placement": ref.to_dict()})
    region = AgentRegion("a", "Button", "rect", ((111., 100.), (130., 118.)))
    place = AgentPlace(agent_key="agent", phase="proposed", kind="canvas.create_regions", target=ref,
                       source_size=(1000, 800), regions=(region,))
    yield owner, agent, view, place, clock
    owner.cleanup()


def test_hovering_above_the_frame_then_flying_to_the_applied_detail_and_back(stage):
    owner, agent, view, place, clock = stage
    actor, camera, flight = owner.actor, owner.camera, owner.flight
    initial = view.scale_factor
    assert not visible_canvas(actor, view).contains(actor.robot.pos())
    agent.publish(place)
    assert camera.moving and not owner._away
    _finish(camera._animation)
    owner._follow()
    assert view.scale_factor > initial
    actor.advance_frame(.23)
    assert actor.agent_effects.frame.proposed and actor.agent_effects.frame.board is None
    assert not visible_canvas(actor, view).contains(actor.robot.pos())
    agent.publish(replace(place, phase="applied"))
    _finish(camera._animation)
    owner._follow()
    assert owner._away and flight.moving
    _finish(flight)
    owner._follow()
    clock.now += .5
    owner._follow()
    actor.advance_frame(.3)
    target = work_area(actor, view, source_area(place))
    assert visible_canvas(actor, view).contains(actor.robot.pos())
    assert not target.adjusted(-40, -40, 40, 40).contains(actor.robot.pos())
    frame = actor.agent_effects.frame
    assert frame and not frame.proposed and frame.kind == "laser" and frame.board is None
    assert (frame.target.center() - target.center()).manhattanLength() < .1
    assert actor.mode == "point" and actor.point_target() == actor.agent_effects.aim
    clock.now += 4
    owner._follow()
    assert camera.moving and flight.moving
    _finish(camera._animation)
    _finish(flight)
    owner._follow()
    assert not owner._away and (actor.robot.pos() - owner._home()).manhattanLength() < 1
    assert view.scale_factor == pytest.approx(initial, abs=.05)
    assert actor.agent_effects.frame is None
    agent.anchors_changed.emit()
    assert not camera.moving and not flight.moving


def test_the_sign_tells_the_state_and_only_an_absent_agent_sleeps(stage):
    owner, agent, view, place, clock = stage
    actor, perch = owner.actor, owner.perch
    center = owner._home()

    def after(seconds):
        for _ in range(4):
            clock.now += seconds / 4
            owner._follow()
            if owner.flight.moving:
                _finish(owner.flight)
        actor.advance_frame(.3)
        return perch.sign

    after(13)
    assert owner._home() != center and perch.sign == ""  # a free agent: the figure steps aside
    agent.sign, agent.words = "works", "Claude Code\nчитает кадр"
    owner._follow()
    assert perch.sign == ""  # two steps on frames would make it flicker
    assert after(3) == "works" and perch.toolTip() == agent.words
    assert (actor.robot.pos() - center).manhattanLength() < 1  # the place beside it is for the sign
    for _ in range(12):
        after(16)
        assert actor.expression.frame.eye_open > .5  # it used to fall asleep after 45 seconds
    agent.publish(place)
    owner._follow()
    clock.now += 2.1
    owner._follow()
    assert owner._active and perch.sign == ""  # the work itself is on the screen
    agent.sign = "asks"
    owner._follow()
    assert perch.sign == "asks" and perch.sign_at(perch.rect().center() + QPoint(20, 0))
    assert not perch.sign_at(perch.rect().center())
    owner.listening(True)
    assert perch.sign == "listens"
    owner.listening(False)
    assert perch.sign == "asks"
    agent.sign = "away"
    agent.publish(None)
    after(2)
    assert actor.expression.frame.eye_open < .5 and actor.robot.opacity() < .6
    assert not perch.sign_at(perch.rect().center() + QPoint(20, 0))
    agent.sign = ""
    after(2)
    assert actor.expression.frame.eye_open > .5 and actor.robot.opacity() == 1.


def test_new_source_and_manual_view_change_cannot_replay_an_old_step(stage):
    owner, agent, view, place, clock = stage
    agent.publish(replace(place, phase="applied"))
    owner.camera._animation.setCurrentTime(400)
    view.set_scale_factor(1.5)
    assert not owner.camera.moving
    clock.now += 9
    owner._follow()
    assert not owner._away and view.scale_factor == 1.5
    owner.window.canvas_controller.image_source.frame_ref = "screen@v3:7"
    agent.publish(replace(place, phase="applied", operation_id="another"))
    owner.actor.advance_frame(.3)
    assert not owner._away and not owner.camera.moving
    assert owner.actor.agent_effects.frame.board is not None
    assert view.scale_factor == 1.5
    owner.window.canvas_controller.image_source.frame_ref = "screen@v2:7"
    owner.window.canvas_map_layer.covers_image = True
    agent.publish(replace(place, phase="applied", operation_id="behind-map"))
    assert not owner._away and not owner.camera.moving
    assert view.scale_factor == 1.5


def test_reading_shines_from_the_header_and_an_edit_includes_the_old_contour(stage):
    owner, agent, view, place, clock = stage
    agent.publish(replace(place, kind="capture.read_frame", phase="done", regions=()))
    owner.actor.advance_frame(.3)
    frame = owner.actor.agent_effects.frame
    assert frame.kind == "scan" and frame.board is None
    assert visible_canvas(owner.actor, view).contains(frame.target)
    assert not owner._away and not owner.camera.moving
    original = AgentRegion("a", "Button", "polygon", ((76.5, 96.), (90., 130.), (83., 89.)))
    assert source_area(replace(place, before_regions=(original,))) == QRectF(QPointF(76.5, 89), QPointF(130, 130))


def test_show_the_latest_step_only_after_capture_has_published_the_frame(stage):
    owner, agent, view, place, _ = stage
    bridge = owner.window.capture_bridge
    initial = view.scale_factor
    bridge.pending_frame_publication = lambda: 0
    agent.publish(place)
    agent.publish(replace(place, phase="applied"))
    assert not owner._active and not owner.camera.moving
    assert owner.actor.agent_effects.identity is None and view.scale_factor == initial
    bridge.pending_frame_publication = lambda: None
    owner._follow()
    assert owner.camera.moving and owner._editing


def test_repeated_edits_keep_the_same_flight_and_a_new_minimap_moves_the_landing(stage):
    owner, agent, view, place, _ = stage
    applied = replace(place, phase="applied")
    agent.publish(applied)
    _finish(owner.camera._animation)
    owner._follow()
    flight = owner.flight
    assert flight.moving
    flight.setCurrentTime(flight.duration() // 3)
    at, landing = flight.currentTime(), flight.target
    agent.publish(replace(applied, operation_id="same-area"))
    assert flight.moving and flight.currentTime() == at and flight.target == landing
    control = QWidget(owner.pane)
    owner.window.canvas_map_layer.minimap = control
    control.resize(72, 72)
    control.move(owner.actor.viewport().mapTo(owner.pane, landing.toPoint()) - control.rect().center())
    control.show()
    owner._follow()
    assert flight.moving and flight.target != landing
    alternate = flight.target
    control.hide()
    owner._follow()
    assert flight.target == alternate
    _finish(flight)
    owner._follow()
    assert owner._active and not flight.moving


def test_a_short_click_interrupts_a_flight_even_when_the_camera_did_not_zoom(stage, qtbot):
    owner, agent, view, place, _ = stage
    wide = replace(place.regions[0], points=((260., 225.), (740., 575.)))
    agent.publish(replace(place, phase="applied", regions=(wide,)))
    assert owner._active and owner.flight.moving and not owner.camera.moving
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.rect().center())
    assert not owner._active and not owner.flight.moving
    owner._follow()
    assert owner.actor.agent_effects.identity is None
    assert not owner.camera.moving


def test_disabling_actions_does_not_move_the_view_or_replay_the_last_step(stage):
    owner, agent, view, place, clock = stage
    original = owner.preferences
    # The scene initially fits before the header is shown. Compare against
    # the user's Fit command with the same amount of space as the return.
    owner.window.view_transform.fit_to_viewport()
    scale, home = view.scale_factor, owner.actor.robot.pos()
    owner.set_preferences(replace(original, camera=False, travel=False, idle=False, gestures=False,
                                  spotlight=False, laser=False))
    for step in (replace(place, phase="applied"),
                 AgentPlace(agent_key=place.agent_key, kind="capture.read_frame", target=place.target, phase="done")):
        agent.publish(step)
        clock.now += .5
        owner._follow()
        assert owner._active
        owner.actor.advance_frame(.16)
        assert not owner.camera.moving and not owner.flight.moving
        assert not owner.actor.agent_effects.frame and owner.actor.mode == "idle"
        clock.now += 16.
        owner._follow()
        assert view.scale_factor == scale and owner.actor.robot.pos() == home
    owner.set_preferences(original)
    assert not owner.actor.agent_effects.frame and not owner.camera.moving and not owner.flight.moving
    agent.publish(replace(place, phase="applied", operation_id="new"))
    assert owner.camera.moving
    _finish(owner.camera._animation)
    owner._follow()
    assert owner.flight.moving and view.scale_factor > scale
    owner.set_preferences(replace(original, camera=False, travel=False))
    assert owner.camera.moving and not owner._editing
    _finish(owner.camera._animation)
    _finish(owner.flight)
    owner._follow()
    assert view.scale_factor == scale


def test_idle_period_starts_when_motion_is_enabled_and_stops_when_disabled(stage):
    owner, _, _, _, clock = stage
    owner.set_preferences(replace(owner.preferences, idle=False))
    clock.now += 60.
    owner.set_preferences(replace(owner.preferences, idle=True))
    assert not owner.flight.moving
    clock.now += 13.
    owner._follow()
    assert owner.flight.moving
    owner.flight.setCurrentTime(400)
    position = owner.actor.robot.pos()
    owner.set_preferences(replace(owner.preferences, idle=False))
    assert not owner.flight.moving and owner.actor.robot.pos() == position


def test_another_clip_of_the_same_image_stays_on_the_preview_board(stage):
    owner, agent, view, place, _ = stage
    other = replace(place.target, clip_id="second-clip")
    owner.window.canvas_controller.image_source.context.metadata["capture_timeline_placement"] = other.to_dict()
    scale = view.scale_factor
    agent.publish(replace(place, phase="applied"))
    owner.actor.advance_frame(.2)
    assert not owner.camera.moving and not owner._away and view.scale_factor == scale
    assert owner.actor.agent_effects.frame.board is not None


def test_an_offered_border_stands_on_its_own_frame_until_the_decision(stage, monkeypatch):
    from screen_selector.selector.ui.canvas import agent_proposals

    owner, _agent, view, place, _ = stage
    shown, window, agent = [], QObject(), _Agent()
    source = SimpleNamespace(**vars(owner.window.canvas_controller.image_source))
    window.canvas_controller = SimpleNamespace(
        view=view, image_source=source, source_image_changed=SimpleNamespace(connect=lambda _slot: None))
    monkeypatch.setattr(agent_proposals, "install_proposal", lambda _view: None)
    monkeypatch.setattr(agent_proposals, "show_proposal", lambda _view, before, after: shown.append((before, after)))
    offers = agent_proposals.AgentProposals(window, agent)
    agent.publish(place)
    agent.publish(place)
    (before, (outline,)), = shown
    assert not before and {(111., 100.), (130., 118.)} <= set(outline)
    source.frame_ref = "screen@v2:8"
    offers.refresh()
    assert shown[-1] == ((), ())  # another frame is on Canvas
    source.frame_ref = "screen@v2:7"
    offers.refresh()
    agent.publish(replace(place, phase="applied"))
    assert len(shown) == 4 and shown[-1] == ((), ())
