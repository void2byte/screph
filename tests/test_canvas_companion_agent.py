"""An optional display of the selected agent, independent of navigation and editing."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QWidget

from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from ai_agent.ui.agent_messages import agent_messages
from ai_agent.ui.agent_roster import AgentCommands, AgentFacts, agent_rows
from ai_agent.ui.selector_integration import build_selector_context, ensure_selector_agent_runtime
from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.ui.canvas.companion import CanvasCompanion
from screen_selector.selector.ui.canvas.companion_focus import DOCK_SCALE, WORK_SCALE, work_position
from tests.test_image_edit_agent import _window
from tests.test_agent_places import _Roster
from tests.test_ai_agent_task_lifecycle import window_for


def test_missing_character_keeps_disabled_button_in_toolbar(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("screen_selector.selector.ui.canvas.companion.robot_icon", Mock(side_effect=ImportError))
    window = QWidget()
    qtbot.addWidget(window)
    controls = QWidget(window)
    layout = QHBoxLayout(controls)
    window.top_row = controls
    window.set_status_widget = layout.addWidget
    window.canvas_workspace = SimpleNamespace(controls_widget=controls, primary_pane=lambda: window)
    companion = CanvasCompanion(window)
    assert layout.indexOf(companion.button) == 0
    assert not companion.button.isEnabled()
    companion.cleanup()


def test_flight_stays_clear_of_contour_and_controls(qtbot):
    from screph_character import RobotActor
    from screen_selector.selector.ui.canvas.companion_focus import CompanionFlight

    pane = QWidget()
    qtbot.addWidget(pane)
    pane.resize(900, 600)
    pane.show()
    actor = RobotActor(pane, widget_surfaces=False, base_scale=DOCK_SCALE)
    actor.show()
    actor.timer.stop()
    try:
        actor.place(QPointF(650, 12))
        visible, area = QRectF(0, 24, 900, 576), QRectF(300, 180, 90, 60)
        target = work_position(actor, visible, area, ())
        assert visible.contains(target) and not area.adjusted(-50, -50, 50, 50).contains(target)
        control = QWidget(pane)
        control.setGeometry(QRect(target.toPoint(), pane.size() / 6))
        control.show()
        alternate = work_position(actor, visible, area, (control,), previous=target)
        assert alternate is not None and alternate != target
        assert work_position(actor, visible, area, (), previous=alternate) == alternate
        assert work_position(actor, visible, visible, ()) is None
        assert work_position(actor, visible, area.translated(700, 0), (), previous=target) is None
        bottom = work_position(actor, visible, QRectF(350, 570, 30, 30), ())
        assert bottom is not None and bottom.y() <= visible.bottom() - 52
        flight = CompanionFlight(actor)
        flight.go(target, WORK_SCALE)
        for t in range(0, flight.duration(), 40):
            before = actor.robot.pos()
            flight.setCurrentTime(t)
            assert (actor.robot.pos() - before).manhattanLength() < 14
        flight.setCurrentTime(flight.duration())
        assert (actor.robot.pos() - target).manhattanLength() < .1
        assert abs(actor.robot.scale() - WORK_SCALE / 3) < .001
        assert abs(actor.body.height - 220 * actor.robot.scale()) < .01
    finally:
        actor.stop()


def test_live_flight_moves_only_with_the_frames_of_the_figure(qtbot):
    from screph_character import RobotActor
    from screen_selector.selector.ui.canvas.companion_focus import CompanionFlight

    pane = QWidget()
    qtbot.addWidget(pane)
    pane.resize(900, 600)
    pane.show()
    actor = RobotActor(pane, widget_surfaces=False, base_scale=DOCK_SCALE)
    actor.show()
    try:
        actor.place(QPointF(650, 60))
        flight = CompanionFlight(actor)
        flight.go(QPointF(200, 400), WORK_SCALE)
        position = actor.robot.pos()
        flight.setCurrentTime(900)
        # The animation's own clock runs twice as fast. It must not repaint the overlay.
        assert actor.timer.isActive() and actor.robot.pos() == position
        actor.timer.timeout.emit()
        assert actor.robot.pos() != position and flight.moving
        flight.setCurrentTime(flight.duration())
        assert (actor.robot.pos() - QPointF(200, 400)).manhattanLength() < .1 and not flight.moving
    finally:
        actor.stop()


def test_effect_tracks_only_visible_source_geometry_and_rechecks_after_scroll(qtbot, monkeypatch):
    from PySide6.QtGui import QCursor
    from screph_character import RobotActor
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
    from screen_selector.selector.ui.canvas.companion_target import watch_work

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(900, 590)
    view = QWidget(host)
    view.setGeometry(60, 35, 800, 500)
    view.presentation_id = "source"
    view.image_crop_rect = lambda: None
    view.map_canvas_to_widget = lambda point: point * 1.5
    source = SimpleNamespace(frame_ref="screen@v2:7", width=400, height=300)
    pane = SimpleNamespace(canvas_view=view)
    window = SimpleNamespace(canvas_controller=SimpleNamespace(image_source=source),
                             canvas_map_layer=SimpleNamespace(covers_image=False),
                             canvas_workspace=SimpleNamespace(primary_pane=lambda: pane))
    host.show()
    pointer = host.mapToGlobal(QPoint(750, 450))
    monkeypatch.setattr(QCursor, "pos", lambda: pointer)
    actor = RobotActor(host)
    actor.timer.stop()
    actor.show()
    actor.place(QPointF(90, 300))
    placement = TimelinePlacement("timeline", 1, "clip", 3, SourceFrameRef("screen", "v2", 7))
    source.context = SimpleNamespace(metadata={"capture_timeline_placement": placement.to_dict()})
    region = AgentRegion("a", "Button", "rect", ((90.5, 80), (155, 175)))
    place = AgentPlace(kind="canvas.create_regions", phase="proposed", target=placement,
                       source_size=(400, 300), regions=(region,))
    try:
        watch_work(actor, window, SimpleNamespace(place=place, frame=3), ())
        actor.advance_frame(.2)
        frame = actor.agent_effects.frame
        assert frame.kind == "laser" and frame.board is None
        assert frame.target == QRectF(195.75, 155, 96.75, 142.5)
        view.move(35, 35)
        actor.advance_frame(.05)
        assert actor.agent_effects.frame.target == frame.target.translated(-25, 0)
        source.frame_ref = "screen@v3:7"
        actor.advance_frame(.05)
        assert actor.agent_effects.frame is None
        source.frame_ref = "screen@v2:7"
        actor.advance_frame(.05)
        assert actor.agent_effects.frame is None  # The interrupted laser does not restart.
        view.presentation_id = "mask"
        batch = replace(place, operation_id="batch", regions=(region,) * 14)
        watch_work(actor, window, SimpleNamespace(place=batch, frame=3), ())
        actor.advance_frame(.2)
        remote = actor.agent_effects.frame
        assert remote.label == "Кадр 4 · 6 из 14" and remote.board.contains(remote.target)
        actor.place(QPointF(110, 320))
        view.presentation_id = "source"
        actor.advance_frame(.05)
        assert actor.agent_effects.frame.board == remote.board
        pointer = host.mapToGlobal(remote.board.center().toPoint())
        actor.advance_frame(.05)
        assert actor.agent_effects.frame is None
        pointer = host.mapToGlobal(QPoint(750, 450))
        second = replace(region, id="b", points=((160, 90), (174, 160)))
        findings = replace(place, operation_id="cv", kind="cv.run_current", phase="done",
                           regions=(region, second))
        watch_work(actor, window, SimpleNamespace(place=findings, frame=3), ())
        actor.advance_frame(.15)
        assert actor.agent_effects.frame.target == QRectF(170.75, 155, 125.25, 142.5)
        watch_work(actor, window, SimpleNamespace(place=replace(place, phase="rejected"), frame=3), ())
        assert actor.agent_effects.frame is None
    finally:
        actor.stop()


def test_idle_stays_above_canvas_and_moves_only_within_the_button(qtbot, monkeypatch, tmp_path):
    from PySide6.QtGui import QCursor

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SelectorLocalStateService().save_companion_enabled(True)
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.top_row = QWidget(window)
    window.top_row.setGeometry(0, 0, 900, 24)
    row = QHBoxLayout(window.top_row)
    row.setContentsMargins(0, 0, 0, 0)
    window.set_status_widget = row.addWidget
    controls = QWidget(window)
    QHBoxLayout(controls)
    window.canvas_workspace = SimpleNamespace(controls_widget=controls, primary_pane=lambda: window)
    window.show()
    window.capture_bridge = SimpleNamespace(pending_frame_publication=lambda: None)
    clock = 100.0
    monkeypatch.setattr("screen_selector.selector.ui.canvas.companion.monotonic", lambda: clock)
    companion = CanvasCompanion(window)
    try:
        qtbot.waitUntil(lambda: companion.actor is not None, timeout=10000)
        actor = companion.actor
        start = actor.robot.pos()
        for pointer in (QPoint(120, 580), QPoint(790, 210)):
            monkeypatch.setattr(QCursor, "pos", lambda: pointer)
            companion._follow()
            assert (actor.robot.pos() - start).manhattanLength() < .1
        for _ in range(6):
            clock += 14
            companion._follow()
            flight = companion.flight
            assert flight.moving and flight.duration() >= 1400
            flight.setCurrentTime(flight.duration())
            local = companion.perch.mapFrom(window, actor.robot.pos().toPoint())
            assert companion.perch.rect().contains(local)
            assert actor.robot.pos() != start
            start = actor.robot.pos()
    finally:
        companion.cleanup()


def test_selector_keeps_the_agent_ui_without_the_robot(qtbot, monkeypatch, tmp_path):
    roster = _Roster()
    monkeypatch.setattr("ai_agent.ui.agent_places.agent_roster", lambda: roster)
    monkeypatch.setattr("ai_agent.ui.agent_place_view.agent_roster", lambda: roster)
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.settings_manager.set_setting("ai_agent.enabled", True)
        window.resize(1440, 900)
        with qtbot.waitExposed(window, timeout=30000):
            window.show()
        owner = SimpleNamespace(runtime=ensure_selector_agent_runtime(window), context=build_selector_context(window))
        chat = window_for(owner, tmp_path, qtbot)
        dialogue = chat.live_dialogue()
        roster.rows = agent_rows(AgentFacts(dialogues=(dialogue,), on_screen=frozenset({dialogue.key})),
                                 AgentCommands(agent_messages()))
        key = f"screph:{dialogue.key}"
        companion = window.canvas_companion
        view, places = window.agent_place_view, window.agent_places
        state = SelectorLocalStateService()
        assert not companion.button.isChecked()
        assert companion.button.menu() is companion.contact.menu
        companion.button.click()
        assert companion.actor is not None and state.load_companion_enabled()
        assert companion.perch.parentWidget() is companion.pane.top_row
        assert not companion._away
        capture = window.screen_capture_widget
        pixmap = QPixmap(640, 360)
        pixmap.fill(Qt.GlobalColor.gray)
        assert capture.add_captured_frame(pixmap)
        manager = capture.controller.model.frame_manager
        qtbot.waitUntil(lambda: manager.get_frame_count() == 1, timeout=10000)
        qtbot.waitUntil(lambda: manager.get_frame_storage_state(0)["state"] == "written", timeout=15000)
        placement = manager.timeline_mapping_service().resolve_placement(0)
        place = AgentPlace(kind="canvas.create_regions", phase="proposed", target=placement,
                           source_size=(640, 360), regions=(AgentRegion(
                               "cat", "Cat", "rect", ((90, 80), (155, 175))),))
        places.begin_turn(key, continuation=False)(replace(place, session_id=dialogue.key))
        def on_screen():
            assert view.anchors(), (places.places(), view.lines)
            assert window.capture_bridge.pending_frame_publication() is None
            assert companion.actor is not None and companion.actor.agent_effects.identity

        qtbot.waitUntil(on_screen, timeout=30000)
        assert companion.actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert companion.actor.gaze_target.identity[:2] == (key, place.operation_id)
        assert companion.actor.gaze_target.identity[2] in {"mark", "caption"}
        actor = companion.actor
        assert not companion._away
        actor.advance_frame(.23)
        assert actor.sceneRect().contains(actor.robot.pos())
        assert actor.agent_effects.frame and actor.agent_effects.frame.kind == "laser"
        assert actor.agent_effects.frame.proposed and actor.agent_effects.frame.eyes == actor.robot.eye_positions()
        # A native dialogue takes messages only while open (including docked or compact).
        chat.show()
        qtbot.waitUntil(chat.is_open)
        # Only the actual character in the header accepts the interaction.
        contact = companion.contact
        center = actor.viewport().mapToGlobal(actor.mapFromScene(actor.robot.mapToScene(QPointF())))
        receiver = window.childAt(window.mapFromGlobal(center))
        assert receiver is companion.perch
        qtbot.mouseClick(receiver, Qt.MouseButton.LeftButton, pos=receiver.mapFromGlobal(center))
        assert contact.talk is not None and contact.talk.is_open()
        assert contact.chat.session == dialogue.key and not contact.chat.refusal
        assert contact.talk.field.isEnabled() and not contact.talk.dictation.recording
        contact.talk.field.setPlainText("пока черновик")
        companion._follow()
        assert actor.gaze_target.identity == "person" and manager.current_frame == 0
        contact.talk.close()
        chat.hide()
        assert not chat.isVisible()
        assert not view.caption.show_button.isEnabled()  # this is already the person's frame
        view.caption.show_button.click()
        assert view._frame_window is None
        view.caption._fill_menu()
        next(action for action in view.caption.agent_menu.actions()
             if action.objectName() == "agentPlaceDetails").trigger()
        assert view._frame_window is not None, view.lines
        qtbot.waitUntil(lambda: view._request is None, timeout=30000)
        picture = view._frame_window.image_view
        assert picture.image is not None, picture._empty_text_source
        assert any(a.kind == "region" for a in view.anchors()), (view.lines, picture.region_rects())
        assert companion.actor is actor
        preview = view._frame_window
        companion.button.click()
        assert companion.actor is None and not state.load_companion_enabled()
        assert view.caption.isVisible() and view._frame_window.isVisible()
        assert manager.current_frame == 0
        assert not chat.isVisible()
        preview.dialogue_button.click()
        qtbot.waitUntil(chat.isVisible)
        assert chat.conversations.shown[0] == dialogue.key
        chat.hide()
        companion.button.click()
        assert companion.actor is not None and not companion._active
        places._clear()
        assert not view.anchors() and companion.actor is not None
        companion.button.click()
        assert not companion.button.isChecked()
        # A reviewed seek changes the playhead. Only the return button changes it back.
        pixmap.fill(Qt.GlobalColor.blue)
        assert capture.add_captured_frame(pixmap)
        qtbot.waitUntil(lambda: manager.get_frame_count() == 2, timeout=10000)
        qtbot.waitUntil(lambda: manager.get_frame_storage_state(1)["state"] == "written", timeout=15000)
        capture.controller.go_to_frame(1)
        mapping = manager.timeline_mapping_service()
        places.begin_turn(key, continuation=False)(AgentPlace(
            session_id=dialogue.key, kind="capture.seek_frame", phase="done",
            origin=mapping.resolve_placement(0), target=mapping.resolve_placement(1)))
        view.refresh()
        assert manager.get_current_frame_number() == 1 and view.caption.back_button.isEnabled()
        view.caption.back_button.click()
        assert manager.get_current_frame_number() == 0 and not view.caption.back_button.isEnabled()
        assert view.caption.back_button.toolTip() == "Вы уже на этом кадре."
        chat.close()
    finally:
        window._closing_for_update = True
        window.close()
