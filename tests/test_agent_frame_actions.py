"""Applied playhead moves and reviewed regions at the workspace/Selector boundary."""

from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.ui.agent_places import AgentPlaces, observe_agent_turn
from ai_agent.ui.agent_messages import agent_messages
from ai_agent.ui.agent_roster import FREE, AgentCommands, AgentFacts, AgentRow, agent_rows
from llm.core.contracts import LLMInvokeResponse
from tests.test_agent_capture_timeline_commands import _agent, isolated_capture_settings_runtime, timeline
from tests.test_agent_external_cv_code_chain import _cv_owner
from tests.test_agent_places import _Roster, _Selector
from tests.test_ai_agent_canvas_frames import frame_owner
from tests.test_ai_agent_capture_seek_transition import publish
from tests.test_ai_agent_element_commands import _choice, commands
from tests.test_ai_agent_region_proposals import _regions, provider
from tests.test_ai_agent_task_lifecycle import window_for


@pytest.fixture
def workspace(commands, timeline, tmp_path, qtbot, monkeypatch):
    controller, paths = timeline
    assert controller.source_controller.open_media_sources(paths[2:])
    controller.go_to_frame(0)
    manager = controller.model.frame_manager
    capture = _agent(controller, tmp_path / "capture").action_router.adapters["capture"].capture_widget
    capture.get_current_frame_number = manager.get_current_frame_number
    commands.canvas.main_window_logic.screen_capture_widget = capture
    selector = _Selector()
    selector.settings_manager = commands.settings
    selector.project_undo_service = commands.history
    selector.screen_capture_widget = capture
    selector.roster = _Roster(selector)
    monkeypatch.setattr("ai_agent.ui.agent_places.agent_roster", lambda: selector.roster)
    selector.agent_places = AgentPlaces(selector)
    commands.runtime.attach("capture", capture)
    commands.runtime.attach("selector_main_window", selector)
    window = window_for(commands, tmp_path, qtbot)
    window._place_observer = observe_agent_turn(commands.runtime, window.store.session_id, "", continuation=False)
    assert window._place_observer is not None
    yield window, selector.agent_places, controller
    window.stop_task()
    window.close()
    selector.deleteLater()


def _preview(window, index):
    revision = window.runtime.preview_action(ActionRequest(kind="capture.inspect_timeline")).output_payload["revision"]
    request = ActionRequest(kind="capture.seek_frame", request_id=uuid4().hex,
                            input_payload={"frame_index": index, "expected_revision": revision}, context=window.context)
    preview = window.runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    return replace(request, confirmed=True, preview_token=preview.preview_token)


def _seek(window, index):
    result = window._apply_agreed_action(_preview(window, index), by_person=True)
    assert result.status == ActionStatus.APPLIED, result


def test_return_uses_human_origin_across_continuations_only_once(workspace, monkeypatch):
    window, places, controller = workspace
    manager = controller.model.frame_manager
    request = _preview(window, 1)
    assert not places.places() and manager.current_frame == 0
    assert window._apply_agreed_action(request, by_person=True).status == ActionStatus.APPLIED
    first, = places.places()
    assert first.kind == "capture.seek_frame" and first.phase == "done"
    assert first.target.timeline_frame_index == 1 and first.origin.timeline_frame_index == 0
    assert first.image_delivered is None and places.can_return(first) == (True, "")
    window._place_observer = observe_agent_turn(window.runtime, window.store.session_id, "", continuation=True)
    _seek(window, 2)
    last, = places.places()
    assert not places.can_return(first)[0] and last.origin == first.origin
    assert last.target.timeline_frame_index == manager.current_frame == 2
    with monkeypatch.context() as patch:
        patch.setattr(controller, "has_pending_media_import", lambda: True)
        ok, reason = places.return_to_origin(last)
        assert not ok and reason and manager.current_frame == 2
    assert places.return_to_origin(last)[0] and manager.current_frame == 0
    assert places.places() == (last,)
    assert places.can_return(last) == (False, "Вы уже на этом кадре.")
    assert places.return_to_origin(last) == places.can_return(last)


