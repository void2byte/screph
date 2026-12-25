"""CV tools use the real parameter editor, owner schemas and Qt dispatcher."""

from dataclasses import replace
import json
from types import SimpleNamespace
from pathlib import Path

import pytest
from PySide6.QtCore import QThread, QTranslator
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from tests.test_ai_agent_cv_param_patch_routes import _SettingsManager
from tests.test_ai_agent_request_execution import provider as provider_fixture

provider = provider_fixture


@pytest.fixture
def cv(qtbot, tmp_path):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.settings_manager = _SettingsManager({"ai_agent.enabled": True})
    panel._method_params_by_mode = {}
    panel.method_params_editor = MethodParamsEditor(panel, include_auto_tune=False)
    panel.method_params_editor.set_mode("Edges")
    panel.method_params_editor.apply_external_params(
        {"threshold1": 10, "threshold2": 120}
    )
    runtime = AIAgentRuntime(
        settings_manager=panel.settings_manager,
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl", mirror_project_history=False
        ),
    )
    runtime.attach("cv", panel)
    context = AgentContextSnapshot(
        source="cv", competence="cv", session_id="cv-tools"
    )
    return SimpleNamespace(
        panel=panel, editor=panel.method_params_editor, runtime=runtime, context=context
    )


def read(cv):
    result = cv.runtime.apply_action(
        ActionRequest("cv.explain_method", context=cv.context)
    )
    assert result.status == ActionStatus.APPLIED, result
    return result.output_payload["method_parameters"]


def proposal(cv, patch=None):
    state = read(cv)
    request = ActionRequest(
        "cv.apply_param_patch",
        context=cv.context,
        input_payload={
            "patch": patch or {"threshold1": 40},
            "expected_revision": state["revision"],
        },
    )
    result = cv.runtime.preview_action(request)
    assert result.status == ActionStatus.PREVIEW and result.preview_token, result
    return replace(request, confirmed=True, preview_token=result.preview_token), result


def test_read_schema_preview_apply_verified_and_guarded_revert(cv):
    state = read(cv)
    assert state["source"] == "cv.method_parameters"
    assert (
        state["editable_patch_schema"]["properties"]["threshold1"]["type"] == "integer"
    )
    request, preview = proposal(cv)
    assert cv.editor.get_params()["threshold1"] == 10
    assert preview.preview_payload["before_revision"] == state["revision"]
    applied = cv.runtime.apply_action(request)
    assert applied.status == ActionStatus.APPLIED, applied
    assert cv.editor.get_params()["threshold1"] == 40
    assert cv.panel._method_params_by_mode["general:Edges"]["threshold1"] == 40
    evidence = applied.output_payload["verification"]
    assert evidence["status"] == "verified"
    assert evidence["before_revision"] != evidence["after_revision"]
    assert read(cv)["revision"] == evidence["after_revision"]
    repeated = cv.runtime.apply_action(request)
    assert repeated.error_code == "agent.cv.preview_token_invalid"
    reverted = cv.runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status == ActionStatus.APPLIED, reverted
    assert cv.editor.get_params()["threshold1"] == 10


def test_ocr_language_is_editable_without_exposing_file_parameters(cv):
    cv.editor.set_mode("Text / OCR")
    state = read(cv)
    assert "language" in state["editable_patch_schema"]["properties"]
    request, _ = proposal(cv, {"language": "eng"})
    applied = cv.runtime.apply_action(request)
    assert applied.status == ActionStatus.APPLIED, applied
    assert cv.editor.get_params()["language"] == "eng"
    for invalid in ("../../eng", "eng --psm 3", "a" * 33):
        state = read(cv)
        rejected = cv.runtime.preview_action(ActionRequest(
            "cv.apply_param_patch", context=cv.context,
            input_payload={"patch": {"language": invalid}, "expected_revision": state["revision"]}))
        assert rejected.status != ActionStatus.PREVIEW
        assert cv.editor.get_params()["language"] == "eng"
    cv.editor.set_mode("Template-Match")
    assert "template_path" not in read(cv)["editable_patch_schema"]["properties"]


