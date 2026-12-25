"""Navigation must retain one real pointing command throughout the Qt click."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSize, Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QWidget
from shiboken6 import isValid

from screph_character.demos.robot_scenario import RobotCursor, RobotDemoExecution, Wait
from screph_character.robot_actor import RobotActor
from screph_character.observation import ObservationId, ObservationState


class ControlledPause(Wait):
    """Keep production gesture boundaries while the test owns elapsed time."""

    def __init__(self, seconds):
        super().__init__(lambda: True, float("inf"))
        self.seconds = seconds


class MouseEvents(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.events = []

    def eventFilter(self, _widget, event):
        if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease}:
            self.events.append((event.type(), event.position().toPoint(), event.buttons()))
        return False


@pytest.fixture
def navigation(qtbot, tmp_path):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    container = QWidget(host)
    container.setGeometry(450, 120, 300, 230)
    nav = QListWidget(container)
    nav.setGeometry(15, 15, 250, 190)
    nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    # Construct and retain the wrappers: Qt-created rows can otherwise leave
    # stale Python wrappers when a failed-test traceback outlives destruction.
    rows = tuple(QListWidgetItem(text, nav) for text in ("First", "Selected row", "Last"))
    item = rows[1]
    item.setSizeHint(QSize(180, 32))
    nav.setCurrentRow(0)
    viewport = nav.viewport()
    observer = MouseEvents(host)
    viewport.installEventFilter(observer)
    clicked = []
    nav.itemClicked.connect(clicked.append)
    context = SimpleNamespace(workspace_root=tmp_path,
                              application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    actor = RobotActor(host)
    actor.timer.stop()
    cursor = RobotCursor(host, timing=execution.timing)
    execution.actor, execution.cursor = actor, cursor
    execution._settle = ControlledPause
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(350, 450))
    actor.advance_frame(0)
    surface = SimpleNamespace(host=host, container=container, nav=nav,
                              rows=rows, item=item, viewport=viewport,
                              observer=observer, clicked=clicked,
                              actor=actor, cursor=cursor, execution=execution,
                              region=lambda: nav.visualItemRect(item), flows=[])
    try:
        yield surface
    finally:
        # Close a suspended real gesture before any QObject cleanup, including
        # when an assertion fails with the mouse held down.
        for flow in surface.flows:
            flow.close()
        execution.timer.stop()
        cursor.stop()
        actor.stop()
        if isValid(nav):
            nav.setCurrentRow(0)
        assert isinstance(viewport, QWidget)


def advance_until(actor, predicate):
    for _ in range(1800):
        if predicate():
            return
        actor.advance_frame(1 / 60)
    pytest.fail("The real robot did not complete its approach")


def reach_shared_click_gap(surface):
    flow = surface.execution._click_navigation(
        surface.viewport, surface.region, target_name="selected-row")
    surface.flows.append(flow)
    approach_wait = next(flow)
    assert isinstance(approach_wait, Wait)
    assert not surface.actor.approach_state.point_ready
    advance_until(surface.actor, approach_wait.predicate)
    command_id = surface.actor.approach_state.command_id
    assert surface.actor.approach_state.point_ready
    cursor_remainder = next(flow)
    assert isinstance(cursor_remainder, ControlledPause)
    assert 0 < cursor_remainder.seconds <= surface.execution.timing.pointer_move
    shared_hold = next(flow)
    assert isinstance(shared_hold, ControlledPause)
    assert shared_hold.seconds == surface.execution.timing.before_click
    assert surface.observer.events == []
    assert surface.clicked == []
    return flow, command_id


def reach_mouse_hold(surface):
    flow, command_id = reach_shared_click_gap(surface)
    hold = next(flow)
    assert isinstance(hold, ControlledPause)
    assert hold.seconds == surface.execution.timing.click_hold
    assert surface.actor.approach_state.command_id == command_id
    assert surface.actor.approach_state.point_ready
    assert len(surface.observer.events) == 1
    event, point, buttons = surface.observer.events[0]
    assert event == QEvent.Type.MouseButtonPress
    assert point == surface.region().center()
    assert buttons & Qt.MouseButton.LeftButton
    assert surface.cursor._held_buttons == {
        Qt.MouseButton.LeftButton: Qt.KeyboardModifier.NoModifier}
    # QListWidget selects on press; itemClicked proves completed release. The
    # caller owns restoring the tentative row/page after an interrupted click.
    assert surface.nav.currentItem() is surface.item
    assert surface.clicked == []
    return flow, command_id


def lose_pointing_command(surface, loss, command_id):
    if loss == "region-changed":
        surface.item.setSizeHint(QSize(180, 48))
        surface.nav.doItemsLayout()
        # Region resolvers are observed by actor frames. Leave this pending to
        # prove the click guard itself refreshes the actor before checking it.
        assert surface.actor.approach_state.point_ready
    elif loss == "hidden":
        surface.viewport.hide()
    elif loss == "deleted":
        surface.nav.setViewport(QWidget())
        assert not isValid(surface.viewport)
    elif loss == "cancelled":
        assert surface.actor.cancel_approach(command_id)
    elif loss == "superseded":
        replacement = surface.actor.approach_and_point(
            surface.viewport, region=surface.region)
        assert replacement.accepted and replacement.command_id != command_id
        advance_until(surface.actor, lambda: surface.actor.approach_state.point_ready)
        assert surface.actor.approach_state.command_id == replacement.command_id
    else:
        raise AssertionError(loss)


@pytest.mark.parametrize("loss", ["region-changed", "hidden", "deleted", "cancelled", "superseded"])
def test_navigation_rechecks_same_command_after_shared_before_click_gap(navigation, loss):
    flow, command_id = reach_shared_click_gap(navigation)
    lose_pointing_command(navigation, loss, command_id)
    # Deletion is rejected by the shared input cycle before a position resolver
    # can run; the navigation consumer must still report an incomplete click.
    if loss == "deleted":
        with pytest.raises(RuntimeError, match="navigation click did not complete"):
            next(flow)
    else:
        with pytest.raises(RuntimeError, match="superseded|highlighted control"):
            next(flow)
    assert navigation.observer.events == []
    assert navigation.clicked == []
    assert navigation.nav.currentRow() == 0
    assert not navigation.cursor._held_buttons
    if loss == "superseded":
        assert navigation.actor.approach_state.command_id != command_id
        assert navigation.actor.approach_state.point_ready
    else:
        assert not navigation.actor.approach_state.point_ready
        assert navigation.actor.point_target is None
    if loss == "region-changed":
        assert navigation.actor.approach_state.outcome == "geometry_changed"


@pytest.mark.parametrize("loss", ["region-changed", "hidden", "cancelled", "superseded"])
def test_navigation_losing_point_while_pressed_releases_outside_without_activation(navigation, loss):
    flow, command_id = reach_mouse_hold(navigation)
    lose_pointing_command(navigation, loss, command_id)
    if loss == "hidden":
        # The shared cycle rejects unavailable physical input geometry first.
        with pytest.raises(RuntimeError, match="navigation click did not complete"):
            next(flow)
    else:
        with pytest.raises(RuntimeError, match="superseded|highlighted control"):
            next(flow)
    assert [event[0] for event in navigation.observer.events] == [
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
    assert navigation.observer.events[-1][1] == QPoint(-10, -10)
    assert navigation.observer.events[-1][2] == Qt.MouseButton.NoButton
    assert navigation.clicked == []
    assert not navigation.cursor._held_buttons
    releases = [event for event in navigation.execution.pointing_events
                if event["event"] == "release"]
    assert len(releases) == 1
    assert releases[0]["expected_command_id"] == command_id
    assert releases[0]["input_position"] == [-10, -10]
    if loss == "superseded":
        assert navigation.actor.approach_state.command_id != command_id
        assert navigation.actor.approach_state.point_ready
    else:
        assert not navigation.actor.approach_state.point_ready
        assert navigation.actor.point_target is None
    if loss == "region-changed":
        assert navigation.actor.approach_state.outcome == "geometry_changed"


def test_navigation_deleted_during_hold_releases_cursor_receipt_without_activation(navigation):
    flow, command_id = reach_mouse_hold(navigation)
    lose_pointing_command(navigation, "deleted", command_id)
    with pytest.raises(RuntimeError, match="navigation click did not complete"):
        next(flow)
    assert navigation.clicked == []
    assert not navigation.cursor._held_buttons
    # Qt has destroyed the receiver, so no release is delivered to its wrapper.
    assert len(navigation.observer.events) == 1


def test_navigation_same_ready_command_clicks_the_actual_row_exactly_once(navigation):
    flow, command_id = reach_mouse_hold(navigation)
    feedback = next(flow)
    assert isinstance(feedback, ControlledPause)
    assert feedback.seconds == navigation.execution.timing.feedback
    assert navigation.clicked == [navigation.item]
    assert navigation.nav.currentItem() is navigation.item
    assert not navigation.cursor._held_buttons
    assert [event[0] for event in navigation.observer.events] == [
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
    assert navigation.observer.events[-1][1] == navigation.region().center()
    assert navigation.observer.events[-1][2] == Qt.MouseButton.NoButton
    with pytest.raises(StopIteration):
        next(flow)
    flow.close()
    assert navigation.clicked == [navigation.item]
    events = navigation.execution.pointing_events
    assert [event["event"] for event in events] == [
        "request", "ready", "press_ready", "press", "release_ready", "release"]
    for event in events:
        assert event["expected_command_id"] == event["command"]["command_id"] == command_id
        assert event["target_name"] == "selected-row"
        assert event["target_available"]
        assert event["avoid"] == []
        assert event["time"] >= 0
    rect = navigation.actor.target_snapshot.rect
    expected_rect = [rect.x(), rect.y(), rect.width(), rect.height()]
    point = navigation.region().center()
    for event in (events[3], events[-1]):
        assert event["command"]["phase"] == "ready"
        assert event["command"]["outcome"] == "ready"
        assert event["target_scene_rect"] == expected_rect
        assert event["input_position"] == [point.x(), point.y()]


def test_navigation_flow_close_during_hold_releases_without_activation(navigation):
    flow, _command_id = reach_mouse_hold(navigation)
    flow.close()
    assert [event[0] for event in navigation.observer.events] == [
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
    assert navigation.observer.events[-1][1] == QPoint(-10, -10)
    assert navigation.observer.events[-1][2] == Qt.MouseButton.NoButton
    assert navigation.clicked == []
    assert not navigation.cursor._held_buttons


@pytest.mark.parametrize("stop_flag", ["cancel_requested", "done"])
def test_navigation_stopped_during_hold_releases_and_returns_without_activation(navigation, stop_flag):
    flow, _command_id = reach_mouse_hold(navigation)
    setattr(navigation.execution, stop_flag, True)
    with pytest.raises(StopIteration):
        next(flow)
    assert [event[0] for event in navigation.observer.events] == [
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
    assert navigation.observer.events[-1][1] == QPoint(-10, -10)
    assert navigation.observer.events[-1][2] == Qt.MouseButton.NoButton
    assert navigation.clicked == []
    assert not navigation.cursor._held_buttons
    assert not navigation.actor.approach_state.point_ready
    assert navigation.actor.point_target is None


def test_interruption_evidence_error_preserves_original_guard_failure(navigation, monkeypatch):
    flow, command_id = reach_mouse_hold(navigation)
    navigation.actor.cancel_approach(command_id)
    record = navigation.execution._record_point

    def fail_interruption(event, **details):
        if event == "interrupted":
            raise OSError("evidence disk unavailable")
        record(event, **details)

    monkeypatch.setattr(navigation.execution, "_record_point", fail_interruption)
    with pytest.raises(RuntimeError, match="highlighted control: cancelled") as failure:
        next(flow)
    assert "evidence disk unavailable" in " ".join(failure.value.__notes__)
    assert navigation.observer.events[-1][1] == QPoint(-10, -10)
    assert not navigation.cursor._held_buttons and navigation.clicked == []


def test_navigation_consumer_rolls_back_page_selected_on_press(navigation):
    host, nav, execution = navigation.host, navigation.nav, navigation.execution
    host.nav_list = nav
    host._nav_items = [(item, index) for index, item in enumerate(navigation.rows)]
    host._page_specs = [{"attr": name} for name in ("initial", "tray_app_tab", "last")]
    opened_rows = []
    nav.currentRowChanged.connect(opened_rows.append)
    flow = execution._navigate("tray_app_tab")
    navigation.flows.append(flow)
    assert next(flow).seconds == .2
    wait = next(flow)
    advance_until(navigation.actor, wait.predicate)
    assert 0 < next(flow).seconds <= execution.timing.pointer_move
    assert next(flow).seconds == execution.timing.before_click
    assert next(flow).seconds == execution.timing.click_hold
    assert opened_rows == [1] and nav.currentRow() == 1
    navigation.actor.cancel_approach(navigation.actor.approach_state.command_id)
    with pytest.raises(RuntimeError, match="highlighted control"):
        next(flow)
    assert opened_rows == [1, 0] and nav.currentRow() == 0
    assert navigation.clicked == []
    assert navigation.observer.events[-1][1] == QPoint(-10, -10)


@pytest.mark.parametrize("boundary", ["before-press", "before-release"])
def test_observation_with_same_serial_invalidates_navigation_at_input_boundary(navigation, boundary):
    flow, strict_id = (reach_mouse_hold(navigation) if boundary == "before-release"
                       else reach_shared_click_gap(navigation))
    # The two counters intentionally produce the same serial on their first
    # request. Their distinct ID types must not turn gaze into click authority.
    observed_field = QWidget(navigation.host)
    observed_field.setGeometry(650, 550, 140, 30)
    observed_field.show()
    observation = navigation.actor.observe_widget(observed_field)
    assert observation.command_id == ObservationId(strict_id)
    assert observation.command_id != strict_id
    assert observation.phase == "acquiring"
    assert not navigation.actor.approach_state.point_ready
    with pytest.raises(RuntimeError, match="Read-only observation cannot authorize"):
        next(flow)
    assert navigation.clicked == [] and not navigation.cursor._held_buttons
    if boundary == "before-release":
        assert [event[0] for event in navigation.observer.events] == [
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
        assert navigation.observer.events[-1][1] == QPoint(-10, -10)
    else:
        assert navigation.observer.events == []

    interrupted = navigation.execution.pointing_events[-1]
    assert interrupted["event"] == "interrupted"
    assert interrupted["expected_command_id"] == strict_id
    assert interrupted["command"]["phase"] == "cancelled"
    # The old strict receipt must not borrow the new gaze target or candidate.
    assert not interrupted["target_available"] and not interrupted["candidate_current"]
    assert interrupted["target_scene_rect"] is None and interrupted["target_point"] is None
    assert interrupted["finger_tip"] is None and interrupted["finger_error"] is None
    assert interrupted["candidate"] is None
    assert interrupted["candidate_omitted_reason"] == "inactive_command"


@pytest.mark.parametrize("as_state", [False, True])
def test_navigation_guard_rejects_observation_typed_authority_even_with_strict_ready(navigation, as_state):
    _flow, strict_id = reach_shared_click_gap(navigation)
    authority = (ObservationState(ObservationId(strict_id), "observed", "observed")
                 if as_state else ObservationId(strict_id))
    assert navigation.actor.approach_state.point_ready
    with pytest.raises(RuntimeError, match="Read-only observation cannot authorize"):
        navigation.execution._require_point_ready(authority)
    assert navigation.observer.events == [] and navigation.clicked == []
