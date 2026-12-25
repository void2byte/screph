"""Exact GUI-owned tool context survives inspection, never JSON or stale input."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest
from PySide6.QtGui import QImage

from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.pending_previews import PendingToolPreviews
from ai_agent.chat.session_runtime import proposed_actions_from_chat_result
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.sequences.adapters.agent_context import SequenceAgentContextAdapter
from screen_selector.cv.sequences.contracts import SequencePresentationStatus, SequenceResultPresentation
from screen_selector.selector.domain.image_source import CanvasImageSource
from tests.test_ai_agent_cv_sequence import _owners
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_task_lifecycle import window_for

commands = commands_fixture


def prepare(commands, tmp_path, qtbot, monkeypatch, *, bind_recipe=False):
    panel, workspace, _video, source = _owners(qtbot)
    commands.runtime.attach("cv", panel)
    workspace.select_timeline_range(0, 7, 1)
    if bind_recipe:
        workspace.select_method(workspace.snapshot.selected_provider_id)
    presentation_status = [SequencePresentationStatus.LOADING]

    def snapshot():
        current = workspace.snapshot
        return replace(current, presentation=SequenceResultPresentation(current.context.digest,
            "completed-local-run", presentation_status[0], 0, 7, 1, run_status="completed"))

    panel.mw.sequence_agent_context_adapter = SequenceAgentContextAdapter(snapshot)
    window = window_for(commands, tmp_path, qtbot)
    window.context = replace(window.context, metadata={**window.context.metadata,
        "sequence_context": panel.mw.sequence_agent_context_adapter.build_snapshot().to_dict()})
    assert window.context.metadata["sequence_context"]["status"] == "partial"
    assert window.context.metadata["sequence_context"]["issue_codes"] == ["sequence_agent_presentation_loading"]
    request = AgentChatRequest("preview-turn", window.store.session_id, "Move to frame 2",
                              invocation_context={"competence": "canvas"}, metadata={"task_mode": "manual"})
    window._task_state.begin(request, {})
    session = commands.runtime.create_tool_session(request, window.context)
    presentation_status[0] = SequencePresentationStatus.READY
    session.invoke("agent.use_competence", {"competence": "cv"})
    inspected = session.invoke("cv.sequence.inspect", {})
    assert inspected.payload["output"]["sequence_context"]["status"] == "ready"
    arguments = {"frame_index": 2, "expected_revision": inspected.payload["output"]["revision"]}
    prepared = session.invoke("cv.sequence.select_frame", arguments)
    assert prepared.payload["status"] == "preview", prepared
    result = AgentChatResult(request.request_id, request.session_id, "awaiting_confirmation",
        proposed_actions=prepared.proposed_actions, diagnostics={"code": "agent.tool_action_prepared"})
    window._task_state.observe(result)
    record = window._append_proposed_action_records(proposed_actions=proposed_actions_from_chat_result(result),
        context_payload=window._context_payload(), agent_message={"id": "host-message"})[0]
    monkeypatch.setattr(window, "_resume_after_confirmation", lambda: None)
    return window, session, record, workspace, source, prepared.proposed_actions[0]


def test_inspection_loading_to_ready_uses_exact_preview_context_in_real_approval(commands, tmp_path, qtbot, monkeypatch):
    window, session, record, workspace, source, proposal = prepare(commands, tmp_path, qtbot, monkeypatch)
    # Demonstrate the actual native failure against the unchanged CV token guard.
    old = commands.runtime.apply_action(ActionRequest(proposal["kind"], proposal["input_payload"],
        context=window.context, request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True))
    assert old.error_code == "agent.cv.preview_token_context_mismatch"
    applied = window._approve_action_record(record)
    assert applied.status is ActionStatus.APPLIED, applied
    assert source.current == 2 and workspace.snapshot.context.scope.anchor_frame == 2
    assert window.context.metadata["sequence_context"]["status"] == "partial"
    assert session.context.metadata["sequence_context"]["status"] == "ready"
    assert not commands.runtime._pending_tool_previews._items
    # Neither exact context nor opaque token is a persisted authority.
    assert "cvpt_" not in json.dumps(window.store.load_actions(limit=100))
    stored_request = record["metadata"]["action_request"]
    assert "context" not in stored_request
    window.close()


@pytest.mark.parametrize("change", ["turn", "task", "session", "request", "arguments", "owner", "canvas_owner", "source", "scope", "provider", "params", "recipe"])
def test_pending_preview_rejects_foreign_or_stale_authority(commands, tmp_path, qtbot, monkeypatch, change):
    window, _session, record, workspace, source, _proposal = prepare(commands, tmp_path, qtbot, monkeypatch, bind_recipe=change == "recipe")
    before = source.current
    canvas_owner = commands.runtime.action_router.adapters["selector_commands"]
    canvas_revision = canvas_owner.capture_turn_revision()
    if change == "turn":
        window._task_state.request = replace(window._task_state.request, request_id="another-turn")
    elif change == "task":
        window._task_state.task_id = "another-task"
    elif change == "session":
        window.context = replace(window.context, session_id="another-session")
    elif change == "request":
        record["metadata"]["action_request"]["request_id"] = "foreign-request"
    elif change == "arguments":
        record["metadata"]["action_request"]["input_payload"]["frame_index"] = 3
    elif change == "owner":
        commands.runtime.attach("cv", _owners(qtbot)[0])
    elif change == "canvas_owner":
        commands.runtime.action_router.adapters["selector_commands"] = object()
    elif change == "source":
        image = QImage(40, 30, QImage.Format.Format_RGBA8888)
        image.fill("red")
        commands.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    elif change == "scope":
        workspace.select_timeline_range(0, 6, 1)
    elif change == "provider":
        workspace.select_method("screph.opencv.tracker_mil.v1")
    elif change == "params":
        panel = commands.runtime.action_router.adapters["cv"].cv
        panel.video_cv_workspace.stride_spin.setValue(2)
    else:
        panel = commands.runtime.action_router.adapters["cv"].cv
        before_recipe = panel.video_cv_workspace.sequence_authoring_state.recipe_digest
        panel.video_cv_workspace.configure_sequence(stride=2)
        assert panel.video_cv_workspace.sequence_authoring_state.recipe_digest != before_recipe
    if change in {"scope", "provider", "params", "recipe"}:
        # No source preview has been published: Canvas remains unchanged.
        # Rejection must therefore come from the live Sequence owner revision.
        assert canvas_owner.capture_turn_revision() == canvas_revision
    applied = window._approve_action_record(record)
    assert applied.status is ActionStatus.BLOCKED, applied
    if change in {"scope", "provider", "params", "recipe"}:
        assert applied.error_code == "agent.sequence.context_stale"
    assert source.current == before
    assert not commands.runtime._pending_tool_previews._items
    window.close()


def test_model_or_persisted_context_cannot_replace_missing_host_authority(commands, tmp_path, qtbot, monkeypatch):
    window, session, record, _workspace, source, proposal = prepare(commands, tmp_path, qtbot, monkeypatch)
    # Drop only volatile transport authority. Keep the genuine domain token so
    # this proves that forged JSON cannot stand in for the lost host record.
    commands.runtime._pending_tool_previews._items.clear()
    record["metadata"]["action_request"]["context"] = deepcopy(session.context.__dict__)
    record["metadata"]["proposed_action"]["context"] = deepcopy(session.context.__dict__)
    applied = window._approve_action_record(record)
    assert applied.error_code == "agent.preview_context_stale" and source.current == 1
    # The token was discarded, and reinserting a persisted card cannot replay it.
    window._pending_preview_tokens[record["id"]] = (proposal["preview_token"], "cv")
    again = window._approve_action_record(record)
    assert again.status is ActionStatus.BLOCKED and source.current == 1
    window.close()


@pytest.mark.parametrize("boundary", ["stop", "close", "context", "session", "session_cancel"])
def test_pending_authority_is_discarded_at_boundaries(commands, tmp_path, qtbot, monkeypatch, boundary):
    window, session, _record, _workspace, _source, _proposal = prepare(commands, tmp_path, qtbot, monkeypatch)
    if boundary == "stop":
        window.stop_task()
    elif boundary == "close":
        window.close()
    elif boundary == "context":
        window.set_invocation_context(replace(window.context, subject_id="foreign"))
    elif boundary == "session":
        window.views.history_panel.new_button.click()
    else:
        session.cancel()
    assert not commands.runtime._pending_tool_previews._items
    window.close()


def test_cache_is_bounded_expiring_and_does_not_alias_context(monkeypatch):
    from types import SimpleNamespace
    from ai_agent.contracts import AgentContextSnapshot
    discarded = []
    owner = SimpleNamespace(discard_preview_token=discarded.append)
    previews = PendingToolPreviews()
    previews.MAX_ITEMS = 1
    context = AgentContextSnapshot("cv", session_id="session", metadata={"value": [1]})
    request = ActionRequest("cv.sequence.select_frame", {"frame_index": 1}, context=context, request_id="turn:action")
    def register(token):
        previews.register(request, token=token, adapter_key="cv", owner=owner, turn_id="turn", task_id="task", revisions=(), images=())
    register("first")
    context.metadata["value"].append(2)
    assert previews._items["first"].request.context.metadata["value"] == [1]
    register("second")
    assert discarded == ["first"]
    with pytest.raises(ValueError, match="mismatch"):
        previews.take("second", replace(request, input_payload={"frame_index": True}), turn_id="turn", task_id="task")
    assert discarded == ["first", "second"]
    register("expired")
    monkeypatch.setattr("ai_agent.chat.pending_previews.monotonic", lambda: previews._items["expired"].issued_at + 901)
    assert previews.take("expired", request, turn_id="turn", task_id="task") is None
    assert discarded[-1] == "expired"


@pytest.mark.parametrize("operation", ["register", "take", "discard"])
def test_runtime_pending_preview_operations_refuse_worker_thread(commands, operation):
    from threading import Thread
    errors = []
    def call():
        try:
            if operation == "register":
                commands.runtime.register_tool_preview(None)
            elif operation == "take":
                commands.runtime.take_tool_preview("token", None, turn_id="turn", task_id="task", context=None)
            else:
                commands.runtime.discard_tool_previews(token="token")
        except RuntimeError as error:
            errors.append(str(error))
    thread = Thread(target=call)
    thread.start()
    thread.join(2)
    assert not thread.is_alive()
    assert errors == ["agent.preview_gui_thread_required"]
    assert not commands.runtime._pending_tool_previews._items