@pytest.mark.parametrize(
    "change", ["value", "mode", "owner", "arguments", "context", "discard"]
)
def test_preview_cannot_overwrite_changes_or_cross_another_owner(cv, change, qtbot):
    request, _ = proposal(cv)
    if change == "value":
        cv.editor.apply_external_params({"threshold2": 130})
    elif change == "mode":
        cv.editor.set_mode("AdaptiveThreshold")
    elif change == "owner":
        replacement = MethodParamsEditor(cv.panel, include_auto_tune=False)
        replacement.set_mode("Edges")
        cv.panel.method_params_editor = replacement
    elif change == "arguments":
        request = replace(
            request,
            input_payload={**request.input_payload, "patch": {"threshold1": 50}},
        )
    elif change == "context":
        request = replace(
            request, context=replace(cv.context, session_id="another-task")
        )
    else:
        cv.runtime.discard_preview_token(request.preview_token, adapter_key="cv")
    editor = cv.panel.method_params_editor
    before = (editor.get_mode(), editor.get_params())
    result = cv.runtime.apply_action(request)
    assert result.status == ActionStatus.BLOCKED, result
    assert (editor.get_mode(), editor.get_params()) == before


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown_key": 40},
        {"threshold1": -1},
        {"threshold1": True},
        {"threshold1": 5.5},
    ],
)
def test_invalid_method_values_never_reach_editor(cv, patch):
    before = cv.editor.get_params()
    result = cv.runtime.preview_action(
        ActionRequest("cv.apply_param_patch", input_payload={"patch": patch})
    )
    assert result.status == ActionStatus.FAILED
    assert result.error_code == "agent.cv.invalid_param_patch"
    assert not result.preview_token and cv.editor.get_params() == before


@pytest.mark.parametrize(
    "failure",
    ["partial_exception", "unrelated_change", "ignored_patch", "rollback_failure"],
)
def test_apply_verifies_all_values_and_reports_compensation(cv, monkeypatch, failure):
    before = cv.editor.get_params()
    request, _ = proposal(cv)
    original = cv.editor.apply_external_params
    calls = []

    def apply(values):
        calls.append(values)
        if len(calls) > 1:
            if failure == "rollback_failure":
                raise RuntimeError("restore rejected")
            return original(values)
        if failure == "ignored_patch":
            return
        original(values)
        if failure == "unrelated_change":
            original({"threshold2": 130})
        else:
            raise RuntimeError("partial apply failed")

    monkeypatch.setattr(cv.editor, "apply_external_params", apply)
    result = cv.runtime.apply_action(request)
    assert result.status == ActionStatus.FAILED
    assert result.error_code == "agent.cv.param_patch_apply_failed"
    assert result.output_payload["verification"]["rollback_verified"] == (
        failure != "rollback_failure"
    )
    assert "revert_token" not in result.output_payload
    if failure != "rollback_failure":
        assert cv.editor.get_params() == before
        assert cv.panel._method_params_by_mode["general:Edges"] == before


def test_revert_does_not_overwrite_later_manual_edit(cv):
    request, _ = proposal(cv)
    applied = cv.runtime.apply_action(request)
    cv.editor.apply_external_params({"threshold2": 180})
    before = cv.editor.get_params()
    result = cv.runtime.revert_action(applied.output_payload["revert_token"])
    assert result.status == ActionStatus.BLOCKED
    assert cv.editor.get_params() == before


@pytest.mark.parametrize(
    "locale,expected",
    [
        ("en_US", "CV parameters changed and checked: threshold1."),
        ("zh_CN", "CV 参数已更改并检查：threshold1。"),
    ],
)
def test_locale_change_preserves_preview_and_translates_verified_result(
    cv, locale, expected
):
    request, _ = proposal(cv)
    revision = read(cv)["revision"]
    translator = QTranslator()
    path = Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"
    assert translator.load(str(path))
    app = QApplication.instance()
    app.installTranslator(translator)
    try:
        cv.editor.retranslate_ui()
        assert read(cv)["revision"] == revision
        result = cv.runtime.apply_action(request)
        assert result.status == ActionStatus.APPLIED, result
        assert result.message == expected
    finally:
        app.removeTranslator(translator)


def test_model_patch_requires_its_own_fresh_method_read_and_opt_in(cv):
    request = AgentChatRequest("cv-request", "cv-tools", "Увеличь threshold1")
    session = cv.runtime.create_tool_session(request, cv.context)
    schema = next(
        tool["input_schema"]
        for tool in session.catalog
        if tool["name"] == "cv.apply_param_patch"
    )
    assert "expected_revision" in schema["required"]
    outside = read(cv)
    args = {"patch": {"threshold1": 40}, "expected_revision": outside["revision"]}
    assert (
        session.invoke("cv.apply_param_patch", args).payload["error_code"]
        == "agent.cv.method_read_required"
    )
    assert (
        session.invoke(
            "cv.apply_param_patch", {**args, "expected_revision": []}
        ).payload["status"]
        == "blocked"
    )
    inside = session.invoke("cv.explain_method", {})
    args["expected_revision"] = inside.payload["output"]["method_parameters"][
        "revision"
    ]
    cv.editor.apply_external_params({"threshold2": 130})
    stale = session.invoke("cv.apply_param_patch", args)
    assert stale.payload["error_code"] == "agent.cv.param_patch_stale"
    inside = session.invoke("cv.explain_method", {})
    args["expected_revision"] = inside.payload["output"]["method_parameters"][
        "revision"
    ]
    prepared = session.invoke("cv.apply_param_patch", args)
    assert len(prepared.proposed_actions) == 1
    cv.panel.settings_manager.values["ai_agent.competencies.cv.enabled"] = False
    action = prepared.proposed_actions[0]
    blocked = cv.runtime.apply_action(
        ActionRequest(
            action["kind"],
            action["input_payload"],
            cv.context,
            confirmed=True,
            preview_token=action["preview_token"],
        )
    )
    assert blocked.error_code == "agent.competence_disabled"
    cv.panel.settings_manager.values["ai_agent.competencies.cv.enabled"] = True
    session.cancel()
    assert cv.editor.get_params()["threshold1"] == 10


