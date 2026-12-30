"""Task-scoped authoring uses real owner commands and the normal Qt continuation."""

import json
from pathlib import Path

import pytest

from ai_agent.chat.task_grant import DelegatedTaskGrant
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from tests.test_ai_agent_task_lifecycle import window_for
from tests.test_ai_agent_element_commands import commands as commands_fixture, _choice
from tests.test_ai_agent_request_execution import provider as provider_fixture

commands = commands_fixture
provider = provider_fixture


def test_task_applies_two_changes_and_continues_with_fresh_reads(
    commands, provider, tmp_path, qtbot,
):
    mode = "delegated"
    # Only the full display holds the next model call until the change was shown.
    commands.settings.set_setting("ai_agent.action_display_mode", "full")
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData(mode))
    calls, queries = [], []
    presented = []
    window._action_presentation.presenter.step_presented.connect(
        lambda *_: presented.append(window._action_presentation.last_action))
    window.resize(900, 720)
    window.show()
    commands.canvas.view.show()
    qtbot.waitExposed(window)

    def invoke(call):
        assert not window._action_presentation.active
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        assert payload["task_context"]["task_mode"] == mode
        if len(calls) in {1, 3, 5}:
            text = _choice("canvas.query_elements", {})
        else:
            output = payload["tool_conversation"][-1]["result"]["output"]
            queries.append(output["query_ref"])
            if len(calls) == 2:
                text = _choice("canvas.rename_elements", {
                    "query_ref": output["query_ref"], "mode": "prefix", "text": "Reviewed ",
                })
            elif len(calls) == 4:
                assert payload["task_context"]["task_memory"]["decisions"][0]["status"] == "applied"
                text = _choice("canvas.set_elements_visibility", {"query_ref": output["query_ref"], "visible": False})
            else:
                text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово."})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Добавь префикс Reviewed всем рамкам, затем скрой их и проверь результат.")
        qtbot.waitUntil(lambda: window._task_state.phase in {"completed", "failed", "blocked"}
                        and not window.is_chat_busy(), timeout=30000)
        assert window._task_state.phase == "completed", window.store.load_messages(limit=3)
        assert len(calls) == 6 and len(set(queries)) == 3
        assert presented == ["canvas.rename_elements", "canvas.set_elements_visibility"]
        assert commands.history.stack.count() == 2
        assert all(e.name.startswith("Reviewed ") for e in commands.canvas.elements_cache.values())
        assert commands.canvas.hidden_element_ids == set(commands.canvas.elements_cache)
        memory = window.store.load_task_memory()
        assert memory["delegation"]["attempted_actions"] == 2
        assert all(receipt["status"] == "applied" for receipt in memory["delegation"]["receipts"].values())
        assert sum(event["kind"] == "delegated_action_authorized" for event in window.store.iter_timeline()) == 2
        assert commands.history.undo().ok
        assert not commands.canvas.hidden_element_ids
    finally:
        window.close()


def test_stop_during_receipt_presentation_prevents_automatic_model_continuation(
    commands, provider, tmp_path, qtbot,
):
    from PySide6.QtCore import QTimer

    commands.settings.set_setting("ai_agent.action_display_mode", "full")
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("delegated"))
    calls = []

    def invoke(call):
        calls.append(call)
        assert len(calls) <= 2, "Stop must revoke the deferred model continuation"
        if len(calls) == 1:
            text = _choice("canvas.query_elements", {})
        else:
            output = json.loads(call.user_prompt)["tool_conversation"][-1]["result"]["output"]
            text = _choice("canvas.rename_elements", {
                "query_ref": output["query_ref"], "mode": "prefix", "text": "Once ",
            })
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    window._action_presentation.presenter.step_presented.connect(lambda *_: window.stop_task())
    window.resize(900, 720)
    window.show()
    commands.canvas.view.show()
    qtbot.waitExposed(window)
    try:
        window.submit_task_text("Переименуй рамки и проверь результат.")
        qtbot.waitUntil(lambda: window._task_state.phase == "cancelled" and not window.is_chat_busy(),
                        timeout=10000)
        drained = []
        QTimer.singleShot(0, window, lambda: drained.append(True))
        qtbot.waitUntil(lambda: bool(drained))
        assert len(calls) == 2 and commands.history.stack.count() == 1
        assert all(e.name.startswith("Once ") for e in commands.canvas.elements_cache.values())
        assert window._delegated_execution.grant.revoked_reason == "stopped"
        assert not window._action_presentation.active
    finally:
        window.close()