def test_person_moved_away_and_back_and_same_frame_and_blocked_seek(workspace):
    window, places, controller = workspace
    _seek(window, 1)
    place, = places.places()
    controller.go_to_frame(3)
    controller.go_to_frame(1)
    ok, reason = places.return_to_origin(place)
    assert not ok and reason and controller.model.frame_manager.current_frame == 1
    _seek(window, 2)
    resumed, = places.places()
    assert resumed.origin.timeline_frame_index == 1
    controller.go_to_frame(1)
    assert places.can_return(resumed) == (False, "Вы уже на этом кадре.")
    _seek(window, 1)
    same, = places.places()
    assert same.origin is None and not places.can_return(same)[0]
    request = replace(_preview(window, 2), preview_token="unknown")
    assert window._apply_agreed_action(request, by_person=True).status == ActionStatus.BLOCKED
    assert places.places() == (same,)


@pytest.mark.parametrize("decision", ["applied", "rejected", "cancelled"])
def test_workspace_projects_only_the_reviewed_shapes_of_the_attached_frame(
        workspace, commands, frame_owner, provider, decision, monkeypatch, qtbot):
    window, places, controller = workspace
    manager = controller.model.frame_manager
    publish(commands, manager, 0)
    frame_owner.source = commands.canvas.image_source
    window.views.frame_attachment.capture()
    frame = window.views.frame_attachment.frame
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda _: True)
    choices = iter((_choice("canvas.describe_region_tools", {}),
                    _choice("canvas.create_regions", {"image_id": frame.image_id, "regions": _regions()})))
    provider[0].invoke = lambda call: LLMInvokeResponse(next(choices), "p", "m")
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text("Предложи три рамки")
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=30000)
    assert window._task_state.phase == "awaiting_confirmation", window.store.load_messages(limit=1)
    proposed, = places.places()
    assert proposed.phase == "proposed" and proposed.kind == "canvas.create_regions"
    assert proposed.session_id == window.store.session_id and proposed.source_size == (32, 24)
    assert proposed.target == manager.timeline_mapping_service().resolve_placement(0)
    assert [r.shape for r in proposed.regions] == ["rect", "ellipse", "polygon"]
    assert proposed.regions[1].points == ((3, 0), (6, 3))
    assert proposed.regions[2].points == ((0, 3), (4, 3), (2, 5))
    assert all(r.id and r.name and r.state == "proposed" for r in proposed.regions)
    assert commands.history.stack.count() == 0 and manager.current_frame == 0
    record = next(card.record() for card in window.views.actions_list._cards
                  if card.record().get("action_kind") == "canvas.create_regions")
    monkeypatch.setattr(window, "_resume_after_confirmation", lambda: None)
    if decision == "applied":
        assert window._approve_action_record(record).status == ActionStatus.APPLIED
    elif decision == "rejected":
        window._reject_action_record(record)
    else:
        window.stop_task()
    final, = places.places()
    assert final.operation_id == proposed.operation_id and final.phase == decision
    assert len(final.regions) == (0 if decision == "cancelled" else 3)
    assert all(region.state == decision for region in final.regions)
    assert commands.history.stack.count() == int(decision == "applied") and manager.current_frame == 0


