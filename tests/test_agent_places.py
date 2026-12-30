"""What reaches the Selector from an agent, without borrowing the person's playhead."""

from dataclasses import replace
from threading import get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QMainWindow, QScrollArea, QVBoxLayout, QWidget

from ai_agent.chat.frame_read import AgentPlace
from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.store import ConversationStore
from ai_agent.conversations.service import ConversationService
from ai_agent.external.client import ScrephClient
from ai_agent.ui.agent_places import AgentPlaces, observe_agent_turn
from ai_agent.ui.agent_messages import MessageRecipient, agent_messages
from ai_agent.ui.agent_roster import FREE, AgentCommands, AgentFacts, AgentRow, agent_rows
from ai_agent.ui.history_frames import placed_history_frame
from ai_agent.ui.selector_integration import install_selector_agent_places
from ai_agent.ui.workspace import AgentWorkspaceWindow
from screen_selector.capture.domain.temporal_identity import new_timeline_clip_id
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.ui.canvas.workspace.image_history_bar import CanvasImageHistoryBar
from screen_selector.selector.ui.canvas.workspace.pane_widget import CanvasPaneWidget
from screen_selector.selector.ui.canvas.workspace.workspace_widget import CanvasWorkspaceWidget
from tests.agents_stop_test_support import stop
from tests.test_agent_capture_read_frame import COLORS, _binding, _gate_reads, commands, folder_manager, reader
from tests.test_agent_chat_tab import desk
from tests.test_agent_external_session import drain, isolated_external_environment, payload, remote
from ui_common.agents_stop import agents_stop_port


class _Roster(QObject):
    changed = Signal()
    display_mode_changed = Signal()
    rows = ()

    def schedule(self):
        pass

    def saw_answer(self, key):
        self.rows = tuple(replace(row, new_answer=False) if row.key == key else row for row in self.rows)
        self.changed.emit()


class _Selector(QObject):
    timeline_changed = Signal(object)


def test_frame_opens_the_selected_connected_dialogue_in_its_selector(desk, folder_manager, monkeypatch):
    main = desk.main
    main.project_undo_service = ProjectUndoService(project_generation=0, parent=main)
    main.screen_capture_widget = _binding(folder_manager)
    service = ConversationService(desk.chat.store.sessions_root)
    monkeypatch.setattr("ai_agent.ui.agent_roster.conversation_service", lambda: service)
    monkeypatch.setattr(desk.tab, "open_waiting", lambda: pytest.fail("unrelated waiting review"))
    roster = _Roster(main)
    monkeypatch.setattr("ai_agent.ui.agent_places.agent_roster", lambda: roster)
    try:
        code = service.create(session="a" * 32, agent="tester")
        session = service.session_id(code)
        recipient = MessageRecipient(code, "a" * 32, "tester", "Проверка", "", False)
        roster.rows = agent_rows(AgentFacts(connected=(recipient,)), AgentCommands(agent_messages()))
        places = AgentPlaces(main)
        target = folder_manager.timeline_mapping_service().resolve_placement(1)
        places.begin_turn(f"agent:{code}", continuation=False)(AgentPlace(session_id=session, target=target))
        place, = places.places()
        assert places.open_dialogue(place) == (True, "")
        assert desk.chat.conversations.shown == (session, code)
    finally:
        service.close()


@pytest.fixture
def selector(commands, folder_manager, monkeypatch):
    window = _Selector()
    window.settings_manager = commands.settings
    window.project_undo_service = ProjectUndoService(project_generation=0, parent=window)
    window.screen_capture_widget = _binding(folder_manager)
    window.roster = _Roster(window)
    monkeypatch.setattr("ai_agent.ui.agent_places.agent_roster", lambda: window.roster)
    window.agent_places = AgentPlaces(window)
    window.runtime = SimpleNamespace(selector_window=window, action_router=commands.runtime.action_router)
    yield window
    window.agent_places.cancel_snapshot()
    window.deleteLater()