def test_destructive_proposal_remains_for_user_review(commands, provider, tmp_path, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "confirm")
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("delegated"))
    calls = []

    def invoke(call):
        calls.append(call)
        if len(calls) == 1:
            text = _choice("canvas.query_elements", {})
        else:
            output = json.loads(call.user_prompt)["tool_conversation"][-1]["result"]["output"]
            text = _choice("canvas.delete_elements", {"query_ref": output["query_ref"]})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Проверь разметку.")
        qtbot.waitUntil(lambda: not window.is_chat_busy() and len(calls) == 2, timeout=10000)
        assert window._task_state.phase == "awaiting_confirmation"
        assert commands.history.stack.count() == 0
        assert len(commands.canvas.elements_cache) == 4
        assert not window._delegated_execution.grant.revoked_reason
    finally:
        window.close()


def test_full_access_keeps_receipts_past_64_and_enforces_scope_and_time(tmp_path):
    kind = "canvas.rename_elements"
    grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({kind}), permission_mode="full_access")
    args = dict(task_id="task", project_path="", kind=kind, arguments={"text": "Caption"})
    for index in range(65):
        action_id = str(index)
        digest = grant.require(action_id=action_id, **args)
        grant.begin_action(action_id, kind, digest)
        grant.finish_action(action_id, "applied")
    summary = grant.summary()
    assert summary["max_actions"] is None
    assert summary["attempted_actions"] == len(summary["receipts"]) == 65
    assert summary["duration_seconds"] == 3600
    with pytest.raises(ValueError, match="already_attempted"):
        grant.require(action_id="0", **args)
    with pytest.raises(ValueError, match="outside_scope"):
        grant.require(action_id="new", **{**args, "kind": "canvas.delete_elements"})
    grant.created_at -= grant.duration_seconds + 1
    with pytest.raises(ValueError, match="delegation_expired"):
        grant.require(action_id="new", **args)


def test_full_access_counts_only_matching_blocked_attempts(tmp_path):
    kind = "canvas.rename_elements"
    grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({kind}), permission_mode="full_access")
    args = dict(task_id="task", project_path="", kind=kind, arguments={"text": "Caption"})
    for index, status in enumerate(("blocked", "applied", "blocked")):
        digest = grant.require(action_id=str(index), **args)
        grant.begin_action(str(index), kind, digest)
        grant.finish_action(str(index), status)
    with pytest.raises(ValueError, match="repeated_blocker"):
        grant.require(action_id="next", **args)
    grant.require(action_id="next", **{**args, "arguments": {"text": "Changed"}})


def test_lab_limits_can_only_tighten_a_full_access_grant(tmp_path):
    grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({"canvas.rename_elements"}),
                               permission_mode="full_access")
    grant.tighten_limits(max_actions=24, duration_seconds=1200)
    grant.tighten_limits(max_actions=32, duration_seconds=1800)
    assert (grant.max_actions, grant.duration_seconds) == (24, 1200)
    grant.tighten_limits(max_actions=0, duration_seconds=600)
    with pytest.raises(ValueError, match="delegation_action_limit"):
        grant.require(task_id="task", project_path="", action_id="a", kind="canvas.rename_elements", arguments={})


