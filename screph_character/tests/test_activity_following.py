"""Real Qt work regions and platform moves driven by a frozen active clock."""
import pytest

from PySide6.QtCore import QPointF
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from screph_character.activity_following import ActivityFollower
from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import Point, Rect, body_rect


class ActiveClock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now


@pytest.fixture
def work_surface(qtbot):
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    platform = QPushButton("Nearby platform", host)
    platform.setGeometry(600, 440, 300, 40)
    target = QLabel("Current work", host)
    target.setGeometry(650, 500, 200, 40)
    far = QLabel("Other work", host)
    far.setGeometry(80, 100, 180, 40)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(100, 520 - actor.FOOT_Y * actor.character_scale))
    actor.advance_frame(.05)
    clock = ActiveClock()
    follower = ActivityFollower(lambda: actor, clock)
    yield actor, follower, clock, target, far, platform
    follower.reset()
    actor.stop()


def earn_move(follower, clock, target):
    follower.begin(target, kind="point")
    clock.now = 3.1
    follower.advance()


def test_sustained_work_moves_once_to_an_actual_nearby_platform(work_surface):
    actor, follower, clock, target, _, platform = work_surface
    original = actor.motion.position
    follower.begin(target, kind="point")
    for now in (1., 2., 3.):
        clock.now = now
        follower.advance()
        assert actor.motion.position == original
        assert not actor.relocation.active
        assert not follower.records
    clock.now = 3.1
    follower.advance()
    assert actor.relocation.active
    assert actor.relocation.owner is follower
    assert len(follower.records) == 1
    assert follower.records[0]["active_seconds"] > 3
    assert follower.records[0]["planning_ms"] >= 0
    assert follower.diagnostics["last_status"] == "accepted"
    assert follower.diagnostics["attempts"] == 1
    assert follower.records[0]["surface"] is not None
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = 3.1+duration+.05
    follower.advance()
    actor.advance_frame(.05)
    assert actor.support.landing.widget is platform
    assert actor.motion.position.y == pytest.approx(platform.y())
    assert actor.support.frame.phase == "standing"
    assert actor.robot.thrust == 0
    rectangle = target.geometry()
    protected = Rect(rectangle.x(), rectangle.y(),
                     rectangle.x() + rectangle.width(), rectangle.y() + rectangle.height()).expanded(8)
    assert not body_rect(actor.motion.position, actor.body).intersects(protected)
    clock.now = 20.
    follower.advance()
    assert len(follower.records) == 1
    assert not actor.relocation.active


def test_far_two_second_work_jumps_never_earn_a_move(work_surface):
    actor, follower, clock, target, far, _ = work_surface
    initial = actor.motion.position
    for index, widget in enumerate((target, far, target, far)):
        token = follower.begin(widget, kind="point")
        clock.now = (index + 1) * 2.
        follower.advance()
        assert not actor.relocation.active
        follower.end(token)
    assert not follower.records
    assert actor.motion.position == initial


