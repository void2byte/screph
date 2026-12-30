"""Two different timeline frames, a persistent thumbnail, and one optional character."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QAbstractAnimation, QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from ai_agent.ui.agent_place_view import AgentPlaceView
from ai_agent.ui.agent_roster import FREE, AgentRow
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.domain.companion_preferences import CompanionPreferences
from screen_selector.selector.ui.canvas.agent_monitor import AgentMonitor
from screen_selector.selector.ui.canvas.agent_monitor_picture import MonitorPicture
from screen_selector.selector.ui.canvas.companion import CanvasCompanion
from screen_selector.selector.ui.canvas.companion_target import monitor_origin
from tests.test_agent_capture_read_frame import COLORS
from tests.test_agent_places import commands, folder_manager, selector
from tests.test_companion_camera import scene


def _finish(animation):
    animation.setCurrentTime(animation.duration())


@pytest.fixture
def pair(scene, selector, folder_manager, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    _, window, view, area = scene
    window.canvas_workspace.primary_pane().set_navigation_widget(QWidget())
    window.canvas_map_layer.minimap = None
    window.capture_bridge = SimpleNamespace(pending_frame_publication=lambda: None)
    window.canvas_controller.image_source = None
    window.screen_capture_widget = selector.screen_capture_widget
    window.agent_places = places = selector.agent_places
    folder_manager.set_current_frame(0)
    selector.roster.rows = (AgentRow("screph:a", FREE, "Агент Screph", "Агент Screph", ""),)
    projection = AgentPlaceView(window, places, roster=selector.roster)
    monitor = AgentMonitor(window, projection)
    owner = CanvasCompanion(window, agent_view=projection, agent=places.companion_agent(projection), monitor=monitor)
    places.reset.connect(owner.reset_agent)
    placement = folder_manager.timeline_mapping_service().resolve_placement(2)
    region = AgentRegion("a", "Button", "rect", ((1., 1.), (4., 4.)))
    place = AgentPlace(kind="canvas.create_regions", target=placement, phase="proposed", regions=(region,),
                       source_size=(40, 30))
    publish = places.begin_turn("screph:a", continuation=False)
    publish(place)
    projection.refresh()
    try:
        yield SimpleNamespace(owner=owner, monitor=monitor, publish=publish, place=place, projection=projection,
                              places=places, view=view, area=area, manager=folder_manager, window=window)
    finally:
        owner.cleanup()
        projection.close_frame()


def _ready(pair, qtbot):
    qtbot.waitUntil(lambda: pair.monitor.picture is not None, timeout=30000)
    assert pair.monitor.expanded
    return pair.monitor.picture


def test_independent_thumbnail_and_full_window_never_move_the_playhead(pair, qtbot):
    monitor, manager = pair.monitor, pair.manager
    initial = pair.view.scale_factor
    moves = []
    manager.current_frame_changed.connect(moves.append)
    assert pair.owner.actor is None and monitor.isVisible()
    results = []
    pair.places.open_snapshot(pair.place.target, lambda image, error: results.append(image))
    picture = _ready(pair, qtbot)
    qtbot.waitUntil(lambda: bool(results), timeout=30000)
    assert picture.image.pixelColor(5, 5).getRgb()[:3] == COLORS[2]
    assert results[0].pixelColor(5, 5) == picture.image.pixelColor(5, 5)
    viewport = pair.area.viewport()
    assert viewport.rect().contains(monitor.geometry())
    assert monitor.x() < 15 and viewport.height() - monitor.geometry().bottom() <= 12
    assert monitor.width() * monitor.height() < viewport.width() * viewport.height() * .1
    assert monitor.grab().deviceIndependentSize().toSize() == monitor.size()
    # The explicit viewer action is independent of swapping the thumbnail.
    pair.projection.open_details(pair.projection.shown_key())
    qtbot.waitUntil(lambda: pair.projection._request is None, timeout=30000)
    window = pair.projection._frame_window
    assert window.isVisible() and window.image_view.image is not None
    qtbot.mouseClick(monitor.fold, Qt.MouseButton.LeftButton)
    assert not monitor.expanded and monitor.width() == monitor.height() == 28 and monitor.picture is None
    assert not monitor._source._cache
    assert SelectorLocalStateService().load_companion_behavior().collapsed
    assert window.isVisible() and window.image_view.image is not None
    assert not moves and pair.view.scale_factor == initial
    pair.publish(replace(pair.place, phase="applied"))
    pair.projection.refresh()
    assert monitor.isVisible() and not monitor.expanded and not monitor._load.isActive()
    qtbot.mouseClick(monitor, Qt.MouseButton.LeftButton)
    assert not _ready(pair, qtbot).proposed
    assert not SelectorLocalStateService().load_companion_behavior().collapsed
    assert not moves and manager.get_current_frame_number() == 0
    manager.set_current_frame(2)
    assert monitor.isHidden() and monitor.picture is None
    manager.set_current_frame(1)
    _ready(pair, qtbot)
    assert manager.get_current_frame_number() == 1
    pair.places._clear()
    assert monitor.isHidden() and monitor.picture is None and not monitor.toolTip()


def _show_source(pair, index):
    placement = pair.manager.timeline_mapping_service().resolve_placement(index)
    ref = placement.source_frame_ref
    pair.window.canvas_controller.image_source = SimpleNamespace(
        context=SimpleNamespace(metadata={"capture_timeline_placement": placement.to_dict()}),
        frame_ref=f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}",
        width=40, height=30)
    pair.window.canvas_controller.projection_hub.source_published.emit(index, index)
    QApplication.processEvents()


@pytest.fixture
def exchange(pair, qtbot):
    capture = pair.window.screen_capture_widget

    def seek(index, *, expected_source):
        assert expected_source == capture.temporal_source_service.revision_snapshot()
        pair.manager.set_current_frame(index)

    capture.controller.seek_frame = seek
    _show_source(pair, 0)
    _ready(pair, qtbot)
    return pair


@pytest.mark.parametrize("control", ["thumbnail", "caption"])
def test_two_clicks_swap_real_frame_addresses_and_restore_the_view_without_a_window(exchange, qtbot, control):
    pair = exchange
    monitor, manager, view = pair.monitor, pair.manager, pair.view
    moves, ready = [], []
    manager.current_frame_changed.connect(moves.append)
    monitor.visit_ready.connect(lambda: ready.append(True))
    for _ in range(3):
        pair.window.view_transform.zoom_in()
    bar = pair.area.horizontalScrollBar()
    bar.setValue(bar.value() + 57)
    show = pair.projection.caption.show_button
    button = monitor if control == "thumbnail" else show
    initial = view.scale_factor, view.pos()
    assert "Агент" in monitor.accessibleName() and "3" in monitor.accessibleName()
    assert show.text() == "Показать" and show.isEnabled() and "холсте" in show.toolTip()
    assert not monitor.highlight.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    assert moves == [2] and pair.projection._frame_window is None
    assert not ready and monitor.picture is None
    assert "Ваш кадр 1" in monitor.accessibleName()
    assert show.text() == "Вернуть" and "кадр 1" in show.toolTip()
    _show_source(pair, 2)
    picture = _ready(pair, qtbot)
    assert picture.image.pixelColor(5, 5).getRgb()[:3] == COLORS[0]
    assert not picture.after and picture.detail_scale == 1. and ready == [True]
    assert view.scale_factor < initial[0]
    assert monitor.highlight.isVisible() and monitor.highlight.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert monitor.highlight._outlines.proposed
    assert pair.area.viewport().childAt(monitor.geometry().center()) is monitor
    pair.window.view_transform.zoom_in()
    assert view.scale_factor != initial[0]
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    assert moves == [2, 0] and not monitor.highlight.isVisible()
    assert view.scale_factor != initial[0]  # no camera change on the previous pixels
    _show_source(pair, 0)
    assert (view.scale_factor, view.pos()) == initial
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[2]
    assert show.text() == "Показать" and show.isEnabled()
    assert pair.projection._frame_window is None


@pytest.mark.parametrize("settings", [{"collapsed": True}, {"preview": False}])
def test_caption_and_its_menu_can_exchange_without_expanding_a_thumbnail(exchange, settings):
    pair = exchange
    pair.owner.set_preferences(replace(pair.owner.preferences, **settings))
    caption = pair.projection.caption
    assert not pair.monitor.expanded
    caption.show_button.click()
    assert pair.manager.get_current_frame_number() == 2
    _show_source(pair, 2)
    assert not pair.monitor.expanded and pair.monitor.highlight._outlines.proposed
    caption._fill_menu()
    next(action for action in caption.agent_menu.actions() if action.text() == "Вернуть").trigger()
    assert pair.manager.get_current_frame_number() == 0
    _show_source(pair, 0)
    assert not pair.monitor.expanded and pair.projection._frame_window is None
    assert caption.show_button.text() == "Показать"


def test_caption_does_not_follow_a_changed_target_under_a_press_or_an_open_menu(exchange, qtbot):
    pair = exchange
    caption = pair.projection.caption
    caption._fill_menu()
    opened = next(action for action in caption.agent_menu.actions() if action.text() == "Показать")
    button = caption.show_button
    qtbot.mousePress(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    pair.publish(AgentPlace(target=pair.manager.timeline_mapping_service().resolve_placement(3)))
    pair.projection.refresh()
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    opened.trigger()
    assert pair.manager.get_current_frame_number() == 0 and pair.projection._frame_window is None
    button.click()
    assert pair.manager.get_current_frame_number() == 3
    _show_source(pair, 3)
    pair.monitor.click()
    assert pair.manager.get_current_frame_number() == 0 and pair.projection._frame_window is None


@pytest.mark.parametrize("click", ["mark", "tile"])
def test_timeline_opens_agent_on_canvas_and_keeps_one_return_thumbnail(exchange, qtbot, click):
    pair = exchange
    timeline = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"),
                                        frame_source=pair.manager)
    qtbot.addWidget(timeline)
    timeline.resize(950, 160)
    timeline.show()
    timeline.set_frame_count(pair.manager.get_frame_count())
    pair.projection.bind_timeline(timeline)
    requests = []
    timeline.go_to_frame_requested.connect(requests.append)
    timeline.go_to_frame_requested.connect(pair.manager.set_current_frame)
    pair.manager.current_frame_changed.connect(timeline.set_current_frame)
    try:
        strip = timeline.timeline_canvas
        pair.window.view_transform.zoom_in()
        original = pair.view.scale_factor
        mark, = strip.placed_agent_marks()
        tile = strip.frame_marker_rect(2).center()
        assert not mark.rect.contains(tile)
        point = mark.rect.center() if click == "mark" else tile
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point.toPoint())
        assert requests == [2] and pair.manager.get_current_frame_number() == 2
        _show_source(pair, 2)
        assert pair.monitor.highlight._outlines.proposed
        assert "Ваш кадр 1" in pair.monitor.accessibleName()
        assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[0]
        # A second pick of the already displayed frame cannot replace the return address.
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point.toPoint())
        assert pair.projection._frame_window is None
        pair.monitor.click()
        assert pair.manager.get_current_frame_number() == 0
        _show_source(pair, 0)
        assert pair.view.scale_factor == original
    finally:
        pair.projection.bind_timeline(None)
        timeline.cleanup()


def test_agent_highlight_only_marks_the_exact_published_frame_even_without_preview(exchange, qtbot):
    pair = exchange
    pair.owner.set_preferences(replace(pair.owner.preferences, preview=False))
    viewport = pair.area.viewport()

    def edge():
        image = viewport.grab().toImage()
        return image.pixelColor(image.width() // 2, 0).red()

    before = edge()
    pair.manager.set_current_frame(2)
    assert edge() == before  # Capture selected the destination, the previous pixels are still here.
    _show_source(pair, 2)
    assert pair.monitor.isHidden() and edge() > before + 50
    pair.window.canvas_controller.image_source.context.metadata["capture_timeline_placement"]["clip_id"] = "elsewhere"
    assert edge() == before
    _show_source(pair, 2)
    pair.publish(replace(pair.place, phase="rejected"))
    assert edge() == before and not pair.monitor.highlight.isVisible()


def test_visit_keeps_the_return_frame_until_a_manual_jump_or_reset(exchange, qtbot):
    pair = exchange
    monitor, manager = pair.monitor, pair.manager
    monitor.click()
    _show_source(pair, 2)
    other = manager.timeline_mapping_service().resolve_placement(3)
    pair.publish(AgentPlace(target=other))
    pair.projection.refresh()
    assert not monitor.highlight.isVisible() and manager.get_current_frame_number() == 2
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[0]
    monitor.click()
    _show_source(pair, 0)
    assert manager.get_current_frame_number() == 0
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[3]
    monitor.click()
    _show_source(pair, 3)
    manager.set_current_frame(1)
    _show_source(pair, 1)
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[3]
    monitor.click()
    assert "Ваш кадр 2" in monitor.accessibleName()
    pair.places._clear()
    assert monitor.isHidden() and not monitor.highlight.isVisible()
    assert monitor._visit is None and not monitor._source._cache


def test_timeline_visits_keep_the_original_view_even_when_the_agent_reaches_it(exchange):
    pair = exchange
    pair.window.view_transform.zoom_in()
    initial = pair.view.scale_factor
    pair.monitor.click()
    _show_source(pair, 2)
    for frame in (3, 0):
        pair.publish(AgentPlace(target=pair.manager.timeline_mapping_service().resolve_placement(frame)))
        pair.projection.refresh()
        assert "Ваш кадр 1" in pair.monitor.accessibleName()
        pair.projection.timeline_frame_activated.emit(frame)
        assert pair.manager.get_current_frame_number() != frame  # the timeline alone owns this seek
        pair.manager.set_current_frame(frame)
        _show_source(pair, frame)
    assert pair.monitor.isHidden() and pair.monitor._visit is None
    assert pair.view.scale_factor == initial and pair.projection._frame_window is None


def test_swap_rejects_busy_capture_wrong_source_and_a_changed_target_under_the_mouse(exchange, qtbot, monkeypatch):
    pair = exchange
    monitor, manager = pair.monitor, pair.manager
    _show_source(pair, 1)
    monitor.click()
    assert manager.get_current_frame_number() == 0 and monitor._visit is None
    _show_source(pair, 0)

    def busy(*args, **kwargs):
        raise ValueError("capture_timeline_busy")

    with monkeypatch.context() as patch:
        patch.setattr(pair.window.screen_capture_widget.controller, "seek_frame", busy)
        monitor.click()
        assert manager.get_current_frame_number() == 0 and monitor._visit is None
        assert "занят" in pair.window.statusBar().currentMessage()
    qtbot.mousePress(monitor, Qt.MouseButton.LeftButton, pos=monitor.rect().center())
    pair.publish(AgentPlace(target=manager.timeline_mapping_service().resolve_placement(3)))
    pair.projection.refresh()
    qtbot.mouseRelease(monitor, Qt.MouseButton.LeftButton, pos=monitor.rect().center())
    assert manager.get_current_frame_number() == 0
    _ready(pair, qtbot)
    monitor.click()
    _show_source(pair, 3)
    with monkeypatch.context() as patch:
        patch.setattr(pair.window.screen_capture_widget.controller, "seek_frame", busy)
        monitor.click()
        assert manager.get_current_frame_number() == 3 and "Ваш кадр 1" in monitor.accessibleName()
    monitor.click()
    assert manager.get_current_frame_number() == 0


def test_monitor_jet_laser_and_clickable_rest_position(pair, qtbot, monkeypatch):
    owner, monitor = pair.owner, pair.monitor
    now = 15.
    monkeypatch.setattr("screen_selector.selector.ui.canvas.companion.monotonic", lambda: now)
    initial = pair.view.scale_factor
    picture = _ready(pair, qtbot)
    _finish(monitor._zoom)
    owner.button.setChecked(True)
    actor = owner.actor
    actor.timer.stop()
    owner._timer.stop()
    owner._follow()
    assert owner.flight.moving and not owner.camera.moving
    owner.flight.setCurrentTime(owner.flight.duration() // 3)
    actor.advance_frame(.04)
    assert actor.motion_frame.airborne and actor.motion_frame.thrust > .35
    _finish(owner.flight)
    owner._follow()
    actor.advance_frame(.26)
    light = actor.agent_effects.frame
    origin = monitor_origin(actor, monitor)
    assert light and light.kind == "laser" and light.board is None and light.proposed
    assert monitor.screen.translated(origin).contains(light.target)
    assert light.target.width() == pytest.approx(monitor.projection().width() * 3 / picture.size[0])
    assert light.eyes == actor.robot.eye_positions()
    assert actor.robot.pos().x() > origin.x() + monitor.width()
    assert actor.robot.scale() * 220 < monitor.height() / 4
    before = actor.robot.pos()
    qtbot.mousePress(pair.view, Qt.MouseButton.LeftButton, pos=pair.view.rect().center())
    try:
        owner._follow()
        actor.advance_frame(.10)
        assert actor.agent_effects.frame.progress > light.progress and actor.robot.pos() == before
    finally:
        qtbot.mouseRelease(pair.view, Qt.MouseButton.LeftButton, pos=pair.view.rect().center())
    now += .4
    owner._follow()
    assert actor.mode == "point"
    now += 4
    actor.advance_frame(.10, presentation_seconds=4.)
    owner._follow()
    _finish(owner.flight)
    actor.advance_frame(.15)
    assert actor.robot.pos().y() == pytest.approx(origin.y() + monitor.height() - 13, abs=1.)
    assert actor.facing.view == "left" and actor.mode == "idle"
    from screen_selector.selector.ui.canvas.companion_contact import touches_robot
    center = actor.viewport().mapToGlobal(actor.mapFromScene(actor.robot.mapToScene(QPointF())))
    assert touches_robot(actor, center)
    assert not owner.camera.moving and pair.view.scale_factor == initial
    assert pair.manager.get_current_frame_number() == 0
    # A pointer in the detail controls the hand and readout, never the body or playhead.
    station = actor.robot.pos()
    bounds = monitor.projection()
    local = bounds.topLeft() + QPointF(bounds.width() * 3.25 / 40., bounds.height() * 2.45 / 30.)
    _move(monitor, local)
    assert monitor.inspection() == (local, 3, 2)
    owner._follow()
    actor.advance_frame(.16)
    assert actor.mode == "point" and actor.robot.pos() == station and not owner.flight.moving
    assert actor.target_snapshot.point == origin + local
    assert monitor.grab().deviceIndependentSize().toSize() == monitor.size()
    owner.set_preferences(replace(owner.preferences, inspect=False))
    owner._follow()
    assert monitor.inspection() is None and actor.mode == "idle"
    owner.set_preferences(replace(owner.preferences, inspect=True))
    QApplication.sendEvent(monitor, QEvent(QEvent.Type.Leave))
    assert monitor.inspection() is None
    # Replay from the actual context menu must not resubmit a command to the agent.
    monitor.contextMenuEvent(SimpleNamespace(globalPos=lambda: monitor.mapToGlobal(monitor.rect().center())))
    menu = monitor.findChild(QMenu)
    next(action for action in menu.actions() if action.objectName() == "replayMonitor").trigger()
    menu.close()
    owner._follow()
    _finish(owner.flight)
    owner._follow()
    actor.advance_frame(.22)
    assert actor.agent_effects.frame.kind == "laser"
    owner.set_preferences(replace(owner.preferences, laser=False))
    owner._follow()
    assert not actor.agent_effects.frame
    owner.button.setChecked(False)
    assert monitor.picture is picture and monitor.isVisible() and owner.actor is None


def _move(monitor, point):
    event = QMouseEvent(QEvent.Type.MouseMove, point, monitor.mapToGlobal(point),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(monitor, event)


def test_detail_never_recedes_during_review_flight_or_pixel_inspection(pair, qtbot):
    monitor = pair.monitor
    _ready(pair, qtbot)
    original = pair.view.scale_factor
    _finish(monitor._zoom)
    assert monitor._progress == 1. and not monitor._overview.isActive()  # proposed
    pair.publish(replace(pair.place, phase="applied"))
    pair.projection.refresh()
    assert monitor._overview.isActive()
    monitor.configure(pair.owner.preferences, character=True)
    assert not monitor._overview.isActive()
    monitor.presented()
    assert monitor._overview.isActive()
    _move(monitor, monitor.screen.center())
    assert not monitor._overview.isActive()
    QApplication.sendEvent(monitor, QEvent(QEvent.Type.Leave))
    assert monitor._overview.isActive()
    monitor._overview.timeout.emit()
    assert monitor._zoom.direction() == QAbstractAnimation.Direction.Backward
    monitor._zoom.setCurrentTime(monitor._zoom.duration() // 2)
    assert 0. < monitor._progress < 1.
    _move(monitor, monitor.screen.center())
    assert monitor._zoom.state() == QAbstractAnimation.State.Paused
    QApplication.sendEvent(monitor, QEvent(QEvent.Type.Leave))
    monitor._zoom.setCurrentTime(0)
    assert monitor._progress == 0. and not monitor._overview.isActive()
    assert monitor.screen.adjusted(-.01, -.01, .01, .01).contains(monitor.projection())
    assert monitor.picture.after and pair.view.scale_factor == original
    monitor.replay()
    _finish(monitor._zoom)
    assert monitor._progress == 1. and not monitor._overview.isActive()
    monitor.presented()
    monitor.fold.click()
    assert not monitor._overview.isActive() and monitor.picture is None


def test_same_frame_reuses_pixels_and_reject_clears_them_without_waiting(pair, qtbot):
    monitor = pair.monitor
    first = _ready(pair, qtbot)
    _finish(monitor._zoom)
    pair.publish(replace(pair.place, phase="applied"))
    assert monitor.picture is first
    pair.projection.refresh()
    assert not monitor.picture.proposed and monitor.picture.image is first.image
    assert not monitor._load.isActive() and monitor._progress == 1.
    pair.publish(AgentPlace(kind="capture.read_frame", target=pair.place.target))
    pair.projection.refresh()
    assert monitor.picture.image is first.image and not monitor.picture.after
    _move(monitor, monitor.screen.center())
    assert monitor.inspection() is None  # The source size was not supplied by this step.
    pair.publish(AgentPlace(kind="canvas.create_regions", target=pair.place.target, phase="rejected"))
    assert monitor.isHidden() and monitor.picture is None and not monitor._source._cache


def test_preview_stays_with_the_chosen_agent_through_a_reorder_and_deletion(pair, qtbot):
    monitor, manager, projection = pair.monitor, pair.manager, pair.projection
    picture = _ready(pair, qtbot)
    projection.choose("screph:a")
    second = pair.places.begin_turn("screph:b", continuation=False)
    second(AgentPlace(target=manager.timeline_mapping_service().resolve_placement(3)))
    projection.refresh()
    assert monitor.picture is picture and monitor.line.place.agent_key == "screph:a"
    projection.choose("screph:b")
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[3]
    projection.choose("screph:a")
    _ready(pair, qtbot)
    clip = pair.place.target.clip_id
    manager.reorder_media_clip(clip, 0)
    projection.refresh()
    assert pair.places.locate(pair.place.target) == (1, "")
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[2]
    assert monitor.line.frame == 1
    manager.delete_frame_ranges([(0, 2)], whole_clips=(clip,))
    projection.refresh()
    assert monitor.isHidden() and monitor.picture is None


def test_auto_fold_on_a_small_pane_is_temporary(pair, qtbot):
    monitor = pair.monitor
    _ready(pair, qtbot)
    viewport = pair.area.viewport()
    previous = viewport.size()
    viewport.resize(390, 240)
    assert not monitor.expanded and not pair.owner.preferences.collapsed and not monitor._load.isActive()
    qtbot.mouseClick(monitor, Qt.MouseButton.LeftButton)
    assert monitor.expanded and viewport.rect().contains(monitor.geometry())
    viewport.resize(168, 110)
    assert not monitor.expanded and monitor.isVisible()
    viewport.resize(34, 30)
    assert not monitor.isVisible()
    viewport.resize(previous)
    _ready(pair, qtbot)
    assert not pair.owner.preferences.collapsed


def test_preview_still_has_settings_when_robot_package_is_missing(pair, qtbot, monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr("screen_selector.selector.ui.canvas.companion.robot_icon", Mock(side_effect=ImportError))
    pair.owner.cleanup()
    monitor = AgentMonitor(pair.window, pair.projection)
    owner = CanvasCompanion(pair.window, agent_view=pair.projection, agent=pair.owner.agent, monitor=monitor)
    try:
        assert not owner.button.isCheckable() and owner.button.isEnabled()
        owner.button.click()
        assert not owner.settings.enabled.isEnabled() and owner.settings.other.isEnabled()
        owner.settings.checks["preview"].click()
        assert not monitor.isVisible()
        owner.settings.close()
        owner.button.click()
        owner.settings.checks["preview"].click()
        qtbot.waitUntil(lambda: monitor.picture is not None, timeout=30000)
        assert not monitor._character and owner.actor is None
    finally:
        owner.cleanup()


def test_disabled_and_replaced_work_cannot_publish_old_pixels(pair, qtbot):
    monitor = pair.monitor
    _ready(pair, qtbot)
    previous = monitor.picture.image
    different = pair.manager.timeline_mapping_service().resolve_placement(1)
    # A new step, even with the same recipient, must not inherit the previous frame.
    pair.publish(AgentPlace(kind="capture.read_frame", target=different))
    pair.projection.refresh()
    assert monitor.picture is None
    monitor._receive(2, previous)
    assert monitor.picture is None
    assert _ready(pair, qtbot).image.pixelColor(5, 5).getRgb()[:3] == COLORS[1]
    pair.selector_settings = pair.places._window.settings_manager
    pair.selector_settings.values["ai_agent.action_display_mode"] = "quiet"
    pair.places.apply_settings()
    monitor._receive(1, previous)
    assert monitor.isHidden() and monitor.picture is None
    assert not monitor._source._cache and not monitor.toolTip()


def test_dialog_applies_and_persists_independent_controls(pair, qtbot):
    owner, monitor = pair.owner, pair.monitor
    _ready(pair, qtbot)
    owner.contact._menu()
    next(a for a in owner.button.menu().actions() if a.objectName() == "companionSettings").trigger()
    settings = owner.settings
    assert settings.isVisible() and settings.other.isEnabled() and not settings.motion.isEnabled()
    settings.enabled.click()
    assert settings.motion.isEnabled() and owner.actor
    settings.checks["speak"].click()
    settings.checks["memories"].click()
    assert SelectorLocalStateService().load_companion_conversation() == ("text", True, False)
    owner.contact._menu()
    actions = {action.objectName(): action for action in owner.button.menu().actions()}
    assert actions["companionTalk_speak"].isChecked()
    assert not actions["companionTalk_memories"].isChecked()
    actions["companionTalk_speak"].trigger()
    assert not settings.checks["speak"].isChecked()
    initial = monitor.width()
    settings.preview_size.setCurrentIndex(0)
    assert monitor.width() < initial
    for option in ("camera", "travel", "gestures", "laser", "idle", "spotlight", "detail", "inspect", "beside"):
        settings.checks[option].click()
        assert not getattr(owner.preferences, option)
    assert monitor.isVisible() and not monitor._character and monitor._progress == 0.
    settings.checks["preview"].click()
    assert not monitor.isVisible()
    assert SelectorLocalStateService().load_companion_behavior() == owner.preferences
    settings.defaults.click()
    assert owner.preferences == SelectorLocalStateService().load_companion_behavior() == CompanionPreferences()
    assert SelectorLocalStateService().load_companion_conversation() == ("text", False, True)
    assert settings.checks["camera"].isChecked() and monitor.isVisible()
    owner.button.click()
    assert not settings.enabled.isChecked()
    settings.close()


def test_thumbnail_projection_keeps_the_whole_mark_and_correct_source_aspect():
    image = QImage(768, 432, QImage.Format.Format_RGB32)
    screen = QRectF(4., 21., 200., 100.)
    for x, y in ((0, 0), (1890, 0), (1890, 1050), (0, 1050), (880, 270)):
        region = AgentRegion("r", "Lamp", "rect", ((x, y), (x + 30, y + 30)))
        place = AgentPlace(phase="proposed", source_size=(1920, 1080), regions=(region,))
        picture = MonitorPicture.from_frame(image, place)
        assert picture.detail_scale > 1.
        for progress in (0., .2, .5, .75, 1.):
            bounds = picture.projection(screen, progress)
            assert bounds.width() / bounds.height() == pytest.approx(1920 / 1080)
            scale = bounds.width() / 1920
            projected = QRectF(bounds.left() + x * scale, bounds.top() + y * scale, 30 * scale, 30 * scale)
            assert screen.adjusted(-.01, -.01, .01, .01).contains(projected)
    wrong = MonitorPicture.from_frame(image, replace(place, source_size=(480, 640)))
    assert not wrong.after and wrong.detail_scale == 1.


def test_preferences_validate_each_option_and_default_in_an_empty_store(tmp_path):
    file = str(tmp_path / "layout.json")
    assert SelectorLocalStateService(file).load_companion_behavior() == CompanionPreferences()
    prefs = CompanionPreferences(preview=False, size="large", idle=False)
    SelectorLocalStateService(file).save_companion_behavior(prefs)
    assert SelectorLocalStateService(file).load_companion_behavior() == prefs
    assert not CompanionPreferences.valid({"size": "giant"})
    assert not CompanionPreferences.valid({"laser": "off"})
    assert not CompanionPreferences.valid({"arbitrary": 1})
    assert not CompanionPreferences.valid({"preview": 1})


@pytest.mark.parametrize("bad", [None, "enabled", {"laser": "on"}, {"size": "unknown"}])
def test_invalid_local_preferences_cannot_prevent_selector_startup(tmp_path, bad):
    file = tmp_path / "layout.json"
    file.write_text(json.dumps({"local_state": {"selector": {"canvas": {"companion_behavior": bad}}}}),
                    encoding="utf-8")
    assert SelectorLocalStateService(str(file)).load_companion_behavior() == CompanionPreferences()
