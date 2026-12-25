"""Cassette admission uses the current standard chat and original ROI authority."""
from dataclasses import replace
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.ros_film.agent_recording_session import AgentRecordingSession
from application_test_lab.ros_film.auto_tune_recording import USER_GOAL
from llm.core.contracts import LLMInvokeResponse
from screen_selector.cv.auto_tune.background_contracts import BackgroundCVReceipt
from tests.test_ai_agent_roi_chat import Target, host
from tests.test_ai_agent_request_execution import provider


@pytest.fixture
def owned_initial_turn(host, provider, qtbot, tmp_path, monkeypatch):
    """Keep the actual request builder, durable store and tool loop in the test."""
    from llm.ui.role_model_selector import RoleLlmModelSelector
    monkeypatch.setattr(RoleLlmModelSelector, "_available_rows", lambda *args: [])
    parent, _, opener = host

    class Events(QObject):
        completed = Signal(object)
        job_finished = Signal(object, object)

    class InitialTarget(Target):
        def __init__(self):
            super().__init__()
            self.identity.update(source_ref="owned-source", source_revision=4,
                                 roi=[1, 2, 12, 8])
            self._frozen = SimpleNamespace(mode="no_processing", params_json="{}", schemas={})

        @property
        def busy(self):
            return any(value not in {"completed", "cancelled"} for value in self.jobs.values())

    events = Events(parent)
    parent.cv_execution_scheduler = events
    target = InitialTarget()
    panel = SimpleNamespace(mw=parent, background_auto_tune=events)
    window = opener(target)
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    calls = []

    def answer(request):
        calls.append(request)
        return LLMInvokeResponse(
            text=json.dumps({"type": "answer", "tool": "", "arguments": "{}",
                             "answer": "No processing requested yet."}),
            profile_id=request.profile_id, model=request.model_id)

    provider[0].invoke = answer
    session = AgentRecordingSession(window, panel, tmp_path / "capture", mode="record").install()
    try:
        window.submit_task_text(USER_GOAL)
        qtbot.waitUntil(lambda: bool(session.results) and session.cleanup_ready(), timeout=15000)
        assert len(calls) == 1
        assert window._task_state.phase == "completed", [row.as_dict() for row in session.results]
        assert session.binding["initial_method"] == "no_processing"
        assert not target.busy
        yield session
    finally:
        if not session.cleanup_ready():
            session.request_close()
            qtbot.waitUntil(session.cleanup_ready, timeout=10000)
        session.close()
        window.close()


def test_actual_request_rejects_foreign_task_snapshot_and_roi(owned_initial_turn, monkeypatch):
    session = owned_initial_turn
    request, window = session.chat_request, session.window
    handoff = session.projection.expected
    assert session._projection(request, handoff).phase == "initial"
    payload = {"task_context": deepcopy(handoff), "tool_conversation": []}
    projected = session.projection.project(payload)
    assert "run_limits" not in request.metadata
    assert {"run_limits", "context_budget_profile"}.isdisjoint(projected["task_context"])
    assert projected["task_context"]["transcript"] == [
        {key: row[key] for key in ("role", "kind", "content")}
        for row in handoff["recent_messages"]
    ]
    payload["task_context"]["history_truncated_for_tools"] = True
    with pytest.raises(ValueError, match="context root"):
        session.projection.project(payload)

    with monkeypatch.context() as patch:
        patch.setattr(window._task_state, "task_id", "another-task")
        with pytest.raises(ValueError, match="task owner changed"):
            session._projection(request, handoff)

    with pytest.raises(ValueError, match="snapshot is not owned"):
        session._projection(replace(request, context_snapshot_id="foreign-snapshot"), handoff)

    with pytest.raises(ValueError, match="single original owned task"):
        session._projection(replace(request, user_message_id="another-user-message"), handoff)

    with monkeypatch.context() as patch:
        patch.setattr(window.runtime.roi_target, "identity",
                      {**session.identity, "element_uuid": "another-roi"})
        with pytest.raises(ValueError, match="single original owned task"):
            session._projection(request, handoff)

    # A successful textual answer is not evidence of an accepted CV operation.
    with pytest.raises(ValueError, match="fresh ROI publication"):
        session.finish()
    assert not (session.directory / "recording.json").exists()
    from ai_agent.chat import tool_agent
    original = session.original_tool_loop
    session.close()
    assert tool_agent.run_tool_agent is original
    assert not session.installed


def test_continuation_rejects_foreign_receipts_and_changed_pixels(owned_initial_turn, monkeypatch):
    session = owned_initial_turn
    receipt = BackgroundCVReceipt(session.job_id, session.element_id,
        session.identity["element_uuid"], True, "", "a" * 64, "fresh-run", "owned/fresh-run")
    cpu_request = SimpleNamespace(mode="Contours", params_json="{}",
        roi_rect=tuple(session.binding["roi"]), image=session.source_pixels.copy(),
        force_save=True, live_preview=False, execution_recipe_hash="a" * 64)
    result = SimpleNamespace(ok=True, value=SimpleNamespace(request=cpu_request))
    continuation = replace(session.chat_request, metadata={
        **session.chat_request.metadata, "task_memory": {"task_id": session.task_id}})
    with monkeypatch.context() as patch:
        patch.setattr(session, "background_receipts", {session.job_id: receipt})
        patch.setattr(session, "background_results", {session.job_id: result})
        assert session._verified_receipt()[0]["run_id"] == "fresh-run"
        for field, value in (("request_id", "archived-job"), ("element_uuid", "foreign-roi"),
                             ("accepted", False), ("execution_recipe_hash", "b" * 64)):
            patch.setattr(session, "background_receipts", {
                session.job_id: replace(receipt, **{field: value})})
            with pytest.raises(ValueError, match="fresh original ROI result"):
                session._projection(continuation, session.projection.expected)

        patch.setattr(session, "background_receipts", {session.job_id: receipt})
        changed = cpu_request.image.copy()
        changed[0, 0, 0] ^= 1
        patch.setattr(cpu_request, "image", changed)
        with pytest.raises(ValueError, match="fresh original ROI result"):
            session._projection(continuation, session.projection.expected)
        patch.setattr(cpu_request, "image", session.source_pixels.copy())
        patch.setattr(session, "duplicate_publication", True)
        with pytest.raises(ValueError, match="exactly one current ROI publication"):
            session._projection(continuation, session.projection.expected)

    assert session.cleanup_ready() and not session.background_receipts
