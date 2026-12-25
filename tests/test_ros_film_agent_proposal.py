"""The film observes ordinary ROI delegation without a second approval gesture."""
from types import SimpleNamespace as NS

import pytest

from ai_agent.chat.contracts import AgentChatResult
from application_test_lab.ros_film.auto_tune_demo import CVDelegationDemo


def fixture():
    session = NS(results=[], background_receipts={}, job_id="owned")
    window = NS(is_chat_busy=lambda: False, _task_state=NS(phase="awaiting_confirmation"),
        runtime=NS(roi_auto_apply_consent=NS(consumed=False)),
        _delegated_execution=NS(waiter=NS(active=False)))
    ex = NS(wait=lambda predicate, label, timeout: predicate)
    return NS(ex=ex, window=window, session=session)


@pytest.mark.parametrize("publication", [False, True])
def test_proposal_observation_waits_for_native_auto_apply_without_click(publication):
    demo = fixture()
    flow = CVDelegationDemo.apply_proposal(demo)
    ready = next(flow)
    assert not ready()
    demo.session.results.append(AgentChatResult("request", "session", "awaiting_confirmation"))
    assert not ready()  # Worker result precedes the native finished/auto-apply callback.
    demo.window.runtime.roi_auto_apply_consent.consumed = True
    if publication:
        demo.session.background_receipts["owned"] = NS(accepted=True, request_id="owned")
    else:
        demo.window._delegated_execution.waiter.active = True
    assert ready()
    with pytest.raises(StopIteration):
        next(flow)


@pytest.mark.parametrize("status,receipt", [("failed", False), ("completed", False), ("failed", True)])
def test_proposal_failure_preserves_native_error_diagnostics(status, receipt):
    demo = fixture()
    demo.window._task_state.phase = status
    demo.session.results.append(AgentChatResult("request", "session", status,
        diagnostics={"code": "agent.tool_context_limit", "details": {"actual": 17000}}))
    if receipt:
        demo.session.background_receipts["owned"] = NS(accepted=False, request_id="owned", reason="cancelled")
    flow = CVDelegationDemo.apply_proposal(demo)
    assert next(flow)()
    with pytest.raises(RuntimeError, match="agent.tool_context_limit") as error:
        next(flow)
    assert "17000" in str(error.value)
    if receipt:
        assert "cancelled" in str(error.value)