def test_reader_to_selector_strip_and_local_picture(selector, reader, folder_manager, qtbot, monkeypatch, tmp_path):
    """The actual projection and widgets, including the Selector installation hook."""
    monkeypatch.setattr("ai_agent.ui.agent_place_view.agent_roster", lambda: selector.roster)
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    # This window has no Canvas; the review has its own tests.
    monkeypatch.setattr("ai_agent.ui.agent_region_review.AgentRegionReview",
                        lambda _window: SimpleNamespace(fresh=frozenset(), waiting=frozenset()))
    main = QMainWindow()
    qtbot.addWidget(main)
    main.settings_manager = selector.settings_manager
    main.project_undo_service = selector.project_undo_service
    main.screen_capture_widget = selector.screen_capture_widget
    main.setCentralWidget(QWidget())
    layout = QVBoxLayout(main.centralWidget())
    pane = CanvasPaneWidget(pane_id="primary", canvas_view=QLabel("Canvas"), scroll_area=QScrollArea())
    pane.set_navigation_widget(CanvasImageHistoryBar("primary", tuple))
    main.canvas_workspace = CanvasWorkspaceWidget(primary_pane=pane)
    timeline = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"),
                                        frame_source=folder_manager)
    layout.addWidget(main.canvas_workspace, 1)
    layout.addWidget(timeline)
    main.screen_capture_widget.get_timeline_presentation_host = lambda: timeline
    main.screen_capture_widget.timeline_presentation_host_changed = selector.timeline_changed
    main.resize(900, 600)
    main.show()
    timeline.set_frame_count(4)
    timeline.set_current_frame(0)
    timeline.set_visible_range(0, 3)
    selector.roster.rows = (AgentRow("agent:talk", FREE, "Claude Code", "Claude Code", ""),)
    try:
        install_selector_agent_places(main)
        read = reader(main.screen_capture_widget, consent="none")
        runtime = SimpleNamespace(selector_window=main, action_router=selector.runtime.action_router)
        publish = observe_agent_turn(runtime, "test", "talk", continuation=False).publish
        read.dispatcher.frame_read.connect(lambda key, event: publish(event))
        receipt, images = read({"frame_index": 2})
        assert not images and receipt["status"] == "applied"
        view = main.agent_place_view
        qtbot.waitUntil(lambda: bool(view.lines) and view.lines[0].place.phase == "done", timeout=30000)
        mark, = timeline.timeline_canvas.placed_agent_marks()
        assert mark.mark.key == "agent:talk" and mark.mark.frame == 2
        assert "без изображения" in view.lines[0].text
        selector.timeline_changed.emit(None)
        qtbot.waitUntil(lambda: not timeline.timeline_canvas.placed_agent_marks(), timeout=30000)
        assert view.caption.isVisible()
        selector.timeline_changed.emit(timeline)
        qtbot.waitUntil(lambda: bool(timeline.timeline_canvas.placed_agent_marks()), timeout=30000)
        view.caption._fill_menu()
        next(action for action in view.caption.agent_menu.actions()
             if action.objectName() == "agentPlaceDetails").trigger()
        qtbot.waitUntil(lambda: view._frame_window.image_view.image is not None, timeout=30000)
        assert view._frame_window.image_view.image.pixelColor(5, 5).getRgb()[:3] == COLORS[2]
        assert timeline._state.current_frame == 0 and not main.agent_places.places()[0].image_delivered
        main.project_undo_service.reset_for_document(1, initially_clean=True)
        assert not view._frame_window.isVisible()
        qtbot.waitUntil(lambda: not timeline.timeline_canvas.placed_agent_marks(), timeout=30000)
    finally:
        timeline.cleanup()


@pytest.mark.parametrize("execution", ["external", "embedded"])
def test_real_workspace_routes_the_dispatcher_to_its_own_dialogue(
        selector, commands, tmp_path, qtbot, monkeypatch, execution):
    runtime = commands.runtime
    runtime.attach("selector_main_window", selector)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "workspace", mirror_project_history=False)
    if execution == "external":
        store.ensure_session({"surface": "external_agent", "competence": "agent"})
        ConversationStore(store).bind_external("k7m2q9", agent="claude-code", client_session="a" * 32)
    window = AgentWorkspaceWindow(runtime=runtime, context=replace(commands.context, competence="capture"),
        store=store, state_store=AgentWorkspaceStateStore(tmp_path / "state.json"))
    qtbot.addWidget(window)

    def run(request, *, tool_dispatcher, **_):
        tool_dispatcher.invoke("capture.read_frame", {"frame_index": 2})
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Read")

    monkeypatch.setattr(runtime, "run_chat_request", run)
    state = window.start_controlled_task("Inspect frame", execution=execution, mode="manual", artifact_consent=False)
    session = window._chat_execution.external
    try:
        assert state["status"] == "running", state
        if execution == "external":
            qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=60000)
            client = ScrephClient(session.bundle.connection_path)
            result = payload(remote(qtbot, lambda: client.call("capture.read_frame", {"frame_index": 2})))
            assert result["status"] == "applied", result
            qtbot.waitUntil(lambda: any(row.get("metadata", {}).get("history_frame")
                                        for row in store.load_timeline()), timeout=30000)
        else:
            qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=30000)
        place, = selector.agent_places.places()
        assert place.agent_key == ("agent:k7m2q9" if execution == "external" else "screph:" + store.session_id)
        assert place.target.timeline_frame_index == 2 and place.phase == "done"
        assert place.image_delivered is False
    finally:
        window.cancel_controlled_task()
        if session is not None:
            drain(qtbot, session)
        qtbot.waitUntil(lambda: window.controlled_workspace_ready()["drained"], timeout=30000)
        window.close()


