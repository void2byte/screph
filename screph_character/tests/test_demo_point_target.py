"""The demo installs a live QWidget region, with the actor owning its lifetime."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QWidget
from shiboken6 import delete, isValid

from screph_character.demos.robot_scenario import RobotDemoExecution, Wait
from screph_character.presentation.targets import WidgetTarget
from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import inside


class CursorRecorder:
    def __init__(self):
        self.target = None
        self.finished = False

    def set_pointer_mode(self, mode):
        self.pointer_mode = mode

    def point(self, resolve, duration, *, reduced_motion):
        self.target = resolve()
        self.duration = duration
        self.clock = SimpleNamespace(elapsed=lambda: 0)

    def finish_point(self):
        self.finished = True


@pytest.fixture
def demo_surface(qtbot, tmp_path):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    container = QWidget(host)
    container.setGeometry(450, 120, 300, 230)
    nav = QListWidget(container)
    nav.setGeometry(15, 15, 250, 190)
    nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    # Qt owns the inserted rows, but Python must construct their wrappers:
    # addItems' C++-created rows can retain a valid-looking stale wrapper after
    # owner destruction, especially when a failed-test traceback holds it.
    rows = tuple(QListWidgetItem(text, nav) for text in ("First", "Selected row", "Last"))
    item = rows[1]
    # QAbstractScrollArea owns its viewport. Retain the same Python wrapper
    # through the fixture teardown, including source reparent/replacement.
    viewport = nav.viewport()
    item.setSizeHint(QSize(180, 32))
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(350, 450))
    actor.advance_frame(0)
    context = SimpleNamespace(workspace_root=tmp_path,
                              application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    execution.actor = actor
    execution.cursor = CursorRecorder()
    execution._settle = lambda _seconds: Wait(lambda: True, float("inf"))
    yield host, container, nav, item, actor, execution
    execution.timer.stop()
    actor.stop()
    assert isinstance(viewport, QWidget)


def install_demo_target(execution, widget, region=None):
    """Drive the real consumer until its own approach command is point-ready."""
    flow = execution._point(widget, region)
    for _ in range(3):
        try:
            wait = next(flow)
        except StopIteration:
            assert execution.actor.approach_state.point_ready
            assert execution.cursor.finished
            return execution.actor.point_target
        for _ in range(1800):
            if wait.predicate():
                break
            execution.actor.advance_frame(1/60)
        else:
            pytest.fail("The demo did not finish approaching the target")
    pytest.fail("The demo did not install its pointing target")


def assert_row_snapshot(actor, widget, rect):
    snapshot = actor.target_snapshot
    assert snapshot.available
    origin = actor.mapToScene(actor.viewport().mapFromGlobal(
        widget.mapToGlobal(rect.topLeft())))
    end = actor.mapToScene(actor.viewport().mapFromGlobal(
        widget.mapToGlobal(rect.topLeft()+QPoint(rect.width(), rect.height()))))
    expected = QRectF(origin, end)
    assert snapshot.rect == expected
    state = actor.approach_state
    assert state.point_ready
    assert state.side in {"left", "right"}
    edge = expected.right() if state.side == "right" else expected.left()
    assert snapshot.point == QPointF(edge, expected.center().y())
    assert snapshot.point != actor.mapToScene(actor.viewport().mapFromGlobal(
        widget.mapToGlobal(widget.rect().center())))


def assert_unbound(actor):
    assert actor.point_target is None
    assert not actor.target_snapshot.available
    assert actor.attention.identity is None


def test_real_demo_cancels_changed_geometry_and_requires_a_fresh_approach(demo_surface):
    _, container, nav, item, actor, execution = demo_surface
    region = lambda: nav.visualItemRect(item)
    target = install_demo_target(execution, nav.viewport(), region)
    assert isinstance(target, WidgetTarget)
    assert target.widget is nav.viewport() and target.region is region
    assert execution.cursor.target.widget is nav.viewport()
    actor.advance_frame(.05)
    initial = QRectF(actor.target_snapshot.rect)
    command_id = actor.approach_state.command_id
    assert_row_snapshot(actor, nav.viewport(), region())
    container.move(container.pos()+QPoint(17, 9))
    item.setSizeHint(QSize(180, 48))
    nav.doItemsLayout()
    actor.advance_frame(.05)
    assert actor.approach_state.command_id == command_id
    assert actor.approach_state.phase == "cancelled"
    assert actor.approach_state.outcome == "geometry_changed"
    assert_unbound(actor)
    install_demo_target(execution, nav.viewport(), region)
    assert actor.approach_state.command_id > command_id
    assert_row_snapshot(actor, nav.viewport(), region())
    assert actor.target_snapshot.rect.topLeft() == initial.topLeft()+QPointF(17, 9)
    assert actor.target_snapshot.rect.height() == 48
    command_id = actor.approach_state.command_id
    actor.scale(2, 2)
    actor.advance_frame(.05)
    assert actor.approach_state.command_id == command_id
    assert actor.approach_state.phase == "cancelled"
    assert actor.approach_state.outcome == "geometry_changed"
    assert_unbound(actor)
    # Zooming the view reduces its visible scene bounds; the old scene pose is
    # now off screen. Budgeted travel may recover with CRT relocation, but only
    # into a freshly checked pose for the transformed target.
    assert not inside(actor.motion.position, actor.body, actor.world.snapshot().bounds)
    install_demo_target(execution, nav.viewport(), region)
    assert actor.approach_state.point_ready
    assert actor.relocation.method == "teleport"
    assert inside(actor.motion.position, actor.body, actor.world.snapshot().bounds)
    assert actor.approach_state.command_id > command_id
    assert_row_snapshot(actor, nav.viewport(), region())
    assert actor.target_snapshot.rect.height() == 24


def test_direct_point_at_still_follows_dynamic_region_geometry(demo_surface):
    _, container, nav, item, actor, _ = demo_surface
    region = lambda: nav.visualItemRect(item)
    actor.point_at(nav.viewport(), region=region)
    actor.advance_frame(.05)
    initial = QRectF(actor.target_snapshot.rect)
    container.move(container.pos()+QPoint(17, 9))
    item.setSizeHint(QSize(180, 48))
    nav.doItemsLayout()
    actor.advance_frame(.05)
    assert actor.target_snapshot.rect.topLeft() == initial.topLeft()+QPointF(17, 9)
    assert actor.target_snapshot.rect.height() == 48
    assert actor.target_snapshot.point == actor.target_snapshot.rect.center()
    actor.scale(2, 2)
    actor.advance_frame(.05)
    assert actor.target_snapshot.rect.height() == 24
    assert actor.target_snapshot.point == actor.target_snapshot.rect.center()


def test_demo_waits_for_its_command_before_finishing_the_highlight(demo_surface):
    _, _, nav, item, actor, execution = demo_surface
    flow = execution._point(nav.viewport(), lambda: nav.visualItemRect(item))
    wait = next(flow)
    assert actor.approach_state.accepted
    assert not actor.approach_state.point_ready
    assert not wait.predicate()
    assert not execution.cursor.finished
    flow.close()
    assert actor.approach_state.phase == "cancelled"
    assert_unbound(actor)


@pytest.mark.parametrize("interruption", ["cancelled", "superseded", "geometry_changed"])
def test_demo_does_not_report_an_interrupted_command_as_ready(demo_surface, interruption):
    _, container, nav, item, actor, execution = demo_surface
    flow = execution._point(nav.viewport(), lambda: nav.visualItemRect(item))
    wait = next(flow)
    command_id = actor.approach_state.command_id
    if interruption == "cancelled":
        assert actor.cancel_approach(command_id)
    elif interruption == "superseded":
        replacement = actor.approach_and_point(nav.viewport(), region=lambda: nav.visualItemRect(item))
        assert replacement.accepted and replacement.command_id != command_id
    else:
        # Establish the first frame's geometry before changing the source.
        actor.advance_frame(1/60)
        container.move(container.pos()+QPoint(17, 9))
        actor.advance_frame(1/60)
    assert wait.predicate()
    with pytest.raises(RuntimeError, match="superseded|highlighted control"):
        next(flow)
    assert not execution.cursor.finished
    if interruption == "superseded":
        assert actor.approach_state.command_id == replacement.command_id
        assert actor.approach_state.phase not in {"cancelled", "rejected"}
    else:
        assert not actor.approach_state.point_ready
        assert_unbound(actor)


def test_demo_rechecks_point_readiness_after_the_highlight_hold(demo_surface):
    _, _, nav, item, actor, execution = demo_surface
    flow = execution._point(nav.viewport(), lambda: nav.visualItemRect(item))
    wait = next(flow)
    for _ in range(1800):
        if wait.predicate():
            break
        actor.advance_frame(1/60)
    else:
        pytest.fail("The demo did not finish approaching the target")
    assert actor.approach_state.point_ready
    next(flow)  # The actor arrived within the remaining cursor animation budget.
    assert not execution.cursor.finished
    assert actor.cancel_approach(actor.approach_state.command_id)
    with pytest.raises(RuntimeError, match="highlighted control"):
        next(flow)
    assert_unbound(actor)


@pytest.mark.parametrize("loss", ["hidden", "deleted", "reparented",
                                  "ancestor-hidden", "ancestor-deleted", "ancestor-reparented"])
def test_real_demo_region_releases_immediately_on_widget_or_ancestor_loss(demo_surface, qtbot, loss):
    _, container, nav, item, actor, execution = demo_surface
    install_demo_target(execution, nav.viewport(), lambda: nav.visualItemRect(item))
    actor.advance_frame(.1)
    assert actor.target_snapshot.available
    victim = container if loss.startswith("ancestor-") else nav.viewport()
    if loss.endswith("hidden"):
        victim.hide()
    elif loss.endswith("deleted"):
        if victim is container:
            delete(victim)
            assert not isValid(item)
        else:
            # Let QAbstractScrollArea destroy its owned viewport when replacing it.
            nav.setViewport(QWidget())
    else:
        other = QWidget()
        qtbot.addWidget(other)
        victim.setParent(other)
        if victim is not container:
            nav.setViewport(QWidget())
    assert_unbound(actor)
    actor.advance_frame(.05)
    assert_unbound(actor)


def test_real_demo_full_widget_target_remains_supported(demo_surface):
    _, _, nav, _, actor, execution = demo_surface
    install_demo_target(execution, nav.viewport())
    actor.advance_frame(.05)
    assert actor.target_snapshot.available
    assert actor.target_snapshot.rect.width() == nav.viewport().width()
    assert actor.target_snapshot.rect.height() == nav.viewport().height()


@pytest.mark.parametrize("rect", [QRect(), QRect(-1, 0, 10, 10),
                                  QRect(0, 0, 10000, 10), QRectF(0, 0, float("nan"), 10),
                                  QRectF(float("inf"), 0, 10, 10)])
def test_invalid_dynamic_region_releases_instead_of_using_viewport_center(demo_surface, rect):
    _, _, nav, item, actor, execution = demo_surface
    current = [nav.visualItemRect(item)]
    install_demo_target(execution, nav.viewport(), lambda: current[0])
    actor.advance_frame(.05)
    assert actor.target_snapshot.available
    current[0] = rect
    actor.advance_frame(.05)
    assert_unbound(actor)
    current[0] = nav.visualItemRect(item)
    actor.advance_frame(.05)
    assert_unbound(actor)


def test_region_resolves_once_per_frame_copies_anchor_bounds_and_preserves_preparation(demo_surface):
    _, _, nav, item, actor, execution = demo_surface
    install_demo_target(execution, nav.viewport(), lambda: nav.visualItemRect(item))
    calls, anchors = [], []

    def region():
        calls.append(True)
        return QRectF(nav.visualItemRect(item)).adjusted(.25, .5, -.25, -.5)

    def anchor(rect):
        anchors.append(QRectF(rect))
        point = rect.center()
        rect.setWidth(0)
        return point

    actor.point_at(nav.viewport(), region=region, anchor=anchor)
    assert calls == []
    actor.advance_frame(.05)
    assert len(calls) == len(anchors) == 1
    assert actor.target_snapshot.rect == anchors[0]
    assert actor.point_target.scene_rect().width() == nav.viewport().width()
    assert actor.point_target.capture().deviceIndependentSize().height() == nav.viewport().height()
    assert len(calls) == 1  # Full-widget presentation operations do not resolve a region.
    age = actor.attention.age
    target = actor.point_target
    actor.point_at(nav.viewport(), region=region, anchor=anchor)
    assert actor.point_target is target and actor.attention.age == age
    actor.viewport().repaint()
    actor.viewport().repaint()
    assert len(calls) == 1
    actor.advance_frame(.05)
    assert len(calls) == len(anchors) == 2
    assert actor.attention.age == pytest.approx(age+.05)
    assert actor.target_snapshot.rect.width() == pytest.approx(nav.visualItemRect(item).width()-.5)
    replacement_calls = []
    actor.point_at(nav.viewport(), region=lambda: (replacement_calls.append(True) or region()),
                   anchor=anchor)
    assert actor.point_target is target and actor.attention.age == pytest.approx(age+.05)
    actor.advance_frame(.05)
    assert replacement_calls == [True] and len(calls) == 3
    assert actor.attention.age == pytest.approx(age+.1)


@pytest.mark.parametrize("failure", ["exception", "wrong-type"])
def test_region_programming_error_releases_before_propagating(demo_surface, failure):
    _, _, nav, _, actor, _ = demo_surface

    def region():
        if failure == "exception":
            raise RuntimeError("region failed")
        return QPointF()

    actor.point_at(nav.viewport(), region=region)
    with pytest.raises(RuntimeError if failure == "exception" else TypeError):
        actor.advance_frame(.05)
    assert_unbound(actor)


def test_region_requires_real_widget_and_a_rectangle_resolver(demo_surface):
    _, _, nav, _, actor, _ = demo_surface
    with pytest.raises(TypeError, match="region"):
        actor.point_at(lambda: QPointF(100, 100), region=lambda: QRect(0, 0, 10, 10))
    with pytest.raises(TypeError, match="region"):
        actor.point_at(nav.viewport(), region=QRect(0, 0, 10, 10))