@pytest.mark.parametrize("decision", ["applied", "rejected", "cancelled"])
def test_geometry_review_uses_the_prepared_frame_and_preserves_undo(
        workspace, commands, provider, decision, monkeypatch, qtbot):
    window, places, controller = workspace
    canvas = commands.canvas
    manager = controller.model.frame_manager
    publish(commands, manager, 0)
    element = canvas.elements_cache["2"]
    element.properties["geometry_source_revision"] = canvas.geometry_source_revision_token()
    before = element.geometry_v1
    arguments = {"targets": [{"object_kind": "element", "id": "2"}], "dx": 2, "dy": 3,
                 "expected_revision": commands.service.inspect_objects({})["revision"]}
    choices = iter((_choice("canvas.inspect_objects", {}), _choice("canvas.move_objects", arguments)))
    provider[0].invoke = lambda call: LLMInvokeResponse(next(choices), "p", "m")
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text("Предложи сдвиг второй рамки вправо на 2 и вниз на 3 пикселя")
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=30000)
    assert window._task_state.phase == "awaiting_confirmation", window.store.load_messages(limit=1)
    proposed, = places.places()
    assert proposed.target == manager.timeline_mapping_service().resolve_placement(0)
    assert proposed.phase == "proposed" and proposed.source_size == (32, 24)
    old, = proposed.before_regions
    new, = proposed.regions
    assert old.id == new.id == "element:2" and old.name == new.name == element.name
    assert old.points == ((0, 0), (3, 4)) and old.state == "before"
    assert new.points == ((2, 3), (5, 7)) and new.state == "proposed"
    assert not commands.history.stack.count() and element.geometry_v1 == before
    record = next(card.record() for card in window.views.actions_list._cards
                  if card.record().get("action_kind") == "canvas.move_objects")
    monkeypatch.setattr(window, "_resume_after_confirmation", lambda: None)
    if decision == "applied":
        assert window._approve_action_record(record).status == ActionStatus.APPLIED
    elif decision == "rejected":
        window._reject_action_record(record)
    else:
        window.stop_task()
    final, = places.places()
    assert final.operation_id == proposed.operation_id and final.phase == decision
    if decision == "applied":
        assert final.before_regions == (old,) and final.regions == (replace(new, state="applied"),)
        assert commands.history.stack.count() == 1 and element.geometry_v1.bounds.left == 2
        assert commands.history.undo().ok
    else:
        assert not final.before_regions and not commands.history.stack.count()
    assert canvas.elements_cache["2"].geometry_v1.bounds == before.bounds and manager.current_frame == 0


def _apply_cv(window, kind, **arguments):
    runtime = window.runtime
    if kind in {"cv.select_method", "cv.set_input_scope", "cv.run_current"}:
        snapshot = runtime.apply_action(ActionRequest("cv.inspect_workflow"))
        assert snapshot.status == ActionStatus.APPLIED, snapshot
        arguments["expected_revision"] = snapshot.output_payload["revision"]
    request = ActionRequest(kind, arguments, request_id=uuid4().hex, context=window.context)
    preview = runtime.preview_action(request)
    assert preview.status == ActionStatus.PREVIEW, preview.message
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = window._apply_agreed_action(approved, by_person=True)
    assert result.status == ActionStatus.APPLIED, result
    return result.output_payload