def test_idle_time_and_frozen_pause_do_not_count_as_work(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    initial = actor.motion.position
    clock.now = 100.
    follower.advance()
    assert not follower.records
    follower.begin(target, kind="point")
    clock.now = 102.
    follower.advance()
    for _ in range(10):
        follower.advance(enabled=False)
    follower.advance()  # The active clock remained frozen during pause.
    assert not follower.records
    assert actor.motion.position == initial
    clock.now = 103.01
    follower.advance()
    assert actor.relocation.active


def test_new_explicit_move_owns_actor_after_a_pending_auto_move(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    earn_move(follower, clock, target)
    assert actor.relocation.owner is follower
    destination = Point(450, 550)
    assert actor.relocate_to(QPointF(destination.x,
        destination.y - actor.FOOT_Y * actor.character_scale), seconds=.4, style="teleport")
    follower.advance()
    assert follower._pending is None
    assert actor.relocation.owner is not follower
    actor.advance_frame(.45)
    clock.now += .45
    follower.advance()
    actor.advance_frame(.05)
    assert actor.motion.position == destination
    assert actor.support.landing is None


def test_reset_cancels_only_the_followers_pending_move(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    earn_move(follower, clock, target)
    assert actor.relocation.active
    follower.reset()
    assert not actor.relocation.active
    assert follower._pending is None
    assert follower.policy.active_count == 0
    assert not follower._scopes


def test_moving_active_content_into_pending_destination_cancels_auto_move(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    earn_move(follower, clock, target)
    goal = actor.relocation.goal
    target.setGeometry(round(goal.x) - 80, round(goal.y) - 50, 160, 35)
    assert actor.world.snapshot().obstacles  # The platform remains a valid solid.
    follower.advance()
    assert not actor.relocation.active
    assert follower._pending is None


def test_target_changes_inside_attended_quarter_do_not_reposition(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    earn_move(follower, clock, target)
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = 3.1+duration+.05
    follower.advance()
    initial = actor.motion.position
    settled_at = clock.now
    for offset, x, y in ((1., 850, 620), (5., 520, 550), (15., 700, 600)):
        target.setGeometry(x, y, 100, 30)
        clock.now = settled_at+offset
        follower.advance()
        assert not actor.relocation.active
        assert actor.motion.position == initial
    assert len(follower.records) == 1


def test_scene_scope_clear_preserves_attention_position_and_cooldown(work_surface):
    actor, follower, clock, target, _, platform = work_surface
    earn_move(follower, clock, target)
    actor.advance_frame(.55)
    clock.now = 3.65
    follower.advance()
    initial = actor.motion.position
    follower.clear_scopes()
    assert follower.policy.attention_quadrant == (1, 1)
    assert follower.policy.active_count == 0
    assert actor.motion.position == initial
    follower.begin(target)
    clock.now = 7.
    follower.advance()
    assert len(follower.records) == 1
    assert actor.motion.position == initial
    follower.clear_scopes()
    target.setGeometry(650, 100, 200, 40)
    platform.setGeometry(600, 220, 300, 40)
    follower.begin(target)
    clock.now = 10.
    follower.advance()
    assert len(follower.records) == 1  # Exactly three seconds does not qualify.
    clock.now = 10.1
    follower.advance()
    assert len(follower.records) == 2
    assert follower.records[-1]["quadrant"] == [1, 0]


def test_followed_platform_moves_without_a_second_quarter_relocation(work_surface):
    actor, follower, clock, target, _, platform = work_surface
    earn_move(follower, clock, target)
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = 3.1+duration+.05
    follower.advance()
    platform.move(platform.x(), platform.y() - 12)
    actor.advance_frame(.05)
    clock.now += .05
    follower.advance()
    assert actor.support.landing.widget is platform
    assert actor.motion.position.y == pytest.approx(platform.y())
    assert len(follower.records) == 1
    assert not actor.relocation.active


def test_quarter_destination_hovers_when_only_remote_support_exists(work_surface):
    actor, follower, clock, target, _, platform = work_surface
    platform.move(80, 250)
    earn_move(follower, clock, target)
    assert actor.relocation.active
    assert follower.records[-1]["surface"] is None
    goal = actor.relocation.goal
    assert follower.policy.quadrant_region((1, 1)).contains(goal)
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = 3.1+duration+.05
    follower.advance()
    actor.advance_frame(.05)
    assert actor.support.landing is None
    assert actor.support.frame.phase == "hover"
    assert actor.robot.thrust > 0


def test_cancelled_auto_move_retries_sustained_work_after_cooldown(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    initial = actor.motion.position
    earn_move(follower, clock, target)
    actor.relocation.cancel()
    clock.now = 3.2
    follower.advance()
    clock.now = 6.5
    follower.advance()
    assert len(follower.records) == 1
    assert actor.motion.position == initial
    clock.now = 9.2
    follower.advance()
    assert actor.relocation.active
    assert len(follower.records) == 2


def test_rejected_move_retries_one_local_destination_after_interval(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    attempts = []

    def move(anchor, *, seconds):
        attempts.append(QPointF(anchor))
        if len(attempts) == 1:
            return False
        return actor.relocate_to(anchor, seconds=seconds)

    follower._move = move
    earn_move(follower, clock, target)
    assert len(attempts) == 1
    assert not actor.relocation.active
    clock.now = 4.2
    follower.advance()
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert follower.records[-1]["attempts"] == 1
    assert follower.records[-1]["surface"] is not None
    assert actor.relocation.accepted_auto_moves == 1


def test_unrepresentable_view_bounds_suspend_activity_without_invalid_geometry(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    actor.setTransform(QTransform().scale(0, 0))
    follower.begin(target)
    clock.now = 10.
    follower.advance()
    assert follower.policy.active_count == 0
    assert not follower.records
    actor.setTransform(QTransform())
    follower.advance()
    assert follower.policy.active_count == 1
    clock.now = 13.1
    follower.advance()
    assert len(follower.records) == 1


def test_rejected_moves_are_throttled_without_global_scans_or_route_cache(work_surface, monkeypatch):
    actor, follower, clock, target, _, platform = work_surface
    attempts = []
    follower._move = lambda anchor, *, seconds: attempts.append(QPointF(anchor)) or False

    def unexpected_scan(*args, **kwargs):
        pytest.fail("Activity following must only query the local neighbourhood")

    monkeypatch.setattr(actor.world, "snapshot", unexpected_scan)
    monkeypatch.setattr(actor.world.root, "findChildren", unexpected_scan)
    earn_move(follower, clock, target)
    assert len(attempts) == 1
    for frame in range(1, 20):
        clock.now = 3.1 + frame / 30
        actor.world.dirty = True
        actor.world.revision += 1  # Cursor invalidation is not changed obstacle geometry.
        follower.advance()
    assert len(attempts) == 1
    for now in (4.2, 5.3, 6.4, 7.5):
        before = len(attempts)
        clock.now = now
        follower.advance()
        assert len(attempts) - before == 1
    exhausted = len(attempts)
    assert exhausted == 5
    for now in (10., 20., 50.):
        clock.now = now
        actor.world.dirty = True
        actor.world.revision += 1
        follower.advance()
        assert len(attempts) == exhausted + (10., 20., 50.).index(now) + 1
    assert follower.diagnostics["attempts"] == len(attempts)
    assert follower.diagnostics["last_status"] == "rejected"
    assert follower.diagnostics["last_batch_attempts"] == 1
    assert follower.diagnostics["max_planning_ms"] >= follower.diagnostics["last_planning_ms"]
    before = len(attempts)
    for frame in range(1, 30):
        clock.now = 50. + frame / 30
        actor.world.dirty = True
        actor.world.revision += 1
        follower.advance()
    assert len(attempts) == before
    clock.now = 51.01
    follower.advance()
    assert len(attempts) == before + 1
    follower.clear_scopes()
    follower.begin(target)
    clock.now = 55.1
    follower.advance()
    assert len(attempts) == before + 2
    platform.move(platform.x() + 10, platform.y())
    clock.now = 56.2
    follower.advance()
    assert len(attempts) == before + 3
    assert not follower.records


def test_rejected_move_is_not_retried_during_intervening_animation_frames(work_surface):
    actor, follower, clock, target, _, _ = work_surface
    attempts = []

    def move(anchor, *, seconds):
        attempts.append(QPointF(anchor))
        return len(attempts) > 1 and actor.relocate_to(anchor, seconds=seconds)

    follower._move = move
    earn_move(follower, clock, target)
    assert len(attempts) == 1
    assert not actor.relocation.active
    for frame in range(1, 20):
        clock.now = 3.1 + frame / 30
        follower.advance()
    assert len(attempts) == 1
    clock.now = 4.2
    follower.advance()
    assert len(attempts) == 2
    assert actor.relocation.active
    assert follower.records[-1]["attempts"] == 1
    assert follower.diagnostics["batches"] == 2
    assert follower.diagnostics["attempts"] == 2
    assert actor.relocation.accepted_auto_moves == 1


def strict_follower(actor, clock):
    return ActivityFollower(lambda: actor, clock, proximity_fraction=.2)


def test_cursor_clearance_increases_twenty_percent_without_relaxing_axis_range(work_surface):
    from screph_character.proximity import choose_proximity_pose
    from screph_character.work_area_geometry import WORK_AREA_CLEARANCE
    actor, _, _, _, _, _ = work_surface
    target = Rect(480, 300, 482, 302)
    # Keep real platforms outside the permitted range so this exercises the
    # nearest safe hover pose, where the minimum clearance is observable.
    near = Rect(281, 271, 681, 331)
    _, feet, within_range = choose_proximity_pose(actor, target, near)
    assert WORK_AREA_CLEARANCE == pytest.approx(8*1.2)
    assert within_range
    from screph_character.work_area_geometry import visible_envelope
    body = visible_envelope(actor, feet)
    clearance = max(target.left-body.right, body.left-target.right,
                    target.top-body.bottom, body.top-target.bottom, 0.)
    assert clearance == pytest.approx(WORK_AREA_CLEARANCE)
    assert abs(feet.x-481) <= 1000*.2
    assert abs(feet.y-actor.body.height/2-301) <= 700*.2


def test_semantic_action_moves_immediately_within_twenty_percent_per_axis(work_surface):
    actor, _, clock, target, _, _ = work_surface
    follower = strict_follower(actor, clock)
    follower.begin(target, kind="click")
    follower.advance()
    assert actor.relocation.active
    goal = actor.relocation.goal
    target_center = target.geometry().center()
    bounds = follower.policy.bounds
    assert abs(goal.x-target_center.x()) <= bounds.width*.2
    assert abs(goal.y-actor.body.height/2-target_center.y()) <= bounds.height*.2
    assert follower.records[-1]["within_range"]
    assert follower.records[-1]["active_seconds"] == 0
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = duration+.05
    follower.advance()
    actual = follower.records[-1]["actual_proximity"]
    assert actual["within_range"]
    assert actual["body_center"] == pytest.approx([actor.motion.position.x,
                                                   actor.motion.position.y-actor.body.height/2], abs=.001)
    assert all(offset <= limit for offset, limit in zip(actual["offsets"], actual["limits"]))
    follower.reset()


def test_nearby_semantic_action_and_raw_transit_samples_do_not_relocate(work_surface):
    actor, _, clock, target, _, _ = work_surface
    follower = strict_follower(actor, clock)
    actor.place(QPointF(750, 440-actor.FOOT_Y*actor.character_scale))
    follower.begin(target, kind="key")
    follower.advance()
    assert not actor.relocation.active
    assert len(follower.records) == 1 and follower.records[-1]["status"] == "already_near"
    follower.clear_scopes()
    for index in range(100):
        clock.now += .02
        assert not follower.policy.update("transit", Rect(index, index, index+1, index+1), clock.now)
        follower.advance()
    assert not actor.relocation.active and len(follower.records) == 1
    follower.reset()


def test_strict_following_keeps_manual_pose_and_external_presentation_ownership(work_surface):
    actor, _, clock, target, _, _ = work_surface
    follower = strict_follower(actor, clock)
    follower.begin(target, kind="click")
    actor.editor_drag.position_owned = True
    follower.advance()
    assert not actor.relocation.active
    actor.editor_drag.position_owned = False
    follower.advance()
    assert actor.relocation.owner is follower
    actor.editor_drag.position_owned = True
    follower.advance()
    assert not actor.relocation.active and follower._pending is None
    follower.reset()


def test_occluded_proximity_uses_nearest_safe_pose_and_records_the_limit(work_surface):
    actor, _, clock, _, target, _ = work_surface
    target.setGeometry(890, 20, 90, 30)
    obstacle = QLabel("Blocked area", actor.world.root)
    obstacle.setProperty("robotObstacle", True)
    obstacle.setGeometry(700, 0, 300, 320)
    obstacle.show()
    follower = strict_follower(actor, clock)
    follower.begin(target, kind="click")
    follower.advance()
    assert actor.relocation.active
    record = follower.records[-1]
    assert not record["within_range"] and record["proximity_status"] == "nearest_safe_pose"
    assert not body_rect(actor.relocation.goal, actor.body).intersects(Rect(700, 0, 1000, 320))
    duration = actor.relocation.duration
    actor.advance_frame(duration+.05)
    clock.now = duration+.05
    follower.advance()
    accepted = actor.relocation.accepted_auto_moves
    settled_at = clock.now
    for offset in (1.2, 3., 10.):
        clock.now = settled_at+offset
        follower.advance()
        assert not actor.relocation.active
    assert actor.relocation.accepted_auto_moves == accepted
    assert len(follower.records) == 1
    follower.reset()


def test_following_keeps_original_budget_for_short_walk_and_hover(work_surface):
    import math
    actor, _, clock, target, _, _ = work_surface
    actor.place(QPointF(645, 525-actor.FOOT_Y*actor.character_scale))
    follower = strict_follower(actor, clock)
    follower.begin(target, kind='click')
    follower.advance()
    assert actor.relocation.active and actor.relocation.method in {'walk', 'hover', 'walk_hover'}
    row = follower.records[-1]
    assert row['distance_fraction'] < .25
    assert row['travel_seconds'] == actor.relocation.duration == .5
    segment = actor.motion.segments[0]
    frames = [segment.motion(segment.duration*fraction) for fraction in (0., .25, .5, .75, 1.)]
    speeds = [math.hypot(frame.velocity.x, frame.velocity.y) for frame in frames]
    assert speeds[0] == speeds[-1] == 0.
    assert 0. < speeds[1] < speeds[2]
    assert speeds[3] == pytest.approx(speeds[1])
    actor.advance_frame(.2)
    clock.now = .2
    follower.advance()
    assert actor.relocation.active
    assert actor.motion.position != actor.relocation.goal
    actor.advance_frame(row['travel_seconds']-.2)
    clock.now = row['travel_seconds']
    follower.advance()
    assert not actor.relocation.active
    assert follower.records[-1]['status'] == 'reached'
    follower.reset()


def test_tiny_scene_has_no_safe_pose_and_does_not_claim_proximity(work_surface):
    actor, _, clock, target, _, _ = work_surface
    actor.world.root.resize(35, 35)
    target.setGeometry(2, 2, 20, 20)
    follower = strict_follower(actor, clock)
    follower.begin(target, kind="click")
    follower.advance()
    assert not actor.relocation.active
    assert follower.records[-1]["proximity_status"] == "no_safe_pose"
    assert not follower.records[-1]["within_range"]
    follower.reset()