def test_scope_rejects_replay_project_change_revocation_and_save_escape(tmp_path):
    grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({"canvas.create_regions"}))
    args = dict(task_id="task", project_path="", action_id="action", kind="canvas.create_regions", arguments={})
    digest = grant.require(**args)
    grant.begin_action("action", "canvas.create_regions", digest)
    with pytest.raises(ValueError, match="already_attempted"):
        grant.require(**args)
    with pytest.raises(ValueError, match="project_changed"):
        grant.require(**{**args, "action_id": "next", "project_path": str(tmp_path / "foreign.json")})
    with pytest.raises(ValueError, match="outside_scope"):
        grant.accept_saved_project(str(tmp_path.parent / "other.json"))
    grant.finish_action("action", "failed", "test.failure")
    with pytest.raises(ValueError, match="revoked"):
        grant.require(**{**args, "action_id": "next"})


def test_code_review_waits_for_user_without_revoking_delegation(commands, tmp_path, qtbot):
    from ai_agent.chat.contracts import AgentChatRequest

    commands.settings.set_setting("codex_agent.permission_mode", "confirm")
    window = window_for(commands, tmp_path, qtbot)
    request = AgentChatRequest(request_id="code-review-task", session_id=window.store.session_id,
                               text="Create a CV code block")
    delegated = window._delegated_execution
    request = delegated.begin(request, mode="delegated")
    window._task_state.begin(request, {})
    window._task_state.phase = "awaiting_confirmation"
    window._task_state.pending_action_ids = {"code-review"}
    delegated.queue([{"id": "record", "action_kind": "cv.review_pipeline_code",
                      "metadata": {"action_request": {"request_id": "code-review",
                                                       "kind": "cv.review_pipeline_code"}}}])
    delegated.apply_pending()
    assert not delegated.grant.revoked_reason
    assert not delegated.grant.receipts
    assert window._task_state.pending_action_ids == {"code-review"}
    assert window._task_state.phase == "awaiting_confirmation"
    window.stop_task()
    assert delegated.grant.revoked_reason == "stopped"


@pytest.mark.parametrize("permission", ["confirm", "full_access"])
def test_scope_limits_and_owned_save_identity(tmp_path, permission):
    grant = DelegatedTaskGrant("task", "", str(tmp_path), frozenset({"project.save_current"}),
                               permission_mode=permission, max_actions=1)
    path = tmp_path / "project" / "project.json"
    grant.accept_saved_project(str(path))
    args = dict(task_id="task", project_path=str(path), action_id="save", kind="project.save_current", arguments={})
    digest = grant.require(**args)
    grant.begin_action("save", "project.save_current", digest)
    grant.finish_action("save", "applied")
    with pytest.raises(ValueError, match="action_limit"):
        grant.require(**{**args, "action_id": "next"})
    assert Path(grant.project_path) == path


@pytest.mark.parametrize("mode,permission", [("manual", "full_access"), ("delegated", "confirm")])
def test_real_workspace_pauses_for_user_answer_then_resumes_same_goal(
    commands, provider, tmp_path, qtbot, monkeypatch, mode, permission,
):
    from PySide6.QtWidgets import QApplication

    sounds = []
    monkeypatch.setattr(QApplication, "beep", lambda: sounds.append(True))
    commands.settings.set_setting("codex_agent.permission_mode", permission)
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData(mode))
    calls = []

    def invoke(call):
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        if len(calls) == 1:
            text = _choice("agent.request_user_input", {"questions": [
                {"id": "scope", "question": "Какие области сохранить?", "options": [
                    {"id": "all", "label": "Все"}, {"id": "selected", "label": "Выбранные"}]}]})
        else:
            decision = payload["task_context"]["task_memory"]["decisions"][-1]
            assert decision["output"]["response_source"] == "user_ui"
            assert decision["output"]["answers"] == {"scope": "selected"}
            assert payload["task_context"]["task"] == "Уточни объём задачи и продолжи."
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Ответ учтён."})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Уточни объём задачи и продолжи.")
        qtbot.waitUntil(lambda: window._task_interaction._dialog is not None and not window.is_chat_busy(), timeout=10000)
        popup = window._task_interaction._dialog
        assert popup.isVisible() and len(calls) == 1 and sounds == [True]
        assert window._task_state.phase == "awaiting_confirmation"
        assert not window.views.continue_edits_btn.isVisible()
        combo, _field = popup._controls["scope"]
        combo.setCurrentIndex(combo.findData("selected"))
        popup.submit_button.click()
        qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=10000)
        assert len(calls) == 2 and commands.history.stack.count() == 0
        assert not window.runtime.action_router.adapters["user_input"]._pending
        if window._delegated_execution.grant:
            assert window._delegated_execution.grant.revoked_reason == ""
    finally:
        window.close()


