"""The real Selector owner, history and queued worker boundary; no provider calls."""

from dataclasses import replace
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QThread

from ai_agent import AIAgentRuntime
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.llm_handoff import build_llm_handoff_payload
from ai_agent.chat.tool_agent import run_tool_agent
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMUsage
from screen_selector.selector.application.element_commands import ElementCommandError, ElementCommandService
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager


@pytest.fixture
def commands(qtbot, tmp_path):
    canvas, view, large, feature = _make_controller()
    qtbot.addWidget(view)
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    for identity, width, height in (("2", 3, 4), ("3", 6, 8), ("4", 8, 8)):
        element = ScreenElement(0, 0, width, height, id=identity, name=f"Frame {identity}")
        canvas.graph_manager.add_element(element)
    settings = _FakeSettingsManager({"ai_agent.enabled": True})
    runtime = AIAgentRuntime(
        settings_manager=settings,
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl", sessions_root=tmp_path / "sessions",
                                        mirror_project_history=False),
    )
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(source="selector", competence="canvas", subject_type="element", subject_id=large.id)
    request = AgentChatRequest("turn-1", "session-1", "Удали рамки с диагональю меньше 10 пикселей",
                                   invocation_context={"surface": "selector", "competence": "canvas"})
    return SimpleNamespace(canvas=canvas, history=history, runtime=runtime, context=context, request=request,
                           service=runtime.action_router.adapters["selector_commands"].commands, settings=settings)