def test_two_dialogues_can_observe_different_reads_without_sharing_pixels(selector, reader):
    places, capture = selector.agent_places, selector.screen_capture_widget
    connected = reader(capture)
    embedded = reader(connected=False, consent="none")
    for read, dialogue in ((connected, "talk"), (embedded, "")):
        publish = observe_agent_turn(selector.runtime, "child", dialogue, continuation=False).publish
        read.dispatcher.frame_read.connect(lambda key, event, publish=publish: publish(event))

    payload, images = connected({"frame_index": 3})
    assert images, payload
    receipt = payload["output"]
    assert placed_history_frame(selector.runtime, {**receipt, "timeline_id": "unrelated"}) is None
    _, images = embedded({"frame_index": 0})
    assert not images
    child, peer = places.places()
    assert child.agent_key == "screph:child" and child.image_delivered is False
    assert peer.agent_key == "agent:talk" and peer.image_delivered is True
    assert child.target.timeline_frame_index == 0 and peer.target.timeline_frame_index == 3
    assert placed_history_frame(selector.runtime, receipt) == peer.target.to_dict()
    assert all(not hasattr(p, key) for p in (child, peer) for key in ("image", "arguments", "payload"))

    places.begin_turn(child.agent_key, continuation=True)
    assert places.places() == (child, peer)
    places.begin_turn(child.agent_key, continuation=False)
    assert places.places() == (peer,)
    selector.roster.changed.emit()
    assert not places.places()


def test_slow_peer_finishing_last_keeps_the_other_agents_newer_position(selector, reader, qtbot, monkeypatch):
    places = selector.agent_places
    slow = reader(selector.screen_capture_widget)
    fast = reader(connected=False, consent="none")
    for read, dialogue in ((slow, "peer"), (fast, "")):
        publish = observe_agent_turn(selector.runtime, "own", dialogue, continuation=False).publish
        read.dispatcher.frame_read.connect(lambda key, event, publish=publish: publish(event))
    closed = []
    with monkeypatch.context() as gate:
        entered, release = _gate_reads(gate, closed)
        result = slow.start({"frame_index": 1})
        qtbot.waitUntil(entered.is_set, timeout=60000)
    try:
        fast({"frame_index": 3})
        assert [(p.agent_key, p.phase) for p in places.places()] == [
            ("screph:own", "done"), ("agent:peer", "running")]
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(result), timeout=60000)
    assert [(p.agent_key, p.target.timeline_frame_index, p.phase) for p in places.places()] == [
        ("screph:own", 3, "done"), ("agent:peer", 1, "done")]


def test_old_completion_cannot_replace_a_newer_read_or_reappear_after_project_change(selector):
    places = selector.agent_places
    post = places.begin_turn("screph:a", continuation=False)
    first, second = AgentPlace(), AgentPlace()
    assert first.sequence < second.sequence
    post(first)
    post(second)
    post(first.finished(None, cancelled=True))
    post(second.finished(None, received=False))
    post(second)
    last, = places.places()
    assert last.operation_id == second.operation_id and last.phase == "unknown"
    assert last.image_delivered is None
    manager = selector.screen_capture_widget.controller.model.frame_manager
    running = AgentPlace(target=manager.timeline_mapping_service().resolve_placement(1))
    post(running)
    selector.roster.changed.emit()
    post(running.finished(None, cancelled=True))
    assert not places.places()
    selector.project_undo_service.reset_for_document(1, initially_clean=True)
    post(AgentPlace())
    assert not places.places()