def test_cv_run_has_its_own_frame_method_publication_and_read_only_journal(
        workspace, commands, qtbot, tmp_path):
    window, places, controller = workspace
    cv = _cv_owner(commands, qtbot, tmp_path)
    selector = commands.runtime.selector_window
    selector.cv_panel_widget = cv.panel
    selector.canvas_controller = commands.canvas
    selector.capture_bridge = Mock()
    manager = controller.model.frame_manager
    placement = manager.timeline_mapping_service().resolve_placement(0)
    canvas = commands.canvas
    source = canvas.image_source
    canvas.set_image_source(replace(source, context=replace(source.context, metadata={
        **source.context.metadata, "capture_timeline_placement": placement.to_dict()})))
    try:
        _apply_cv(window, "cv.create_pipeline_draft", steps=["shape_analyze"])
        _apply_cv(window, "cv.select_method", method_key="pipeline_linear")
        _apply_cv(window, "cv.set_input_scope", scope="full_image")
        result = _apply_cv(window, "cv.run_current")
        running, = places.places()
        assert running.run_id == result["job_id"] and running.phase == "running"
        assert running.target == placement and running.method
        qtbot.waitUntil(lambda: not cv.panel.context_ports.jobs.is_running, timeout=30000)
        done, = places.places()
        assert done.phase == "done" and done.run_id == running.run_id and not done.stale, done
        row, reason = places.run_details(done)
        assert not reason and row["recipe"]["steps"][0]["type"] == "shape_analyze"
        assert done.found == row["outputs"]["elements"] > 0
        assert len(done.regions) == done.found and done.source_size == (128, 96)
        assert all(r.state == "found" for r in done.regions)
        assert manager.current_frame == 0
        selector.capture_bridge.show_cv_panel.assert_not_called()
        assert places.open_run(done) == (True, "")
        selector.capture_bridge.show_cv_panel.assert_called_once()
        comparison, reason = places.run_comparison(done)
        assert not reason and comparison["same_source"] and comparison["same_recipe"], (reason, comparison, done)
        assert comparison["recipe"]["steps"] == row["recipe"]["steps"]
        editor = cv.panel.pipeline_editor.linear_editor
        step = editor.committed_spec.steps[0]
        original = step.params["blur"]
        def change_blur(value):
            _apply_cv(window, "cv.patch_pipeline_spec", operations=[
                {"op": "update_step", "step_id": step.id, "params": {"blur": value}}])

        with qtbot.waitSignal(places.comparison_changed, timeout=5000):
            change_blur(original + 2)
        assert places.current(done.agent_key).stale
        comparison, reason = places.run_comparison(done)
        assert not reason and not comparison["same_recipe"] and comparison["same_source"]
        assert comparison["recipe"]["steps"][0]["params"]["blur"] == original + 2
        assert places.run_details(done)[0] == row and not places.open_run(done)[0]
        assert not cv.panel.context_ports.jobs.is_running and manager.current_frame == 0
        with qtbot.waitSignal(places.comparison_changed, timeout=5000):
            change_blur(original)
        assert not places.current(done.agent_key).stale
        assert places.run_comparison(done)[0]["same_recipe"]
        assert not places.open_run(done)[0]  # Restoring a value does not publish an old result.
        other = _apply_cv(window, "cv.run_current")
        qtbot.waitUntil(lambda: not cv.panel.context_ports.jobs.is_running, timeout=30000)
        assert places.places()[0].run_id == other["job_id"] != done.run_id
        assert not places.open_run(done)[0] and places.run_details(done)[0] == row
        selector.capture_bridge.show_cv_panel.assert_called_once()
        places.begin_turn(done.agent_key, continuation=False)
        assert not places.places() and places.run_details(done) == (row, "")
        assert places.run_comparison(done)[0]["same_recipe"]
        assert places.run_details(replace(done, run_id="evicted")) == (
            None, "Параметры этого запуска больше не хранятся.")
        places._clear()
        assert places.run_details(done)[0] is None
        assert places.run_comparison(done)[0] is None
    finally:
        cv.panel.close()


def test_cv_method_comparison_tracks_edits_input_identity_and_selection(workspace, commands, qtbot, tmp_path):
    window, places, _ = workspace
    cv = _cv_owner(commands, qtbot, tmp_path)
    panel = cv.panel
    selector = commands.runtime.selector_window
    selector.cv_panel_widget = panel
    selector.canvas_controller = commands.canvas
    try:
        _apply_cv(window, "cv.select_method", method_key="Shape-Analyze")
        _apply_cv(window, "cv.set_input_scope", scope="full_image")
        _apply_cv(window, "cv.run_current")
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=30000)
        done, = places.places()
        comparison, reason = places.run_comparison(done)
        assert not reason and comparison["same_recipe"] and comparison["same_source"], (reason, comparison, done)
        original = comparison["recipe"]["params"]["blur"]
        with qtbot.waitSignal(places.comparison_changed, timeout=5000):
            panel.method_params_editor._on_param_changed("blur", original + 2)
        assert places.current(done.agent_key).stale
        comparison, reason = places.run_comparison(done)
        assert not reason and not comparison["same_recipe"] and comparison["same_source"]
        assert places.run_details(done)[0]["recipe"]["params"]["blur"] == original
        assert comparison["recipe"]["params"]["blur"] == original + 2
        with qtbot.waitSignal(places.comparison_changed, timeout=5000):
            panel.method_params_editor._on_param_changed("blur", original)
        assert not places.current(done.agent_key).stale
        token = panel.current_selection_context_token()
        panel.current_selection_context_token = lambda: replace(token, element_id="different")
        comparison, reason = places.run_comparison(done)
        assert comparison is None and "другой элемент" in reason
        assert not places.current(done.agent_key).stale
        panel.current_selection_context_token = lambda: replace(token, geometry_revision=token.geometry_revision + 1)
        with qtbot.waitSignal(places.comparison_changed, timeout=5000):
            panel.automatic_compute.invalidate()
        comparison, reason = places.run_comparison(done)
        assert not reason and comparison["same_recipe"] and not comparison["same_source"]
        assert places.current(done.agent_key).stale and not panel.context_ports.jobs.is_running
    finally:
        panel.close()