def _small_query(owner):
    return owner.query({"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})


def _choice(tool, arguments):
    return json.dumps({"type": "tool", "tool": tool, "arguments": json.dumps(arguments), "answer": ""})


@pytest.mark.parametrize("task_length", [0, 50_000])
def test_tool_search_can_finish_with_a_schema_valid_answer(commands, task_length):
    from jsonschema import ValidationError, validate

    request = replace(commands.request, text="Контекст. " * (task_length // 10) + "Сколько обычных рамок на Canvas? Ответь числом.")
    session = commands.runtime.create_tool_session(request, commands.context)
    calls = []

    def invoke(call):
        calls.append(call)
        assert json.loads(call.user_prompt)["task_context"]["task"] == request.text
        schema = call.response_format["json_schema"]["schema"]
        if len(calls) == 1:
            text = _choice("canvas.query_elements", {})
        else:
            output = json.loads(call.user_prompt)["tool_conversation"][-1]["result"]["output"]
            assert output["total_count"] == 4
            choice = {"type": "answer", "tool": "", "arguments": "{}", "answer": "4"}
            # A schema-valid response must not invite the empty-JSON failure
            # observed when a real provider completed a read-only tool loop.
            with pytest.raises(ValidationError):
                validate({**choice, "arguments": ""}, schema)
            text = json.dumps(choice)
        validate(json.loads(text), schema)
        return LLMInvokeResponse(text, "profile", "model")

    result = run_tool_agent(request, llm_runtime=SimpleNamespace(invoke=invoke),
                            invoke_request=LLMInvokeRequest("profile", "agent", "", ""),
                            handoff=build_llm_handoff_payload(request), dispatcher=session, progress=lambda _: None)
    assert result.status == "completed" and result.answer == "4"
    assert len(calls) == 2 and not result.proposed_actions
    assert commands.history.stack.count() == 0


def test_tool_payload_preserves_selected_history_and_owner_paged_query(commands):

    for element in commands.canvas.elements_cache.values():
        element.name = "Long project name " * 800
    request = replace(commands.request, recent_messages=tuple({"text": "old chat " * 200} for _ in range(30)))
    session = commands.runtime.create_tool_session(request, commands.context)
    calls = []

    def invoke(call):
        calls.append(call)
        payload = json.loads(call.user_prompt)
        assert payload["task_context"]["task"] == request.text
        assert payload["task_context"]["recent_messages"] == list(request.recent_messages)
        if len(calls) == 1:
            text = _choice("canvas.query_elements", {})
        else:
            output = payload["tool_conversation"][-1]["result"]["output"]
            assert output["total_count"] == 4 and output["truncated"] is False
            assert output["displayed_count"] == len(output["elements"]) == 4
            assert all(row["name"] == "Long project name " * 800 for row in output["elements"])
            text = _choice("canvas.delete_elements", {"query_ref": output["query_ref"]})
        return LLMInvokeResponse(text, "profile", "model")

    kwargs = dict(llm_runtime=SimpleNamespace(invoke=invoke),
                  invoke_request=LLMInvokeRequest("profile", "agent", "", ""),
                  dispatcher=session, progress=lambda _: None)
    result = run_tool_agent(request, handoff=build_llm_handoff_payload(request), **kwargs)
    assert len(calls) == 2
    assert len(result.proposed_actions[0]["preview_payload"]["element_ids"]) == 4
    assert commands.history.stack.count() == 0


def test_free_task_search_prepare_confirm_delete_and_undo(commands):
    state = commands
    session = state.runtime.create_tool_session(state.request, state.context)
    calls = []

    def invoke(request):
        calls.append(request)
        if len(calls) == 1:
            text = _choice("canvas.query_elements", {"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})
        else:
            output = json.loads(request.user_prompt)["tool_conversation"][-1]["result"]["output"]
            assert output["total_count"] == 1
            assert output["elements"][0]["diagonal"] == 5
            text = _choice("canvas.delete_elements", {"query_ref": output["query_ref"]})
        return LLMInvokeResponse(text, "shared-profile", "test-model", usage=LLMUsage(total_tokens=3))

    result = run_tool_agent(state.request, llm_runtime=SimpleNamespace(invoke=invoke),
                            invoke_request=LLMInvokeRequest("shared-profile", "agent", "", ""),
                            handoff=build_llm_handoff_payload(state.request), dispatcher=session, progress=lambda _: None)
    assert len(calls) == 2
    assert result.diagnostics["code"] == "agent.tool_action_prepared"
    assert result.usage["total_tokens"] == 6
    assert state.history.stack.count() == 0
    proposal = result.proposed_actions[0]
    assert proposal["preview_payload"]["element_ids"] == ["2"]
    apply = ActionRequest(proposal["kind"], proposal["input_payload"], state.context,
                          preview_token=proposal["preview_token"])
    assert state.runtime.apply_action(apply).status == ActionStatus.BLOCKED
    # Changing current selection cannot redirect the bound query.
    state.canvas.set_selection_set(element_ids=["4"], reason="test")
    proposal["preview_payload"]["element_ids"].append("4")
    applied = state.runtime.apply_action(replace(apply, confirmed=True))
    assert applied.status == ActionStatus.APPLIED
    assert set(state.canvas.elements_cache) == {"1", "3", "4"}
    assert state.history.stack.count() == 1
    assert state.runtime.apply_action(replace(apply, confirmed=True)).status == ActionStatus.BLOCKED
    assert state.history.undo().ok
    assert set(state.canvas.elements_cache) == {"1", "2", "3", "4"}
    assert state.history.redo().ok
    assert "2" not in state.canvas.elements_cache


@pytest.mark.parametrize("change", ["geometry", "source", "replacement", "lock"])
def test_review_rejects_stale_project_and_consumes_token(commands, change):
    query = _small_query(commands.service)
    token, _ = commands.service.prepare(query["query_ref"], "delete", {})
    if change == "geometry":
        commands.canvas.elements_cache["2"].name = "changed"
    elif change == "source":
        commands.canvas._source_revision += 1
    elif change == "replacement":
        from copy import deepcopy
        commands.canvas.elements_cache["2"] = deepcopy(commands.canvas.elements_cache["2"])
    else:
        commands.canvas.locked_canvas_objects.add((SelectionSubject.element("2").kind, "2"))
    with pytest.raises(ElementCommandError, match="changed"):
        commands.service.apply(token, query["query_ref"], "delete", {})
    with pytest.raises(ElementCommandError, match="new preview"):
        commands.service.apply(token, query["query_ref"], "delete", {})
    assert commands.history.stack.count() == 0


def test_complete_query_survives_display_truncation_and_locked_set_is_all_or_nothing(commands):
    commands.service.DISPLAY_LIMIT = 1
    query = commands.service.query({})
    assert query["total_count"] == 4 and len(query["elements"]) == 1 and query["truncated"]
    token, preview = commands.service.prepare(query["query_ref"], "delete", {})
    assert len(preview["element_ids"]) == 4
    commands.canvas.locked_canvas_objects.add((SelectionSubject.element("3").kind, "3"))
    query = commands.service.query({})
    with pytest.raises(ElementCommandError, match="locked"):
        commands.service.prepare(query["query_ref"], "delete", {})
    assert len(commands.canvas.elements_cache) == 4
    assert commands.history.stack.count() == 0


def test_query_pages_read_complete_large_result_without_mutating_canvas(commands):
    for index in range(56):
        element = ScreenElement(
            0,
            0,
            10,
            10,
            id=f"bulk-{index}",
            name=f"Bulk frame {index}",
        )
        commands.canvas.graph_manager.add_element(element)
    selected_before = tuple(item.id for item in commands.canvas.selection_set)
    history_before = commands.history.stack.count()
    session = commands.runtime.create_tool_session(commands.request, commands.context)

    first = session.invoke("canvas.query_elements", {})
    assert first.payload["status"] == "applied"
    first_page = first.payload["output"]
    assert first_page["total_count"] == 60
    assert len(first_page["elements"]) == 50
    assert first_page["next_offset"] == 50

    second = session.invoke(
        "canvas.read_query_page",
        {"query_ref": first_page["query_ref"], "offset": first_page["next_offset"]},
    )
    assert second.payload["status"] == "applied"
    second_page = second.payload["output"]
    assert second_page["offset"] == 50
    assert len(second_page["elements"]) == 10
    assert second_page["next_offset"] is None
    assert {
        row["id"] for row in (*first_page["elements"], *second_page["elements"])
    } == set(commands.canvas.elements_cache)
    assert tuple(item.id for item in commands.canvas.selection_set) == selected_before
    assert commands.history.stack.count() == history_before == 0

    with pytest.raises(ElementCommandError, match="offset"):
        commands.service.read_query_page(first_page["query_ref"], -1)


def test_query_page_rejects_query_ref_from_another_turn(commands):
    first_session = commands.runtime.create_tool_session(commands.request, commands.context)
    first = first_session.invoke("canvas.query_elements", {})
    query_ref = first.payload["output"]["query_ref"]
    second_session = commands.runtime.create_tool_session(commands.request, commands.context)

    blocked = second_session.invoke(
        "canvas.read_query_page", {"query_ref": query_ref, "offset": 0}
    )
    assert blocked.payload["status"] == "blocked"
    assert blocked.payload["error_code"] == "agent.query_not_from_this_turn"


@pytest.mark.parametrize(("change", "code"), [
    ("source", "agent.canvas.turn_stale"),
    ("history", "agent.canvas.turn_stale"),
    # A read compares the project identity; the query's own exact revision
    # still refuses content changed outside the history.
    ("name", "agent.canvas.stale_query"),
])
def test_query_page_rejects_stale_turn_after_name_or_source_change(commands, change, code):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    first = session.invoke("canvas.query_elements", {})
    query_ref = first.payload["output"]["query_ref"]
    if change == "name":
        commands.canvas.elements_cache["2"].name = "Changed while reading pages"
    elif change == "history":
        commands.history._project_generation += 1
    else:
        commands.canvas._source_revision += 1

    blocked = session.invoke(
        "canvas.read_query_page", {"query_ref": query_ref, "offset": 0}
    )
    assert blocked.payload["status"] == "blocked"
    assert blocked.payload["error_code"] == code


def test_canvas_inventory_projects_typed_objects_without_payload_data(commands):
    edge = Edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.feature("feat_1"),
        id="edge_element_feature",
        edge_type=EdgeType.ASSOCIATION,
        properties={"artifact_path": "C:/private/should-not-leak.json"},
    )
    commands.canvas.edges_map[edge.id] = edge
    commands.canvas.hidden_feature_ids.add("feat_1")
    commands.canvas.hidden_edge_ids.add(edge.id)
    commands.canvas.locked_canvas_objects.update({
        (SelectionSubject.element("1").kind, "1"),
        (SelectionSubject.feature("feat_1").kind, "feat_1"),
        (SelectionSubject.edge(edge.id).kind, edge.id),
    })
    history_before = commands.history.stack.count()
    session = commands.runtime.create_tool_session(commands.request, commands.context)

    result = session.invoke("canvas.inspect_objects", {})
    assert result.payload["status"] == "applied"
    output = result.payload["output"]
    assert output["counts"] == {"element": 4, "feature": 1, "edge": 1}
    rows = {(row["object_kind"], row["id"]): row for row in output["objects"]}
    element, feature, relation = rows[("element", "1")], rows[("feature", "feat_1")], rows[("edge", edge.id)]
    assert element["visible"] is True and element["locked"] is True
    assert feature["visible"] is False and feature["locked"] is True
    assert feature["geometry"]["bbox"] == {"x": 60, "y": 60, "w": 20, "h": 20}
    assert relation["visible"] is False and relation["locked"] is True
    assert relation["source"] == {"kind": "element", "id": "1"}
    assert relation["target"] == {"kind": "feature", "id": "feat_1"}
    assert all(
        not any(key in row for key in ("pixels", "properties", "path", "artifact_path"))
        for row in output["objects"]
    )
    assert "should-not-leak" not in json.dumps(output)
    assert commands.history.stack.count() == history_before == 0


def test_canvas_inventory_pages_require_revision_and_hidden_state_is_stale(commands):
    for index in range(51):
        commands.canvas.graph_manager.add_element(
            ScreenElement(0, 0, 10, 10, id=f"inventory-{index}", name=f"Inventory {index}")
        )
    first = commands.service.inspect_objects({})
    assert first["total_count"] == 56
    assert len(first["objects"]) == 50
    assert first["next_offset"] == 50
    with pytest.raises(ElementCommandError, match="require"):
        commands.service.inspect_objects({"offset": 50})
    second = commands.service.inspect_objects({
        "offset": first["next_offset"], "expected_revision": first["revision"]
    })
    assert second["offset"] == 50
    assert second["displayed_count"] == 6
    assert second["next_offset"] is None

    commands.canvas.hidden_feature_ids.add("feat_1")
    commands.canvas.hidden_edge_ids.add("missing-edge")
    with pytest.raises(ElementCommandError, match="changed"):
        commands.service.inspect_objects({
            "offset": first["next_offset"], "expected_revision": first["revision"]
        })
    assert commands.history.stack.count() == 0


@pytest.mark.parametrize("key", ["ai_agent.enabled", "ai_agent.competencies.canvas.enabled"])
def test_disabling_assistant_before_confirmation_revokes_prepared_action(commands, key):
    query = _small_query(commands.service)
    token, _ = commands.service.prepare(query["query_ref"], "delete", {})
    request = ActionRequest("canvas.delete_elements", {"query_ref": query["query_ref"]},
                            commands.context, preview_token=token, confirmed=True)
    commands.settings.values[key] = False
    blocked = commands.runtime.apply_action(request)
    assert blocked.status == ActionStatus.BLOCKED
    assert blocked.error_code in {"agent.disabled", "agent.competence_disabled"}
    commands.settings.values[key] = True
    assert commands.runtime.apply_action(request).error_code == "agent.canvas.preview_expired"
    assert commands.history.stack.count() == 0


@pytest.mark.parametrize("operation,arguments,created_count", [("grid", {"rows": 2, "columns": 3}, 6),
                                                             ("area", {"padding": 5}, 1)])
def test_create_areas_has_one_undo_entry(commands, operation, arguments, created_count):
    query = commands.service.query({"element_ids": ["1"]})
    token, preview = commands.service.prepare(query["query_ref"], operation, arguments)
    # Public preview edits must not rewrite the private plan.
    preview["arguments"].clear()
    result = commands.service.apply(token, query["query_ref"], operation, arguments)
    assert len(result["created_ids"]) == created_count
    assert len(commands.canvas.elements_cache) == 4 + created_count
    assert commands.history.stack.count() == 1
    assert commands.history.undo().ok
    assert set(commands.canvas.elements_cache) == {"1", "2", "3", "4"}


def test_partial_owner_failure_rolls_back_without_retry(commands, monkeypatch):
    query = commands.service.query({"element_ids": ["2", "3"]})
    token, _ = commands.service.prepare(query["query_ref"], "delete", {})
    original = commands.canvas._remove_element_without_history
    def fail_second(identity):
        if identity == "3":
            raise RuntimeError("injected failure")
        original(identity)
    monkeypatch.setattr(commands.canvas, "_remove_element_without_history", fail_second)
    with pytest.raises(RuntimeError, match="injected failure"):
        commands.service.apply(token, query["query_ref"], "delete", {})
    assert set(commands.canvas.elements_cache) == {"1", "2", "3", "4"}
    assert commands.history.stack.count() == 0
    with pytest.raises(ElementCommandError):
        commands.service.apply(token, query["query_ref"], "delete", {})


@pytest.mark.parametrize("operation,arguments,attribute,expected", [
    ("rename", {"mode": "prefix", "text": "Button "}, "name", "Button Frame 2"),
    ("visibility", {"visible": False}, "hidden", {"2"}),
    ("lock", {"locked": True}, "locked", True),
])
def test_bulk_changes_use_project_history(commands, operation, arguments, attribute, expected):
    query = _small_query(commands.service)
    token, _ = commands.service.prepare(query["query_ref"], operation, arguments)
    commands.service.apply(token, query["query_ref"], operation, arguments)
    actual = (commands.canvas.elements_cache["2"].name if attribute == "name" else
              commands.canvas.hidden_element_ids if attribute == "hidden" else
              bool(commands.canvas.locked_canvas_objects))
    assert actual == expected
    assert commands.history.stack.count() == 1
    assert commands.history.undo().ok
    assert commands.canvas.elements_cache["2"].name == "Frame 2"
    assert not commands.canvas.hidden_element_ids and not commands.canvas.locked_canvas_objects


def test_router_validates_schema_and_rejects_foreign_query_refs(commands):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    result = session.invoke("canvas.query_elements", {"conditions": [{"metric": "diagonal", "operator": "lt", "value": True}]})
    assert result.payload["error_code"] == "agent.invalid_tool_arguments"
    result = session.invoke("canvas.query_elements", {"include_pixels": True})
    assert result.payload["error_code"] == "agent.invalid_tool_arguments"
    result = session.invoke("canvas.delete_elements", {"query_ref": "a" * 32})
    assert result.payload["error_code"] == "agent.query_not_from_this_turn"
    restricted = replace(commands.request, invocation_context={"policy_gates": {"enforce_allowed_actions": True}})
    assert commands.runtime.create_tool_session(restricted, commands.context) is None


def test_same_canvas_reattachment_preserves_review_and_cancel_discards_it(commands):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    query = session.invoke("canvas.query_elements", {})
    prepared = session.invoke("canvas.delete_elements", {"query_ref": query.payload["output"]["query_ref"]})
    owner = commands.runtime.action_router.adapters["selector_commands"]
    commands.runtime.attach("selector_canvas", commands.canvas)
    assert commands.runtime.action_router.adapters["selector_commands"] is owner
    session.cancel()
    action = prepared.proposed_actions[0]
    result = commands.runtime.apply_action(ActionRequest(action["kind"], action["input_payload"], confirmed=True,
                                                         preview_token=action["preview_token"]))
    assert result.status == ActionStatus.BLOCKED
    assert commands.history.stack.count() == 0


def test_tool_dispatch_executes_on_gui_and_cancelled_queue_never_runs(commands, qtbot, monkeypatch):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    dispatcher = AgentToolDispatcher(session)
    observed = []
    original = session.invoke
    def invoke(kind, args):
        observed.append(QThread.currentThread())
        return original(kind, args)
    monkeypatch.setattr(session, "invoke", invoke)
    results = []
    thread = Thread(target=lambda: results.append(dispatcher.invoke("canvas.query_elements", {})))
    thread.start()
    qtbot.waitUntil(lambda: not thread.is_alive())
    thread.join()
    assert observed == [dispatcher.thread()]
    assert results[0].payload["status"] == "applied"
    errors = []
    def call_cancelled():
        try:
            dispatcher.invoke("canvas.query_elements", {})
        except ToolCallCancelled as exc:
            errors.append(exc)
    thread = Thread(target=call_cancelled)
    thread.start()
    dispatcher.cancel()
    qtbot.waitUntil(lambda: not thread.is_alive())
    thread.join()
    assert errors and len(observed) == 1
    dispatcher.deleteLater()


def test_project_change_before_first_tool_is_rejected(commands):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    commands.history._project_generation += 1  # a history step while the model was thinking
    result = session.invoke("canvas.query_elements", {})
    assert result.payload["error_code"] == "agent.canvas.turn_stale"
    assert not commands.service._queries


def test_content_change_outside_history_stops_the_first_preparation(commands):
    """A read compares the project identity; any preparation compares all content."""
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    commands.canvas.elements_cache["2"].name = "Changed while model was thinking"
    query = session.invoke("canvas.query_elements", {})
    assert query.payload["status"] == "applied"
    result = session.invoke("canvas.rename_elements", {
        "query_ref": query.payload["output"]["query_ref"], "mode": "replace", "text": "Not prepared"})
    assert result.payload["status"] == "blocked"
    assert result.payload["error_code"] == "agent.canvas.turn_stale"
    assert commands.canvas.elements_cache["2"].name == "Changed while model was thinking"


def test_a_read_restates_the_project_once_and_a_capture_read_not_at_all(commands, monkeypatch):
    """Agent reads run on the GUI thread; each restatement costs the project size."""
    from screen_selector.capture.domain.frame_manager import FrameManager
    import screen_selector.selector.application.element_commands as module
    from tests.test_ai_agent_capture_memory import binding_for

    commands.runtime.attach("screen_capture_widget", binding_for(FrameManager()))
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    seen = []
    restate = module.screen_element_data
    monkeypatch.setattr(module, "screen_element_data", lambda element: (seen.append(element.id), restate(element))[1])
    count = len(commands.canvas.elements_cache)

    query = session.invoke("canvas.query_elements", {})
    assert query.payload["status"] == "applied" and len(seen) == count
    seen.clear()
    assert session.invoke("canvas.inspect_objects", {}).payload["status"] == "applied" and len(seen) == count
    seen.clear()
    assert session.invoke("agent.use_competence", {"competence": "capture"}).payload["status"] == "applied"
    assert session.invoke("capture.explain_state", {}).payload["status"] == "applied"
    assert seen == []  # the turn check of a read compares the project identity
    assert session.invoke("agent.use_competence", {"competence": "canvas"}).payload["status"] == "applied"
    preview = session.invoke("canvas.rename_elements", {
        "query_ref": query.payload["output"]["query_ref"], "mode": "replace", "text": "Renamed"})
    assert preview.payload["status"] == "preview"
    assert len(seen) >= count  # a preparation compares the whole content


def test_selector_source_guard_remains_active_after_switching_to_capture(commands):
    from screen_selector.capture.domain.frame_manager import FrameManager
    from tests.test_ai_agent_capture_memory import binding_for

    commands.runtime.attach("screen_capture_widget", binding_for(FrameManager()))
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    assert session.invoke("agent.use_competence", {"competence": "capture"}).payload["status"] == "applied"
    assert session.invoke("capture.explain_state", {}).payload["status"] == "applied"
    commands.canvas._source_revision += 1
    result = session.invoke("capture.explain_state", {})
    assert result.payload["status"] == "blocked"
    assert result.payload["error_code"] == "agent.canvas.turn_stale"


@pytest.mark.parametrize("mode", ["complete", "cancel", "destroy_owner"])
def test_real_chat_worker_routes_common_profile_and_cancels_before_tools(commands, qtbot, monkeypatch, mode):
    from ai_agent.chat import llm_bridge
    from ai_agent.chat.session_worker import create_agent_chat_worker, _RUNNING_HANDLES
    from PySide6.QtWidgets import QWidget
    from PySide6.QtCore import QObject, Slot
    from shiboken6 import isValid
    from llm.core.contracts import LLMRoleSelection

    entered = Event()
    calls = []
    class Profiles:
        def __init__(self, **kwargs):
            pass
        def get_role_selection(self, role):
            return LLMRoleSelection(role, "shared", "shared-model")
    class Connections:
        def __init__(self, **kwargs):
            pass
        def ensure_role_profile(self, role):
            assert role == "agent"
    class LLM:
        def __init__(self, **kwargs):
            pass
        def invoke(self, request):
            calls.append(request)
            assert request.profile_id == "shared" and request.feature == "agent"
            assert QThread.currentThread() != commands.canvas.thread()
            entered.set()
            if mode != "complete":
                while not request.cancel_requested():
                    Event().wait(0.01)
            if len(calls) == 1:
                text = _choice("canvas.query_elements", {})
            else:
                query_ref = json.loads(request.user_prompt)["tool_conversation"][-1]["result"]["output"]["query_ref"]
                text = _choice("canvas.delete_elements", {"query_ref": query_ref})
            return LLMInvokeResponse(text, "shared", "shared-model")
    monkeypatch.setattr(llm_bridge, "_load_llm_primitives", lambda: (Connections, RuntimeError, LLMInvokeRequest, Profiles, LLM))
    parent = QWidget()
    if mode != "destroy_owner":
        qtbot.addWidget(parent)
    handle = create_agent_chat_worker(runtime=commands.runtime, request=commands.request, context_override=commands.context, parent=parent)
    results = []
    class Collector(QObject):
        @Slot(object)
        def record(self, result):
            results.append(result)
    collector = Collector()
    handle.worker.completed.connect(collector.record)
    handle.worker.cancelled.connect(collector.record)
    handle.worker.failed.connect(collector.record)
    handle.start()
    qtbot.waitUntil(entered.is_set)
    if mode == "cancel":
        handle.cancel()
    elif mode == "destroy_owner":
        parent.deleteLater()
        qtbot.waitUntil(lambda: not isValid(parent))
    qtbot.waitUntil(lambda: not handle.is_running())
    qtbot.waitUntil(lambda: id(handle) not in _RUNNING_HANDLES)
    qtbot.waitUntil(lambda: len(results) == 1)
    assert len(results) == 1
    if mode != "complete":
        assert results[0].status == "cancelled" and len(calls) == 1
        assert not commands.service._queries
    else:
        assert len(calls) == 2
        assert len(results[0].proposed_actions) == 1
        assert results[0].diagnostics["tool_trace"][0]["total_count"] == 4
    assert commands.history.stack.count() == 0


@pytest.mark.parametrize("reply", ['{}', _choice("shell.exec", {"command": "anything"}),
                                  '{"type":"answer","tool":"","arguments":"{}","answer":"a","answer":"b"}'])
def test_bad_or_unlisted_llm_tool_output_never_reaches_owner(commands, reply):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    result = run_tool_agent(commands.request,
                            llm_runtime=SimpleNamespace(invoke=lambda _: LLMInvokeResponse(reply, "p", "m")),
                            invoke_request=LLMInvokeRequest("p", "agent", "", ""),
                            handoff=build_llm_handoff_payload(commands.request), dispatcher=session, progress=lambda _: None)
    assert result.status == "failed" and not result.proposed_actions
    assert not commands.service._queries and commands.history.stack.count() == 0
