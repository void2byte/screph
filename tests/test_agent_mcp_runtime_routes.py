"""Source-fixture qualification of shared MCP tool dispatch and owner receipts.

Workbench uses a controlled backend behind the real control client/controller.
ROI uses the real task/scheduler owner with a controlled LLM response. These
tests do not qualify native model turns, devices, or an installed application.
"""
from threading import Event
import asyncio

import pytest

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from llm.core.contracts import LLMInvokeResponse
from tests.test_agent_runtime_workbench import PREFIX, arguments, setup_runtime
from tests.test_ai_agent_cv_auto_tune_tasks import roi  # noqa: F401 -- shared fixture


def _session(runtime, context, identity):
    return AgentToolSession(runtime, AgentChatRequest(
        identity, context.session_id, "Exercise the selected owner",
        invocation_context={"competence": context.competence}), context)


def _review(runtime, context, execution):
    assert execution.payload["status"] == "preview", execution.payload
    assert len(execution.proposed_actions) == 1
    proposal = execution.proposed_actions[0]
    result = runtime.apply_action(ActionRequest(
        proposal["kind"], proposal["input_payload"], context=context,
        request_id=proposal["action_id"], confirmed=True,
        preview_token=proposal["preview_token"]))
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def test_workbench_tool_dispatch_reads_executes_and_cancels_exact_command(qapp, tmp_path):
    owner, provider, port, _, runtime, context = setup_runtime(tmp_path)
    session = _session(runtime, context, "workbench-routes")
    backend = provider.last_backend
    try:
        listed = session.invoke(PREFIX + "actions", {})
        assert listed.payload["status"] == "applied", listed.payload
        rows = {row["action_id"]: row for row in listed.payload["output"]["actions"]}
        assert set(rows) == {"read", "run", "stop"}
        assert rows["read"]["effect"] == "read_only"
        assert rows["run"]["agent_schema_eligible"] is True
        assert not backend.calls

        read = session.invoke(PREFIX + "read_action", arguments(port, "read", {}))
        assert read.payload["status"] == "applied", read.payload
        assert backend.calls[-1].capability_id == "fixture.read"
        assert backend.state == "idle" and backend.revision == 0

        first_preview = session.invoke(PREFIX + "execute_action", arguments(port))
        assert len(backend.calls) == 1  # Preview cannot submit to the backend.
        first = _review(runtime, context, first_preview)
        assert backend.jobs[first["command_id"]]["command"].correlation_id == first["correlation_id"]
        assert first["terminal"] is False and first["execution_verified"] is False
        backend.finish(first["command_id"])
        terminal = session.invoke(PREFIX + "command_status", {
            key: first[key] for key in ("command_id", "correlation_id")})
        assert terminal.payload["status"] == "applied", terminal.payload
        assert terminal.payload["output"]["state"] == "completed"
        assert terminal.payload["output"]["execution_verified"] is True
        assert terminal.payload["output"]["result"] == {"observed": True}

        second = _review(runtime, context,
                         session.invoke(PREFIX + "execute_action", arguments(port)))
        wrong = session.invoke(PREFIX + "cancel_command", {
            "command_id": second["command_id"], "correlation_id": first["correlation_id"],
            "expected_revision": port.snapshot()["revision"]})
        assert wrong.payload["status"] == "blocked", wrong.payload
        assert not backend.cancelled and backend.jobs[second["command_id"]]["state"] == "running"
        cancel_args = {key: second[key] for key in ("command_id", "correlation_id")}
        cancel_args["expected_revision"] = port.snapshot()["revision"]
        cancel_preview = session.invoke(PREFIX + "cancel_command", cancel_args)
        assert not backend.cancelled
        cancelled = _review(runtime, context, cancel_preview)
        assert cancelled["state"] == "cancelled" and cancelled["cleanup_complete"] is True
        assert cancelled["terminal"] is True and cancelled["execution_verified"] is False
        assert backend.cancelled == [second["command_id"]]
        assert backend.jobs[first["command_id"]]["state"] == "completed"
        assert backend.global_stops == 0 and backend.state == "idle"
        assert all(job["state"] != "running" for job in backend.jobs.values())
    finally:
        session.cancel()
        owner.close()
    assert backend.closed


@pytest.mark.parametrize("terminal", ["reviewing", "cancelled"])
def test_roi_status_tool_observes_exact_real_owner_job_and_drain(
    roi, qtbot, tmp_path, monkeypatch, terminal
):
    panel, settings, router, _ = roi
    runtime = AIAgentRuntime(settings_manager=settings, action_registry=router.registry,
        history_store=AgentHistoryStore(history_path=tmp_path / "roi-history.jsonl",
            mirror_project_history=False, auto_save_turn_docs=False))
    runtime.action_router = router
    context = AgentContextSnapshot("cv", competence="cv", session_id="roi-chat")
    session = _session(runtime, context, "roi-status")
    entered = Event()
    calls = []

    async def controlled_response(_, request):
        calls.append(request)
        entered.set()
        if terminal == "cancelled":
            while not request.cancel_requested():
                await asyncio.sleep(0.01)
        return LLMInvokeResponse(
            '{"params":{"threshold1":45},"confidence":0.8,"explanation":"Controlled fixture"}',
            "cv-test", "test-vision", image_sent=True)

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.ainvoke", controlled_response)
    before = dict(panel.method_params_editor.get_params())
    try:
        described = session.invoke("cv.describe_auto_tune", {})
        assert described.payload["status"] == "applied", described.payload
        preview = session.invoke("cv.start_auto_tune", {
            "expected_revision": described.payload["output"]["revision"],
            "operation": "parameters", "user_goal": "Find object boundaries"})
        assert not calls
        started = _review(runtime, context, preview)
        job_id = started["job_id"]
        qtbot.waitUntil(entered.is_set, timeout=10000)
        if terminal == "cancelled":
            active = session.invoke("cv.auto_tune_job_status", {"job_id": job_id})
            assert active.payload["status"] == "applied", active.payload
            assert active.payload["output"]["job_id"] == job_id
            assert active.payload["output"]["state"] not in {"completed", "cancelled"}
            _review(runtime, context, session.invoke("cv.cancel_auto_tune", {"job_id": job_id}))
        qtbot.waitUntil(lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000)
        observed = session.invoke("cv.auto_tune_job_status", {"job_id": job_id})
        assert observed.payload["status"] == "applied", observed.payload
        output = observed.payload["output"]
        assert output["job_id"] == job_id and output["state"] == terminal
        assert output == panel.auto_tune_tasks.status(job_id)
        assert len(calls) == 1
        assert panel.method_params_editor.get_params() == before
        assert not panel.context_ports.jobs.is_running
        if terminal == "reviewing":
            assert output["result"]["params"]["threshold1"] == 45
        else:
            assert output["result"] is None
        foreign_id = "0" * 32 if job_id != "0" * 32 else "1" * 32
        foreign = session.invoke("cv.auto_tune_job_status", {"job_id": foreign_id})
        assert foreign.payload["status"] == "blocked", foreign.payload
    finally:
        session.cancel()