def test_access_quiet_and_stop_invalidate_in_flight_events(selector, stop):
    places = selector.agent_places
    resets = []
    places.reset.connect(lambda: resets.append(True))
    native = places.begin_turn("screph:a", continuation=False)
    external = places.begin_turn("agent:b", continuation=False)
    native(AgentPlace())
    target = selector.screen_capture_widget.controller.model.frame_manager.timeline_mapping_service().resolve_placement(1)
    external(AgentPlace(target=target))
    settings = selector.settings_manager.values
    settings["ai_agent.connected_agents.enabled"] = False
    places.apply_settings()
    rejected = []
    places.open_snapshot(target, lambda image, reason: rejected.append((image, reason)))
    assert rejected[0][0] is None and rejected[0][1]
    settings["ai_agent.connected_agents.enabled"] = True
    places.apply_settings()
    external(AgentPlace())
    assert [p.agent_key for p in places.places()] == ["screph:a"]
    settings["ai_agent.action_display_mode"] = "quiet"
    selector.roster.display_mode_changed.emit()
    assert not places.places() and places.begin_turn("screph:a", continuation=False) is None
    settings["ai_agent.action_display_mode"] = "optimized"
    selector.roster.display_mode_changed.emit()
    native(AgentPlace())
    assert not places.places()
    places.begin_turn("agent:b", continuation=False)(AgentPlace())
    stop.stop()
    agents_stop_port().changed.emit()
    assert not places.places() and len(resets) == 3


def test_snapshot_tracks_the_exact_clip_after_edit_and_never_seeks(selector, folder_manager, qtbot):
    places = selector.agent_places
    source = folder_manager.get_timeline_media_source_specs()[1]
    folder_manager.insert_media_clip(replace(source, clip_id=new_timeline_clip_id()), 2)
    target = folder_manager.timeline_mapping_service().resolve_placement(5)
    places.begin_turn("screph:a", continuation=False)(AgentPlace(target=target))
    changes = []
    places.changed.connect(lambda: changes.append(places.locate(target)))
    folder_manager.reorder_media_clip(target.clip_id, 0)
    assert changes[-1] == (1, "")
    playhead = folder_manager.get_current_frame_number()
    results, moved = [], []
    folder_manager.current_frame_changed.connect(moved.append)
    places.open_snapshot(target, lambda image, reason: results.append((image, reason, get_ident())))
    assert not results
    qtbot.waitUntil(lambda: bool(results), timeout=60000)
    (image, reason, tid), = results
    assert tid == get_ident() and reason == ""
    assert image.pixelColor(5, 5).getRgb()[:3] == COLORS[2]
    assert folder_manager.get_current_frame_number() == playhead and not moved
    assert places._snapshot is None

    folder_manager.delete_frame_ranges([(0, 2)], whole_clips=(target.clip_id,))
    index, reason = places.locate(target)
    assert index is None and reason  # The identical second copy still exists.
    places.open_snapshot(target, lambda image, error: results.append((image, error)))
    assert results[-1] == (None, reason)


@pytest.mark.parametrize("operation", ["replace", "document", "close", "remove"])
def test_snapshot_does_not_publish_stale_pixels(selector, folder_manager, qtbot, monkeypatch, operation):
    places = selector.agent_places
    target = folder_manager.timeline_mapping_service().resolve_placement(2)
    read = places.begin_turn("screph:a", continuation=False)
    read(AgentPlace(target=target))
    closed, results = [], []
    entered, release = _gate_reads(monkeypatch, closed)
    places.open_snapshot(target, lambda image, reason: results.append((image, reason)))
    try:
        qtbot.waitUntil(entered.is_set, timeout=60000)
        if operation == "replace":
            other = folder_manager.timeline_mapping_service().resolve_placement(0)
            read(AgentPlace(target=other))
            places.open_snapshot(other, lambda image, reason: results.append((image, reason)))
        elif operation == "document":
            selector.project_undo_service.reset_for_document(2, initially_clean=True)
        elif operation == "close":
            places.cancel_snapshot()
        else:
            folder_manager.delete_frame_ranges([(1, 3)], whole_clips=(target.clip_id,))
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(closed) and places._snapshot is None, timeout=60000)
    if operation == "replace":
        (image, reason), = results
        assert image.pixelColor(5, 5).getRgb()[:3] == COLORS[0] and not reason
    elif operation == "remove":
        (image, reason), = results
        assert image is None and reason
    else:
        assert results == []