def test_workspace_cv_read_confirm_verify_resume(cv, provider, tmp_path, qtbot):
    # This test supplies a Custom engine transport; the user's/native default
    # must not launch a different backend or bypass the in-process fixture.
    cv.runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(
        runtime=cv.runtime,
        context=cv.context,
        store=AgentWorkspaceStore(
            sessions_root=tmp_path / "sessions",
            session_id="cv-tools",
            mirror_project_history=False,
        ),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"),
    )
    qtbot.addWidget(window)
    calls = []

    def invoke(call):
        assert QThread.currentThread() != QApplication.instance().thread()
        calls.append(call)
        payload = json.loads(call.user_prompt)
        if len(calls) in {1, 3}:
            if len(calls) == 3:
                memory = payload["task_context"]["task_memory"]
                fact = memory["observations"][0]
                assert fact["source"] == "cv.method_parameters"
                assert fact["value"]["parameters"]["threshold1"] == 10
                assert fact["freshness"] == "requires_refresh"
                assert fact["invalidation_reason"] == "action_applied"
                receipt = memory["decisions"][0][
                    "output"
                ]
                assert receipt["verification"]["status"] == "verified"
                assert receipt["verification"]["source"] == "cv.method_parameters"
            answer = {
                "type": "tool",
                "tool": "cv.explain_method",
                "arguments": "{}",
                "answer": "",
            }
        elif len(calls) == 2:
            method = payload["tool_conversation"][-1]["result"]["output"][
                "method_parameters"
            ]
            assert method["params"]["threshold1"] == 10
            answer = {
                "type": "tool",
                "tool": "cv.apply_param_patch",
                "answer": "",
                "arguments": json.dumps(
                    {
                        "expected_revision": method["revision"],
                        "patch": {"threshold1": 40},
                    }
                ),
            }
        else:
            method = payload["tool_conversation"][-1]["result"]["output"][
                "method_parameters"
            ]
            assert method["params"]["threshold1"] == 40
            answer = {
                "type": "answer",
                "tool": "",
                "arguments": "{}",
                "answer": "Порог изменён на 40; остальные параметры сохранены.",
            }
        return LLMInvokeResponse(
            json.dumps(answer),
            call.profile_id,
            call.model_id,
            usage=LLMUsage(20, 10, 30),
        )

    provider[0].invoke = invoke
    window.submit_task_text("Установи threshold1=40; остальные параметры сохрани.")
    qtbot.waitUntil(
        lambda: not window.is_chat_busy() and not window._pending_chat_turns,
        timeout=10000,
    )
    assert (
        window._task_state.phase == "awaiting_confirmation"
    ), window.store.load_messages(limit=1)
    assert cv.editor.get_params()["threshold1"] == 10
    prepared = next(
        record
        for record in window.store.load_actions(limit=20)
        if record["metadata"].get("phase") == "proposed_action"
    )
    window._approve_action_record(prepared)
    qtbot.waitUntil(
        lambda: window._task_state.phase in {"completed", "blocked", "failed"}
        and not window.is_chat_busy(),
        timeout=10000,
    )
    assert window._task_state.phase == "completed", window.store.load_messages(limit=1)
    assert len(calls) == 4
    assert cv.editor.get_params()["threshold1"] == 40
    assert cv.editor.get_params()["threshold2"] == 120
    assert (
        window.store.load_task_memory()["decisions"][0]["output"]["verification"][
            "status"
        ]
        == "verified"
    )
    assert window._task_state.usage["total_tokens"] == 120
    facts = window.store.load_task_memory()["observations"]
    assert len(facts) == 1
    assert facts[0]["freshness"] == "observed"
    assert facts[0]["value"]["parameters"]["threshold1"] == 40
    assert facts[0]["revision"] == read(cv)["revision"]
    applied_record = next(
        record for record in window.store.load_actions(limit=20)
        if record["metadata"].get("phase") == "approve_apply"
    )
    window._revert_action_record(applied_record)
    assert cv.editor.get_params()["threshold1"] == 10
    assert window.store.load_task_memory()["observations"][0]["freshness"] == "requires_refresh"
    visible = json.loads(window.views.context_view.toPlainText())["task_memory"]
    assert visible["observations"] == window.store.load_task_memory()["observations"]
