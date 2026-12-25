"""Dense observed widgets and a reference endpoint oracle, without timing gates."""
import json
import random

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QLabel, QWidget

from screph_character import proximity, work_area_geometry
from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import Point, Rect, body_rect, colliding, inside
from screph_character.work_area_geometry import visible_envelope


def original_search(actor, target, search, protected, workload):
    """The former all-candidates/all-obstacles algorithm, retained as test oracle."""
    if search.width < 0 or search.height < 0:
        return None
    world = actor.world.snapshot_near(search.expanded(actor.body.width, actor.body.height))
    width, height = actor.body.half_width, actor.body.height
    cx, cy = (target.left+target.right)/2, (target.top+target.bottom)/2+height/2
    envelope = visible_envelope(actor, Point(0, 0), settled=True)
    workload["rig_transforms"] += 1
    search = Rect(max(search.left, world.bounds.left-envelope.left),
                  max(search.top, world.bounds.top-envelope.top),
                  min(search.right, world.bounds.right-envelope.right),
                  min(search.bottom, world.bounds.bottom-envelope.bottom))
    if search.width < 0 or search.height < 0:
        return None
    rectangles = [(o.rect, -width, -height, width, 0) for o in world.obstacles]
    rectangles += [(r, envelope.left, envelope.top, envelope.right, envelope.bottom) for r in protected]
    xs = {search.left, search.right, max(search.left, min(search.right, cx))}
    for rect, left, top, right, bottom in rectangles:
        xs.update(x for x in (rect.left-right, rect.right-left) if search.left <= x <= search.right)
    best = None
    for x in sorted(xs):
        ys = {search.top, search.bottom, max(search.top, min(search.bottom, cy))}
        for rect, left, top, right, bottom in rectangles:
            workload["configuration_tests"] += 1
            if x+right > rect.left and x+left < rect.right:
                ys.update(y for y in (rect.top-bottom, rect.bottom-top) if search.top <= y <= search.bottom)
        for y in sorted(ys):
            point = Point(x, y)
            workload["y_candidates"] += 1
            if not inside(point, actor.body, world.bounds):
                continue
            workload["configuration_tests"] += len(world.obstacles)
            if colliding(point, actor.body, world):
                continue
            unsafe = False
            for rect in protected:
                workload["configuration_tests"] += 1
                workload["rig_transforms"] += 1
                if visible_envelope(actor, point, settled=True).intersects(rect):
                    unsafe = True
                    break
            if unsafe:
                continue
            score = (max(abs(x-cx)/world.bounds.width, abs(y-cy)/world.bounds.height),
                     (x-cx)**2+(y-cy)**2, x, y)
            if best is None or score < best[0]:
                best = score, point
    return best[1] if best else None


@pytest.fixture
def dense_surface(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1200, 900)
    controls = []
    for row in range(8):
        for column in range(10):
            widget = QLabel(f"Actual solid {row}:{column}", host)
            widget.setProperty("robotObstacle", True)
            widget.setGeometry(120+column*88+row*3, 75+row*78, 61+row%3, 28)
            controls.append(widget)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(1100, 760))
    yield actor, controls
    actor.stop()


def assert_safe(actor, point, protected):
    if point is None:
        return
    world = actor.world.snapshot_near(body_rect(point, actor.body).expanded(1))
    assert inside(point, actor.body, world.bounds)
    assert not colliding(point, actor.body, world)
    envelope = visible_envelope(actor, point, settled=True)
    assert world.bounds.left <= envelope.left <= envelope.right <= world.bounds.right
    assert world.bounds.top <= envelope.top <= envelope.bottom <= world.bounds.bottom
    assert not any(envelope.intersects(rect) for rect in protected)


@pytest.mark.parametrize("scale", [1/3, .6])
def test_dense_real_surface_matches_reference_without_repeated_candidate_transforms(dense_surface, scale, monkeypatch):
    actor, controls = dense_surface
    actor.robot.setScale(scale)
    search = Rect(30, 100, 1150, 870)
    world = actor.world.snapshot_near(search)
    assert len(world.obstacles) == len(controls) == 80
    target = Rect(505, 350, 507, 352)
    protected = (Rect(440, 300, 560, 410).expanded(proximity.WORK_AREA_CLEARANCE),)
    old = dict(configuration_tests=0, rig_transforms=0, y_candidates=0)
    expected = original_search(actor, target, search, protected, old)
    actual_transforms = []
    original_envelope = work_area_geometry.visible_envelope
    def counted(*args, **kwargs):
        actual_transforms.append(True)
        return original_envelope(*args, **kwargs)
    monkeypatch.setattr(work_area_geometry, "visible_envelope", counted)
    new = {}
    actual = work_area_geometry.nearest_safe_feet(actor, Point((target.left+target.right)/2, (target.top+target.bottom)/2+actor.body.height/2), search, protected, workload=new)
    assert actual is not None and expected is not None
    assert (actual.x, actual.y) == pytest.approx((expected.x, expected.y), abs=2e-7)
    assert_safe(actor, actual, protected)
    assert len(actual_transforms) == new["rig_transforms"] == 1
    assert new["y_candidates"] <= new["x_columns"]
    assert old["y_candidates"] > new["y_candidates"]*5
    assert old["configuration_tests"] > new["interval_tests"]*5
    print(json.dumps(dict(scale=scale, original=old, interval_union=new), sort_keys=True))


def test_seeded_target_relayout_and_full_range_search_match_geometry_oracle(dense_surface):
    actor, controls = dense_surface
    rng = random.Random(173)
    for _ in range(12):
        widget = controls[rng.randrange(len(controls))]
        widget.move(widget.x()+rng.randint(-15, 15), widget.y()+rng.randint(-10, 10))
        cx, cy = rng.uniform(170, 1010), rng.uniform(130, 720)
        target = Rect(cx-1, cy-1, cx+1, cy+1)
        protected = (Rect(cx-25, cy-17, cx+25, cy+17).expanded(proximity.WORK_AREA_CLEARANCE),)
        search = Rect(max(30, cx-240), max(100, cy-180), min(1150, cx+240), min(870, cy+180))
        old = dict(configuration_tests=0, rig_transforms=0, y_candidates=0)
        expected = original_search(actor, target, search, protected, old)
        actual = work_area_geometry.nearest_safe_feet(actor, Point((target.left+target.right)/2, (target.top+target.bottom)/2+actor.body.height/2), search, protected)
        if expected is None:
            assert actual is None
        else:
            assert actual is not None
            assert (actual.x, actual.y) == pytest.approx((expected.x, expected.y), abs=2e-7)
            assert_safe(actor, actual, protected)


@pytest.mark.parametrize("intervals,desired,expected", [
    ([(10, 30), (20, 40), (30, 70)], 25, 10),
    ([(10, 30), (30, 50)], 30, 30),
    ([(0, 100)], 50, None),
    ([(20, 40)], 60, 60),
])
def test_open_interval_union_preserves_tangencies_and_impossible_ranges(intervals, desired, expected):
    workload = dict(merged_intervals=0)
    assert work_area_geometry._closest_free_y(intervals, 5, 95, desired, workload) == expected
