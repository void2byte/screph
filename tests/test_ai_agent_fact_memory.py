"""Evidence survives confirmations without becoming current state or authority."""

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from ai_agent.adapters.fact_observations import observation_for_read
from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.fact_memory import AgentFactMemory, normalize_observation
from ai_agent.chat.prompt_payload import render_chat_prompt
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.chat.tool_agent import _tool_prompt
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionResult, ActionStatus


def canvas_fact(*, request_id="r1", revision="a" * 64, arguments=None, count=4):
    return observation_for_read(
        "canvas.query_elements", arguments or {},
        {"query_ref": "authority-not-memory", "elements": [{"id": "private-id"}],
         "total_count": count, "units": "source_image_pixels",
         "statistics": {"width": {"min": 3, "max": 20}}},
        request_id=request_id, canvas_revision=revision,
    )[0]


def observed_result(facts, *, request_id="r1", status="completed"):
    return AgentChatResult(
        request_id, "session", status, answer="Ответ",
        metadata={"observations": facts},
    )


def running_state():
    state = AgentTaskState()
    request = AgentChatRequest(
        "r1", "session", "Измени рамки. Не трогай заблокированные.",
        context_snapshot={"payload": {"project_path": "project-a"}},
    )
    state.begin(request, {"context_payload": {"project_path": "project-a"}})
    return state, request


def test_read_projections_keep_provenance_without_executable_targets():
    one = canvas_fact(arguments={"element_ids": ["one"], "locked": False})
    two = canvas_fact(arguments={"element_ids": ["two"], "locked": False})
    assert one["key"] != two["key"]
    assert one["value"] == two["value"]
    assert one["value"]["scope"] == "explicit_elements"
    assert one["value"]["scope_element_count"] == 1
    assert one["value"]["total_count"] == 4
    assert one["revision"] == "a" * 64
    assert one["request_id"] == "r1" and one["observed_at"]
    text = json.dumps(one)
    for excluded in ("query_ref", "element_ids", "authority-not-memory", "private-id"):
        assert excluded not in text


def test_cv_memory_preserves_schema_parameters_verbatim():
    output = {"method_parameters": {
        "source": "cv.method_parameters", "revision": "b" * 64, "mode": "Edges",
        "params": {"threshold1": 20, "input_path": "C:/private/image.png",
                   "prompt": "private free text", "variant": "token=superprivatevalue"},
        "editable_patch_schema": {"properties": {"threshold1": {}, "variant": {}}},
    }}
    fact, = observation_for_read("cv.explain_method", {}, output, request_id="r1")
    assert fact["value"]["omitted_parameter_count"] == 2
    assert fact["value"]["parameters"]["threshold1"] == 20
    assert fact["value"]["parameters"]["variant"] == "token=superprivatevalue"
    for secret in ("C:/private", "private free text"):
        assert secret not in json.dumps(fact)
    assert output["method_parameters"]["params"]["variant"] == "token=superprivatevalue"
    assert observation_for_read("cv.explain_method", {}, {}, request_id="r1") == ()
    assert observation_for_read("settings.search_pages", {}, output, request_id="r1") == ()


@pytest.mark.parametrize("mutation", [
    "source", "tool", "revision", "time", "nonfinite", "authority", "shape", "cycle",
])
def test_malformed_or_executable_facts_are_not_remembered(mutation):
    fact = canvas_fact()
    if mutation == "source":
        fact["source"] = "shell"
    elif mutation == "tool":
        fact["tool"] = "cv.explain_method"
    elif mutation == "revision":
        fact["revision"] = "unverified"
    elif mutation == "time":
        fact["observed_at"] = "2026-09-14T12:00:00"
    elif mutation == "nonfinite":
        fact["value"]["total_count"] = float("nan")
    elif mutation == "authority":
        fact["value"]["nested"] = {"preview_token": "not-allowed"}
    elif mutation == "shape":
        fact["value"] = [42]
    else:
        fact["value"]["cycle"] = fact
    assert normalize_observation(fact) is None
    memory = AgentFactMemory()
    memory.observe([fact], request_id="r1")
    assert memory.snapshot() == {"observations": [], "omitted_observations": 1}