def test_cv_graph_compares_nodes_by_id_and_ignores_layout(workspace, commands, qtbot, tmp_path):
    window, places, _ = workspace
    cv = _cv_owner(commands, qtbot, tmp_path)
    selector = commands.runtime.selector_window
    selector.cv_panel_widget = cv.panel
    selector.canvas_controller = commands.canvas
    try:
        _apply_cv(window, "cv.create_graph_draft", nodes=["source_image", "canny", "result_output"])
        _apply_cv(window, "cv.select_method", method_key="pipeline_graph")
        _apply_cv(window, "cv.set_input_scope", scope="full_image")
        _apply_cv(window, "cv.run_current")
        qtbot.waitUntil(lambda: not cv.panel.context_ports.jobs.is_running, timeout=30000)
        done, = places.places()
        comparison, reason = places.run_comparison(done)
        assert not reason and comparison["same_recipe"] and comparison["same_source"], (reason, comparison, done)
        node = next(n for n in comparison["recipe"]["nodes"] if n["node_type"] == "canny")
        _apply_cv(window, "cv.patch_graph_spec", operations=[
            {"op": "move_node", "node_id": node["id"], "position": [100, 450]}])
        assert places.run_comparison(done)[0]["same_recipe"]
        with qtbot.waitSignal(places.comparison_changed, timeout=6000):
            _apply_cv(window, "cv.patch_graph_spec", operations=[
                {"op": "update_node", "node_id": node["id"], "params": {"threshold1": 37}}])
        comparison, reason = places.run_comparison(done)
        assert not reason and not comparison["same_recipe"] and comparison["same_source"]
        current = next(n for n in comparison["recipe"]["nodes"] if n["id"] == node["id"])
        assert current["params"]["threshold1"] == 37 and current["params"] != node["params"]
        assert not cv.panel.context_ports.jobs.is_running
    finally:
        cv.panel.close()


def _pixels(places, place, qtbot):
    results = []
    places.open_pixels(place, lambda data, reason: results.append((data, reason)))
    qtbot.waitUntil(lambda: len(results) == 1, timeout=8000)
    (data, reason), = results
    assert data is not None and not reason, reason
    return data


def test_mask_only_after_publication_compares_consecutive_results_and_resets(
        workspace, commands, qtbot, tmp_path):
    window, places, _ = workspace
    cv = _cv_owner(commands, qtbot, tmp_path)
    selector = commands.runtime.selector_window
    selector.cv_panel_widget = cv.panel
    selector.canvas_controller = commands.canvas

    def run():
        _apply_cv(window, "cv.run_current")
        started, = places.places()
        assert not started.pixel_kind
        qtbot.waitUntil(lambda: not cv.panel.context_ports.jobs.is_running, timeout=30000)
        done, = places.places()
        assert done.phase == "done" and done.pixel_kind == "mask", (done, places.run_details(done))
        return done

    try:
        _apply_cv(window, "cv.create_pipeline_draft", steps=["adaptive_threshold"])
        _apply_cv(window, "cv.select_method", method_key="pipeline_linear")
        _apply_cv(window, "cv.set_input_scope", scope="full_image")
        first = run()
        data = _pixels(places, first, qtbot)
        assert data.before is None and data.difference is None and data.changed is None and data.reason
        assert data.offset == (0, 0) and data.after.width() == 128
        second = run()
        assert not places.can_open_pixels(first)[0]
        data = _pixels(places, second, qtbot)
        assert data.before_method == first.method and data.before == data.after
        assert data.changed == data.added == data.removed == 0
        assert data.difference.size() == data.after.size() and data.difference.pixelColor(0, 0).alpha() == 0
        places._clear()
        assert not places.can_open_pixels(second)[0]
    finally:
        cv.panel.close()


