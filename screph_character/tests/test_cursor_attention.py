"""Authored deterministic lookahead and continuous head motion."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget

from application_test_lab.demo_gestures import click_widget, key_stroke
from application_test_lab.guided_tour.overlay import TourCursor
from screph_character.demos.showcase_director import CharacterDirector
from screph_character.incidental_attention import IncidentalAttention
from ui_common.demo_timing import DemoTiming


def test_every_semantic_action_is_selected_including_rapid_and_brief_clicks():
    policy = IncidentalAttention()
    for index in range(1000):
        kind = ("click", "drag", "key", "modifier", "scroll")[index % 5]
        assert policy.offer(kind, index, now=index*.01, duration=.02)
        assert policy.active.identity == index
    assert all(policy.counts[kind] == dict(offered=200, selected=200) for kind in policy.ACTIONS)
    assert len(policy.records) == len(policy._decisions) == 128


def test_forecast_refinement_counts_once_and_transit_cannot_steal_attention():
    policy = IncidentalAttention()
    assert policy.offer("drag", "gesture", now=0., duration=3., lead=1.)
    assert not policy.offer("move", "noise", now=.1, duration=.3)
    assert policy.offer("drag", "gesture", now=1., duration=2., lead=0.)
    assert policy.counts["drag"] == dict(offered=1, selected=1)
    assert policy.active.began == 0.
    assert policy.active.lead_until == 1.
    assert policy.advance(4.) is None


def test_transit_is_ignored_and_short_semantic_actions_still_turn_the_head():
    policy = IncidentalAttention()
    assert not policy.offer("move", "too-fast", now=0., duration=.05)
    assert policy.offer("click", "short", now=1., duration=.02)
    short = policy.active.head_weight
    assert policy.offer("click", "long", now=3., duration=2.)
    assert short < policy.active.head_weight


@pytest.fixture
def scene(qtbot):
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    target = QPushButton("Authored target", host)
    target.setGeometry(760, 75, 140, 42)
    host.show()
    qtbot.waitExposed(host)
    now = [0.]
    clock = SimpleNamespace(elapsed=lambda: now[0])
    cursor = TourCursor(host, active_clock=clock)
    execution = SimpleNamespace(host=host, cursor=cursor, clock=clock,
                                scenario_id="cursor-attention", parameters={})
    director = CharacterDirector(execution, capture_phases=False)
    assert director.set_host(host)

    def advance(seconds, dt=.02):
        remaining = seconds
        while remaining > 1e-9:
            step = min(dt, remaining)
            now[0] += step
            cursor._refresh()
            director.advance()
            remaining -= step

    advance(1.4)
    director.actor.place(QPointF(330, 480))
    advance(.05)
    yield SimpleNamespace(host=host, target=target, cursor=cursor, director=director,
                          actor=director.actor, now=now, advance=advance)
    director.close()
    cursor.stop()
    cursor.deleteLater()


def test_click_looks_ahead_before_press_and_adds_no_input_wait(scene, tmp_path):
    s = scene
    timing = DemoTiming()
    clicked = []
    s.target.clicked.connect(lambda: clicked.append(True))
    def move(widget):
        travel = s.cursor.point(lambda: widget, 1100, reduced_motion=False, adaptive=False)
        yield travel/1000
        s.cursor.finish_point()
    presenter = SimpleNamespace(host=s.host, cursor=s.cursor, timing=timing,
                                _settle=lambda seconds: seconds)
    flow = click_widget(presenter, s.target, move=move)
    travel = next(flow)
    assert travel == 1.1
    assert s.cursor.action_forecast["kind"] == "click"
    assert s.cursor.action_forecast["lead_s"] == pytest.approx(travel+timing.before_click)
    assert s.actor.gaze_target.identity == s.director.cursor_attention.policy.active.identity
    s.advance(.3)
    assert not s.target.isDown() and not clicked
    assert s.actor.robot.look.x() > 0 and s.actor.robot.head_yaw > 0
    assert s.actor.robot.look.y() < 0 and s.actor.robot.head_pitch < 0
    assert s.actor.mode == "idle" and s.actor.point_target is None
    s.host.grab().save(str(tmp_path / "before-click.png"))
    s.advance(travel-.3)
    holds = []
    for seconds in flow:
        holds.append(seconds)
        s.advance(seconds)
    assert holds == [timing.before_click, timing.click_hold, timing.feedback]
    assert clicked == [True]
    assert s.director.cursor_attention.policy.counts["click"] == dict(offered=1, selected=1)


class PathPoint:
    def __init__(self, host, x, y):
        self.host, self.point = host, QPoint(round(x), round(y))

    def isVisible(self):
        return self.host.isVisible()

    def rect(self):
        return QRect(-3, -3, 7, 7)

    def mapTo(self, parent, point):
        return self.host.mapTo(parent, self.point+point)


def test_drag_forecast_is_refined_once_and_tracks_without_restarting_head_lead(scene):
    s = scene
    with s.cursor.intent("drag", lead_seconds=.3, action_seconds=2.):
        s.cursor.point(lambda: s.target, 800, reduced_motion=False, adaptive=False)
    s.advance(1.1)
    identity = s.director.cursor_attention.policy.active.identity
    s.cursor.trace(lambda fraction: PathPoint(s.host, 180+600*fraction, 180), 2000)
    assert s.cursor.action_forecast["lead_s"] == 0.
    previous_age = s.actor.attention.age
    previous_yaw = s.actor.robot.head_yaw
    s.advance(.02)
    assert abs(s.actor.robot.head_yaw-previous_yaw) < .05
    s.advance(.4)
    assert s.actor.attention.age > previous_age
    assert s.director.cursor_attention.policy.active.identity == identity
    expected = s.actor.mapToScene(s.actor.viewport().mapFromGlobal(
        s.cursor.mapToGlobal(s.cursor.position.toPoint())))
    assert s.actor._gaze_snapshot.point == expected
    assert s.director.cursor_attention.policy.counts["drag"] == dict(offered=1, selected=1)


def test_new_frame_can_attract_gaze_but_live_tracking_does_not_reroll(scene):
    s = scene
    s.cursor.point(lambda: s.target, 1100, reduced_motion=False, adaptive=False)
    s.advance(.3)
    policy = s.director.cursor_attention.policy
    assert policy.active.kind == "highlight"  # Pure transit cannot become an action.
    assert s.actor.robot.head_yaw > 0
    count = policy.counts["highlight"]["offered"]
    for _ in range(12):
        s.target.move(s.target.x(), s.target.y()+4)
        s.cursor._refresh_highlight()
        s.advance(.02)
    assert policy.counts["highlight"]["offered"] == count
    s.advance(2.)
    other = QPushButton("New frame", s.host)
    other.setGeometry(40, 180, 130, 42)
    other.show()
    s.cursor.point(lambda: other, 1000, reduced_motion=False, adaptive=False)
    s.advance(.5)
    assert policy.counts["highlight"]["offered"] == count+1
    assert s.actor.robot.head_yaw < 0


def test_pause_freezes_gaze_and_resume_does_not_roll_the_same_script_action(scene):
    s = scene
    with s.cursor.intent("click", identity="resumable", action_seconds=1.):
        s.cursor.point(lambda: s.target, 1100, reduced_motion=False, adaptive=False)
    s.advance(.35)
    pose = (s.actor.robot.head_yaw, s.actor.robot.head_pitch, QPointF(s.actor.robot.look))
    s.cursor.pause()
    for _ in range(20):
        s.director.advance()  # The active clock has not advanced during pause.
    assert pose == (s.actor.robot.head_yaw, s.actor.robot.head_pitch, s.actor.robot.look)
    s.cursor.resume()
    with s.cursor.intent("click", identity="resumable", action_seconds=1.):
        s.cursor.point(lambda: s.target, 750, reduced_motion=False, adaptive=False)
    s.advance(.2)
    assert s.director.cursor_attention.policy.counts["click"] == dict(offered=1, selected=1)


def test_keyboard_forecast_binds_gaze_before_real_input_without_an_extra_yield(scene, monkeypatch):
    import application_test_lab.demo_gestures as gestures
    s = scene
    editor = QLineEdit(s.host)
    editor.setGeometry(740, 100, 150, 35)
    editor.show()
    observed = []
    original = gestures.QTest.keyPress

    def press(widget, key, modifiers):
        notice = s.director.cursor_attention.policy.active
        observed.append((notice.kind, s.actor.gaze_target.identity, notice.identity,
                         QPointF(s.actor.robot.look), s.actor.attention.age))
        original(widget, key, modifiers)

    monkeypatch.setattr(gestures.QTest, "keyPress", press)
    presenter = SimpleNamespace(host=s.host, cursor=s.cursor, timing=DemoTiming(),
                                _settle=lambda seconds: seconds)
    holds = list(key_stroke(presenter, editor, Qt.Key.Key_A))
    assert holds == [presenter.timing.key_hold, presenter.timing.key_feedback]
    assert editor.text() == "a"
    assert len(observed) == 1 and observed[0][0] == "key"
    assert observed[0][1] == observed[0][2]
    # Synchronous binding cannot advance a rendered pose before zero-lead input.
    assert observed[0][3] == QPointF() and observed[0][4] == 0.
    s.advance(.3)
    assert s.actor.robot.head_yaw > 0
    assert s.director.cursor_attention.policy.counts["key"] == dict(offered=1, selected=1)


def test_modifier_forecast_is_bound_before_press_and_click_remains_selected(scene, monkeypatch):
    import application_test_lab.demo_gestures as gestures
    s = scene
    observed = []
    original = gestures.QTest.mousePress

    def press(widget, button, modifiers, *, pos):
        notice = s.director.cursor_attention.policy.active
        observed.append((notice.kind, s.actor.gaze_target.identity == notice.identity))
        original(widget, button, modifiers, pos=pos)

    monkeypatch.setattr(gestures.QTest, "mousePress", press)
    presenter = SimpleNamespace(host=s.host, cursor=s.cursor, timing=DemoTiming(),
                                _settle=lambda seconds: seconds)

    def move(widget):
        travel = s.cursor.point(lambda: widget, 1100, reduced_motion=False, adaptive=False)
        yield travel/1000
        s.cursor.finish_point()

    flow = click_widget(presenter, s.target, move=move, modifiers=Qt.KeyboardModifier.ShiftModifier)
    for seconds in flow:
        s.advance(seconds)
    assert observed == [("modifier", True)]
    assert s.director.cursor_attention.policy.counts["click"] == dict(offered=1, selected=1)
    assert s.director.cursor_attention.policy.counts["modifier"] == dict(offered=1, selected=1)


def test_keyboard_container_preserves_the_existing_authored_canvas_point(scene):
    s = scene
    point = PathPoint(s.host, 180, 180)
    s.cursor.point(lambda: point, 100, reduced_motion=True, adaptive=False)
    expected = QPointF(s.cursor.frame_rect.center())
    s.cursor.plan_action("key", s.host, action_seconds=1.)
    assert s.cursor.action_forecast["target_rect"].center() == expected
    assert expected != QRectF(s.host.rect()).center()
    from screph_character.demos.cursor_attention import forecast_work_rect
    work = forecast_work_rect(s.cursor, s.cursor.action_forecast)
    assert work == s.cursor.frame_rect
    assert work.width() < s.host.width() and work.height() < s.host.height()


def test_long_action_retains_attention_for_its_entire_finite_forecast():
    policy = IncidentalAttention()
    policy.offer("drag", "long", now=0., duration=30.)
    for now in (1., 6., 12., 29.):
        policy.offer("drag", "long", now=now, duration=30.-now)
        assert policy.active.expires == pytest.approx(30.35)
        assert policy.advance(now).kind == "drag"
    assert policy.counts["drag"] == dict(offered=1, selected=1)
    assert policy.advance(30.36) is None


def test_highlights_still_have_a_bounded_lifetime():
    policy = IncidentalAttention()
    policy.offer("highlight", "outline", now=0., duration=30.)
    for now in (1., 2., 5.):
        policy.offer("highlight", "outline", now=now, duration=30.)
        assert policy.active.expires == policy.MAX_HIGHLIGHT_HOLD
    assert policy.advance(policy.MAX_HIGHLIGHT_HOLD) is None


def test_keyboard_target_deletion_releases_its_resolved_point(scene):
    from shiboken6 import delete
    s = scene
    editor = QLineEdit(s.host)
    editor.setGeometry(740, 100, 150, 35)
    editor.show()
    s.cursor.plan_action("key", editor, action_seconds=2.)
    s.advance(.3)
    assert s.actor._gaze_snapshot.available
    delete(editor)
    s.advance(.02)
    assert not s.actor._gaze_snapshot.available


def test_modifier_edge_point_is_a_valid_semantic_forecast(scene):
    s = scene
    s.cursor.plan_action("modifier", s.target, position=QPoint(0, 0), action_seconds=1.)
    actual = s.director.cursor_attention._scene_point()
    expected = s.actor.mapToScene(s.actor.viewport().mapFromGlobal(s.target.mapToGlobal(QPoint())))
    assert actual == expected


def test_saved_replay_pause_defers_forecast_gaze_assignment(scene):
    s = scene
    s.director.execution.demo_editor = SimpleNamespace(replay_paused=True)
    s.cursor.plan_action("key", s.target, action_seconds=2.)
    assert s.actor.gaze_target is None
    s.director.execution.demo_editor.replay_paused = False
    s.advance(.02)
    assert s.actor.gaze_target.identity == s.director.cursor_attention.policy.active.identity


def test_keyboard_pointer_travel_refines_one_forecast_and_turns_before_input(scene):
    s = scene
    editor = QLineEdit(s.host)
    editor.setGeometry(740, 100, 150, 35)
    editor.show()
    presenter = SimpleNamespace(host=s.host, cursor=s.cursor, timing=DemoTiming(),
                                _settle=lambda seconds: seconds)

    def move(widget):
        yield s.cursor.point(lambda: widget, 1100, reduced_motion=False, adaptive=False)/1000
        s.cursor.finish_point()

    flow = key_stroke(presenter, editor, Qt.Key.Key_A, move=move)
    travel = next(flow)
    identity = s.actor.gaze_target.identity
    s.advance(.3)
    assert editor.text() == "" and s.actor.robot.head_yaw > 0
    s.advance(travel-.3)
    assert list(flow) == [presenter.timing.key_hold, presenter.timing.key_feedback]
    assert editor.text() == "a" and s.actor.gaze_target.identity == identity
    assert s.director.cursor_attention.policy.counts["key"] == dict(offered=1, selected=1)


def test_explicit_pointing_keeps_priority_and_close_releases_cursor_binding(scene):
    s = scene
    with s.cursor.intent("click", action_seconds=1.):
        s.cursor.point(lambda: s.target, 1100, reduced_motion=False, adaptive=False)
    s.advance(.3)
    point = s.actor.robot.mapToScene(QPointF(-95, -40))
    s.actor.point_at(lambda: point)
    s.advance(.6)
    assert s.actor.robot.look.x() < 0
    assert s.actor.robot.hands["l"] == "point"
    s.director.close()
    assert s.actor.gaze_target is None
    assert s.director.cursor_attention.cursor is None
    s.cursor.point(lambda: s.target, 1000, reduced_motion=False)
    assert s.actor.gaze_target is None


def test_releasing_attention_returns_head_and_pupils_continuously(scene):
    s = scene
    with s.cursor.intent("click", action_seconds=1.):
        s.cursor.point(lambda: s.target, 1000, reduced_motion=False, adaptive=False)
    s.advance(.5)
    before = (s.actor.robot.head_yaw, s.actor.robot.head_pitch)
    s.cursor.stop()
    s.advance(.01)
    assert abs(s.actor.robot.head_yaw-before[0]) < .04
    assert abs(s.actor.robot.head_pitch-before[1]) < .3
    s.advance(1.5)
    assert abs(s.actor.robot.head_yaw) < .001
    assert abs(s.actor.robot.head_pitch) < .001
    assert s.actor.robot.look.manhattanLength() < .001


def test_owned_popup_keeps_gaze_from_main_window_and_releases_on_return(scene, qtbot):
    s = scene
    popup = QWidget(s.host, Qt.WindowType.Tool)
    qtbot.addWidget(popup)
    popup.resize(180, 100)
    popup.move(s.host.mapToGlobal(QPoint(680, 120)))
    choice = QPushButton("Authored choice", popup)
    choice.setGeometry(10, 20, 140, 40)
    popup.show()
    qtbot.waitExposed(popup)
    s.cursor.set_host(popup)
    with s.cursor.intent("click", action_seconds=1.):
        s.cursor.point(lambda: choice, 1000, reduced_motion=False, adaptive=False)
    s.advance(.3)
    assert s.actor._gaze_snapshot.available
    assert s.actor.robot.head_yaw > 0
    assert s.director.host is s.host
    s.cursor.set_host(s.host)
    s.advance(.1)
    assert s.actor.gaze_target is None
    popup.close()


@pytest.mark.parametrize("yaw,pitch", [(-.38, -22.), (-.38, 22.), (.38, -22.), (.38, 22.)])
def test_head_nod_and_turn_stay_inside_existing_paint_bounds(qapp, yaw, pitch):
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    robot.head_yaw, robot.head_pitch, robot.face_tilt = yaw, pitch, 3.
    image = QImage(500, 500, QImage.Format.Format_RGBA8888)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(250, 250)
    robot.paint(painter, None)
    painter.end()
    pixels = [index for index, alpha in enumerate(bytes(image.constBits())[3::4]) if alpha]
    xs, ys = [i % 500 for i in pixels], [i // 500 for i in pixels]
    painted = QRectF(min(xs)-250, min(ys)-250,
                     max(xs)-min(xs)+1, max(ys)-min(ys)+1)
    assert robot.boundingRect().contains(painted)