def test_revision_changes_invalidate_other_queries_and_new_read_replaces_old():
    memory = AgentFactMemory()
    old = canvas_fact(arguments={"locked": False})
    other = canvas_fact(arguments={"visible": True})
    memory.observe([old, other], request_id="r1")
    fresh = canvas_fact(arguments={"locked": False}, revision="b" * 64, count=3)
    memory.observe([fresh], request_id="r1")
    facts = memory.snapshot()["observations"]
    assert len(facts) == 2
    assert facts[0]["key"] == other["key"]
    assert facts[0]["invalidation_reason"] == "source_revision_changed"
    assert facts[1]["value"]["total_count"] == 3
    assert facts[1]["freshness"] == "observed"
    facts[1]["value"]["total_count"] = 999
    fresh["value"]["total_count"] = 777
    assert memory.snapshot()["observations"][1]["value"]["total_count"] == 3


def test_memory_preserves_all_large_facts_in_one_result_and_after_invalidation():
    memory = AgentFactMemory()
    observations = []
    for index in range(30):
        fact = canvas_fact(arguments={"name_contains": str(index)})
        fact["value"]["notes"] = ["Полное наблюдение. " * 150] * 3
        fact["value"].update({f"metric-{number}": list(range(100)) for number in range(40)})
        nested = {"long-key-" + "x" * 100: [0, False, None, 1.25]}
        for _ in range(20):
            nested = {"nested": nested}
        fact["value"]["nested"] = nested
        observations.append(fact)
    memory.observe(observations, request_id="r1")
    assert memory.snapshot()["observations"] == observations
    memory.invalidate("action_applied")
    result = memory.snapshot()
    assert len(result["observations"]) == 30
    assert len(json.dumps(result["observations"], separators=(",", ":"))) > 8192
    assert result["omitted_observations"] == 0
    assert result["observations"][-1]["value"]["query"]["name_contains"] == "29"
    for fact in result["observations"]:
        assert len(json.dumps(fact, separators=(",", ":"))) > 2048
        assert fact["value"]["notes"] == observations[0]["value"]["notes"]
        assert fact["freshness"] == "requires_refresh"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), b"raw", object()])
def test_invalid_values_are_rejected_inside_long_deep_facts(value):
    fact = canvas_fact()
    nested = {"invalid": value}
    for _ in range(40):
        nested = {"nested": nested}
    fact["value"]["nested"] = nested
    assert normalize_observation(fact) is None


@pytest.mark.parametrize("key", ["query_ref", "preview_token", "revert_token", "action_id", "element_ids"])
def test_deep_authority_cannot_enter_explanatory_memory(key):
    fact = canvas_fact()
    nested = {key: "not authority"}
    for _ in range(40):
        nested = {"nested": nested}
    fact["value"]["nested"] = nested
    assert normalize_observation(fact) is None


def test_repeated_acyclic_values_are_copied_and_omission_accounting_has_no_cap():
    fact = canvas_fact(request_id="request-" + "x" * 300)
    shared = {"reading": [0, False, None]}
    fact["value"]["samples"] = [shared, shared]
    memory = AgentFactMemory()
    memory.observe([fact], request_id=fact["request_id"], omitted=1000)
    result = memory.snapshot()
    assert result["omitted_observations"] == 1000
    assert result["observations"] == [fact]
    result["observations"][0]["value"]["samples"][0]["reading"].append(4)
    assert result["observations"][0]["value"]["samples"][1] == shared
    assert memory.snapshot()["observations"] == [fact]