def test_manual_user_edits_discard_old_proposal_and_continue_goal(commands, provider, tmp_path, qtbot):
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    calls = []

    def invoke(call):
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        if len(calls) in {1, 3}:
            if len(calls) == 3:
                decision = payload["task_context"]["task_memory"]["decisions"][-1]
                assert decision["decision"] == "user_edited"
                assert decision["kind"] == "canvas.rename_elements"
            text = _choice("canvas.query_elements", {})
        elif len(calls) == 2:
            output = payload["tool_conversation"][-1]["result"]["output"]
            text = _choice("canvas.rename_elements", {"query_ref": output["query_ref"], "mode": "prefix", "text": "Agent "})
        else:
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Продолжено с вашими правками."})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Переименуй рамки и проверь результат.")
        qtbot.waitUntil(lambda: len(calls) == 2 and not window.is_chat_busy(), timeout=10000)
        assert window._delegated_execution.grant is None
        assert window._pending_preview_tokens
        # A human can edit through the existing owner while the Agent is paused.
        element = next(iter(commands.canvas.elements_cache.values()))
        element.name = "Human choice"
        window._task_interaction.continue_with_user_changes()
        assert window._task_state.phase != "awaiting_confirmation", window.views.status_label.text()
        qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=10000)
        assert element.name == "Human choice"
        assert not window.store.load_recoverable_actions()
        assert any(row["status"] == "user_edited" for row in window.store.load_resolved_actions())
        assert commands.history.stack.count() == 0
        assert not window._pending_preview_tokens
        assert len(calls) == 4
    finally:
        window.close()


def test_delegated_known_blocker_returns_to_model_for_replanning(commands, provider, tmp_path, qtbot, monkeypatch):
    from ai_agent.contracts import ActionResult

    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("delegated"))
    original_apply = commands.runtime.apply_action
    rejected = []
    def apply(request):
        if request.kind == "canvas.rename_elements" and not rejected:
            rejected.append(request.request_id)
            return ActionResult.blocked(kind=request.kind, competence="canvas", code="test.retryable", message="Choose another prefix")
        return original_apply(request)
    monkeypatch.setattr(commands.runtime, "apply_action", apply)
    calls = []
    def invoke(call):
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        if len(calls) in {1, 3, 5}:
            if len(calls) == 3:
                assert payload["task_context"]["task_memory"]["decisions"][-1]["status"] == "blocked"
            text = _choice("canvas.query_elements", {})
        elif len(calls) in {2, 4}:
            ref = payload["tool_conversation"][-1]["result"]["output"]["query_ref"]
            text = _choice("canvas.rename_elements", {"query_ref": ref, "mode": "prefix", "text": "First " if len(calls) == 2 else "Fixed "})
        else:
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово."})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))
    provider[0].invoke = invoke
    try:
        window.submit_task_text("Подбери допустимый префикс и переименуй рамки.")
        qtbot.waitUntil(lambda: window._task_state.phase in {"completed", "failed", "blocked"} and not window.is_chat_busy(), timeout=30000)
        assert window._task_state.phase == "completed", window.store.load_messages(limit=2)
        assert len(calls) == 6 and commands.history.stack.count() == 1
        assert all(element.name.startswith("Fixed ") for element in commands.canvas.elements_cache.values())
        assert window._delegated_execution.grant.revoked_reason == ""
    finally:
        window.close()
