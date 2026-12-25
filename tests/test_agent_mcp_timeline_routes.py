"""Shared Agent dispatch over controlled Capture timeline source fixtures.

The binding from the existing mutation tests supplies two synthetic ranges.
The real Capture adapter plans, guards, applies, reads back, and reverts them;
this is source-fixture evidence, without recording or native model execution.
"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from tests.test_ai_agent_capture_core_mutations import _FakeSettingsManager
from tests.test_ai_agent_capture_timeline_mutations import _CaptureBinding


class _ObservedTimelineBinding(_CaptureBinding):
    """Controlled source revision port required by current Capture authority."""

    def __init__(self):
        super().__init__()
        self.revision = 0
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "controlled-two-range-timeline",
            "timeline_revision": self.revision, "source_generation": 1})

    def apply_timeline_selection_snapshot(self, snapshot):
        super().apply_timeline_selection_snapshot(snapshot)
        self.revision += 1


def _setup(tmp_path):
    binding = _ObservedTimelineBinding()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl",
            mirror_project_history=False, auto_save_turn_docs=False))
    runtime.attach("capture", binding)
    context = AgentContextSnapshot("capture", competence="capture", session_id="timeline-chat")
    session = AgentToolSession(runtime, AgentChatRequest(
        "timeline-routes", context.session_id, "Update the two synthetic ranges",
        invocation_context={"competence": "capture"}), context)
    return binding, runtime, context, session


def _snapshot(session, binding):
    read = session.invoke("capture.summarize_timeline_selection", {})
    assert read.payload["status"] == "applied", read.payload
    summary = read.payload["output"]["selection_summary"]
    snapshot = {
        "selections": [{key: row[key] for key in (
            "selection_id", "start_frame", "end_frame", "source", "label", "tags", "note")}
            for row in summary["committed_ranges"]],
        "active_selection_id": summary["active_selection"].get("selection_id", ""),
    }
    owner = binding.get_timeline_selection_snapshot()
    assert [row["selection_id"] for row in snapshot["selections"]] == [
        row.selection_id for row in owner.selections]
    assert snapshot["active_selection_id"] == (owner.active.selection_id if owner.active else "")
    return snapshot


def _preview(session, binding, kind, arguments):
    before = deepcopy(binding.apply_calls)
    execution = session.invoke(kind, arguments)
    assert execution.payload["status"] == "preview", execution.payload
    assert binding.apply_calls == before
    assert len(execution.proposed_actions) == 1
    proposal = execution.proposed_actions[0]
    assert proposal["permission_required"] is True
    return proposal


def _request(proposal, context, *, confirmed=True):
    return ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
        request_id=proposal["action_id"], confirmed=confirmed,
        preview_token=proposal["preview_token"])


def _apply(runtime, context, proposal):
    result = runtime.apply_action(_request(proposal, context))
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def test_timeline_routes_change_exact_ranges_and_restore_through_owner_undo(qapp, tmp_path):
    binding, runtime, context, session = _setup(tmp_path)
    try:
        initial = _snapshot(session, binding)
        focus = _preview(session, binding, "capture.focus_timeline_selection", {"selection_id": "second"})
        unconfirmed = runtime.apply_action(_request(focus, context, confirmed=False))
        assert unconfirmed.status is ActionStatus.BLOCKED and not binding.apply_calls
        focused = _apply(runtime, context, focus)
        after_focus = _snapshot(session, binding)
        assert after_focus == focused["applied_snapshot"]
        assert after_focus == {**initial, "active_selection_id": "second"}

        edit = _preview(session, binding, "capture.edit_timeline_selection", {
            "selection_id": "first", "start_frame": 2, "end_frame": 5})
        edited = _apply(runtime, context, edit)
        after_edit = _snapshot(session, binding)
        expected = deepcopy(after_focus)
        expected["selections"][0].update(start_frame=2, end_frame=5)
        assert after_edit == edited["applied_snapshot"] == expected

        remove = _preview(session, binding, "capture.remove_timeline_selection", {"selection_id": "second"})
        removed = _apply(runtime, context, remove)
        after_remove = _snapshot(session, binding)
        assert after_remove == removed["applied_snapshot"] == {
            "selections": [expected["selections"][0]], "active_selection_id": "first"}
        assert len(binding.apply_calls) == 3

        for receipt, expected_before in (
            (removed, after_edit), (edited, after_focus), (focused, initial)
        ):
            reverted = runtime.revert_action(receipt["revert_token"], context=context)
            assert reverted.status is ActionStatus.APPLIED, reverted
            assert _snapshot(session, binding) == expected_before
            assert reverted.output_payload["applied_snapshot"] == expected_before
        assert len(binding.apply_calls) == 6
        replay = runtime.apply_action(_request(remove, context))
        assert replay.status is ActionStatus.BLOCKED
        assert len(binding.apply_calls) == 6 and _snapshot(session, binding) == initial
    finally:
        session.cancel()


@pytest.mark.parametrize("kind,arguments", [
    ("capture.focus_timeline_selection", {"selection_id": "second"}),
    ("capture.edit_timeline_selection", {"selection_id": "first", "start_frame": 2, "end_frame": 5}),
    ("capture.remove_timeline_selection", {"selection_id": "second"}),
])
def test_timeline_routes_reject_preview_after_exact_owner_state_changes(qapp, tmp_path, kind, arguments):
    binding, runtime, context, session = _setup(tmp_path)
    try:
        before = _snapshot(session, binding)
        proposal = _preview(session, binding, kind, arguments)
        changed = deepcopy(before)
        changed["selections"][0]["label"] = "Changed by source owner"
        binding.apply_timeline_selection_snapshot(changed)
        result = runtime.apply_action(_request(proposal, context))
        assert result.status is ActionStatus.BLOCKED
        assert result.error_code == "agent.capture.preview_stale"
        assert len(binding.apply_calls) == 1
        assert _snapshot(session, binding) == changed
    finally:
        session.cancel()