def test_image_step_reads_only_its_draft_pixels_and_releases_on_manual_change(workspace, commands, qtbot):
    from screen_selector.selector.application.image_edit_controller import ImageEditController

    window, places, controller = workspace
    manager = controller.model.frame_manager
    publish(commands, manager, 0)
    selector = window.runtime.selector_window
    selector.canvas_controller = commands.canvas
    editor = ImageEditController(canvas_controller=commands.canvas, parent=selector)
    selector.image_edit_controller = editor

    def step(kind, **params):
        request = ActionRequest("image_edit.apply_operation", {
            "expected_revision": editor.draft_revision(), "operation": {"kind": kind, **params},
        }, request_id=uuid4().hex, context=window.context)
        preview = window.runtime.preview_action(request)
        assert preview.status == ActionStatus.PREVIEW, preview
        approved = replace(request, confirmed=True, preview_token=preview.preview_token)
        result = window._apply_agreed_action(approved, by_person=True)
        assert result.status == ActionStatus.APPLIED, result
        place, = places.places()
        assert place.operation_id == request.request_id and place.target.timeline_frame_index == 0
        assert place.pixel_kind == "draft" and place.source_size == (32, 24)
        return place

    rect = {"x": 4, "y": 2, "w": 5, "h": 3}
    first = step("fill_rect", rect=rect, color=[255, 0, 0, 90])
    data = _pixels(places, first, qtbot)
    assert data.changed == 15 and data.added is None and data.removed is None
    assert data.before.pixelColor(4, 2).getRgb() == (255, 0, 0, 255)
    assert data.after.pixelColor(4, 2).getRgb() == (255, 0, 0, 90)
    assert data.difference.pixelColor(4, 2).alpha() and not data.difference.pixelColor(3, 2).alpha()
    same = step("fill_rect", rect=rect, color=[255, 0, 0, 90])
    assert _pixels(places, same, qtbot).changed == 0
    assert not places.can_open_pixels(first)[0]
    crop = step("crop", rect=rect)
    data = _pixels(places, crop, qtbot)
    assert data.before.width() == 32 and data.after.width() == 5
    assert data.difference is None and data.changed is None and data.offset is None and data.reason
    last = step("invert")
    data = _pixels(places, last, qtbot)
    assert data.offset == (4, 2) and data.changed == 15
    with qtbot.waitSignal(places.pixels_changed):
        editor.cancel()
    assert not places.can_open_pixels(last)[0]
    assert manager.current_frame == 0 and not commands.history.stack.count()
    assert commands.canvas.image_source.image.pixelColor(4, 2).getRgb() == (255, 0, 0, 255)


def test_open_only_the_dialogue_for_this_place(workspace, qtbot):
    window, places, _ = workspace
    _seek(window, 1)
    place, = places.places()
    dialogue = window.live_dialogue()
    facts = AgentFacts(dialogues=(dialogue,), on_screen=frozenset({dialogue.key}))
    window.runtime.selector_window.roster.rows = (
        AgentRow("agent:other", FREE, "Test", "Test", "", open=lambda _: pytest.fail("wrong dialogue")),
        *agent_rows(facts, AgentCommands(agent_messages())),
    )
    assert not window.isVisible()
    assert places.open_dialogue(place) == (True, "")
    qtbot.waitUntil(window.isVisible)
    assert window.conversations.shown[0] == place.session_id
    window.hide()
    places._clear()
    assert not places.open_dialogue(place)[0] and not window.isVisible()
