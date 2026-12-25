"""Resolve a current Code observation through its live project owner."""

from collections.abc import Mapping


def resolve_code_candidate(window, *, saved_receipt, observation):
    if (not isinstance(observation, Mapping) or observation.get("kind") != "project.handoff_status"
            or observation.get("completion_status") != "completed"
            or observation.get("observed_state") != "terminal"
            or observation.get("result_observed") is not True):
        raise ValueError("Code observation has no completed terminal result")
    displayed = observation.get("runnable_candidate")
    if not isinstance(displayed, Mapping) or set(displayed) != {"path", "workspace", "sha256", "qualification"}:
        raise ValueError("Code observation has no exact candidate digest receipt")
    if any(not isinstance(displayed[key], str) or not 1 <= len(displayed[key]) <= 32768
           for key in ("path", "workspace")):
        raise ValueError("Code candidate display metadata is malformed")
    adapter = window.runtime.action_router.adapters.get("project_workflow")
    from ai_agent.adapters.project_workflow import ProjectWorkflowAgentAdapter
    if not isinstance(adapter, ProjectWorkflowAgentAdapter):
        raise ValueError("Current Agent has no project workflow owner")
    candidate = adapter.resolve_runnable_candidate(saved_receipt=saved_receipt,
        delivery_id=observation.get("delivery_id"), expected_sha256=displayed.get("sha256"))
    if candidate["qualification"] != displayed.get("qualification"):
        raise ValueError("Code observation qualification differs from its owner")
    # path/workspace come solely from the live owner. Display redaction remains
    # enabled, and neither a basename nor a history path is executable authority.
    return candidate