@pytest.mark.parametrize("status", [ActionStatus.APPLIED, ActionStatus.FAILED])
def test_approval_invalidates_memory_even_when_owner_apply_fails(status):
    state, request = running_state()
    result = replace(
        observed_result([canvas_fact()], status="awaiting_confirmation"),
        proposed_actions=({"action_id": "action"},),
        diagnostics={"code": "agent.tool_action_prepared"},
    )
    state.observe(result)
    applied = ActionResult(status=status, kind="canvas.delete_elements", competence="canvas")
    resumable = state.decide("action", decision="approved", result=applied)
    assert resumable == (status == ActionStatus.APPLIED)
    expected = "action_applied" if resumable else "action_failed"
    assert state.snapshot()["observations"][0]["invalidation_reason"] == expected
    if resumable:
        resumed = state.resume(replace(request, request_id="r2"))
        memory = resumed.metadata["task_memory"]
        assert memory["goal_and_constraints"] == request.text
        assert memory["decisions"][0]["status"] == "applied"
        assert memory["observations"][0]["freshness"] == "requires_refresh"
        state.observe(observed_result([canvas_fact(request_id="r2", revision="b" * 64)], request_id="r2"))
        assert state.snapshot()["observations"][0]["freshness"] == "observed"


def test_concurrent_mutation_invalidates_late_worker_observations():
    state, _ = running_state()
    state.observe_mutation(ActionResult(
        status=ActionStatus.APPLIED, kind="canvas.rename_elements", competence="canvas",
    ))
    state.observe(observed_result([canvas_fact()]))
    fact = state.snapshot()["observations"][0]
    assert fact["freshness"] == "requires_refresh"
    assert fact["invalidation_reason"] == "action_applied"


def test_new_task_and_cancelled_or_mismatched_results_cannot_restore_facts():
    state, request = running_state()
    state.observe(observed_result([canvas_fact()], status="awaiting_confirmation"))
    state.cancel()
    state.observe(observed_result([canvas_fact(revision="b" * 64)]))
    assert state.snapshot()["observations"][0]["revision"] == "a" * 64
    assert state.snapshot()["observations"][0]["freshness"] == "requires_refresh"
    state.begin(replace(request, request_id="r2"), {})
    state.observe(observed_result([canvas_fact()]))
    assert state.snapshot()["observations"] == []


@pytest.mark.parametrize("route", ["chat", "tools"])
def test_prompts_keep_all_qualified_observations_and_current_tool_results(route):
    fact = canvas_fact()
    context = {
        "task": "Сохрани все ограничения!", "current_context": {"revision": "current"},
        "task_memory": {
            "goal_and_constraints": "Сохрани все ограничения!",
            "decisions": [{"decision": "approved", "status": "applied"}],
            "observations": [{**fact, "value": {"notes": ["x" * 2000] * 3}} for _ in range(30)],
            "omitted_observations": 0,
        },
    }
    original = deepcopy(context)
    current_read = {"tool": "cv.explain_method", "result": {"output": {"revision": "latest"}}}
    if route == "tools":
        text = _tool_prompt(context, [current_read])
        payload = json.loads(text)
        assert payload["tool_conversation"] == [current_read]
        compact = payload["task_context"]
    else:
        text, report = render_chat_prompt(
            context,
            system="system", response_format={}, render=lambda data: json.dumps(data, ensure_ascii=False),
        )
        assert report["chars"] > 8192
        compact = json.loads(text)
    memory = compact["task_memory"]
    assert memory["goal_and_constraints"] == original["task_memory"]["goal_and_constraints"]
    assert memory["decisions"] == original["task_memory"]["decisions"]
    assert compact["current_context"] == original["current_context"]
    assert memory["omitted_observations"] == 0
    assert memory["observations"] == original["task_memory"]["observations"]
    assert context == original


def test_recent_messages_do_not_replay_outdated_memory_or_restore_old_task(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="memory")
    old = {"goal_and_constraints": "Old task", "observations": [canvas_fact()]}
    store.write_task_memory(old)
    store.append_message(role="assistant", content="Ранее найдено четыре рамки.", metadata={"task_memory": old, "total_tokens": 30})
    request = build_workspace_chat_request(store, text="Новая задача", invocation_context={}, context_snapshot={})
    assert "task_memory" not in request.metadata
    assert "task_memory" not in request.recent_messages[0]["metadata"]
    assert request.recent_messages[0]["metadata"]["total_tokens"] == 30
    assert store.load_task_memory() == old
    assert store.load_messages(limit=1)[0]["metadata"]["task_memory"] == old
