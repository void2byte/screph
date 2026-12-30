from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ai_agent import (
    ActionRiskLevel,
    ActionResult,
    ActionStatus,
    AgentResponse,
    AgentWorkspaceStore,
    ProposedAction,
    build_default_action_registry,
)
from ai_agent.permissions import AgentPolicy
from ai_agent.ui.action_card import AgentActionRecordCard
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.dialogue_list_support import shown_rows
from tests.settings_test_double import SettingsPatchTestDouble

_APP = QApplication.instance() or QApplication([])


def _wait_until(predicate, *, timeout_ms=5000, interval_ms=10):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        _APP.processEvents()
        if predicate():
            return True
        _APP.processEvents()
        time.sleep(interval_ms / 1000.0)
    _APP.processEvents()
    return bool(predicate())


def _wait_for_workspace_idle(window):
    return _wait_until(
        lambda: not window.is_chat_busy()
        and not getattr(window, "_pending_chat_turns", {})
    )


class _FakeSettingsManager(SettingsPatchTestDouble):
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value

    def set_setting(self, key, value):
        self.values[key] = value
        return True

    def update_settings(self, values):
        self.values.update(values)
        return True


class _FakeWorkspaceActionRuntime:
    _attachments = {}

    def __init__(self):
        self.settings_manager = _FakeSettingsManager()
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.applied_requests = []
        self.previewed_requests = []
        self.reverted_tokens = []
        self.history_store = None
        self._attachments = {}
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(),
            policy=AgentPolicy(),
            adapters={},
        )

    def preview_action(self, request):
        self.previewed_requests.append(request)
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind=request.kind,
            competence="canvas",
            message="Preview repeated in workspace.",
            preview_payload=dict(request.input_payload),
            preview_token="preview-token-after-restart",
            requires_confirmation=True,
        )

    def apply_action(self, request):
        self.applied_requests.append(request)
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=request.kind,
            competence="canvas",
            message="Applied from workspace.",
            output_payload={
                "revert_token": {
                    "version": 1,
                    "adapter_key": "selector_canvas",
                    "kind": request.kind,
                    "operation": "fake_revert",
                }
            },
        )

    def revert_action(
        self,
        revert_token,
        *,
        context=None,
        confirmed=True,
        request_id="",
    ):
        self.reverted_tokens.append(
            {
                "token": dict(revert_token),
                "context": context,
                "confirmed": confirmed,
                "request_id": request_id,
            }
        )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=str(revert_token.get("kind") or "agent.revert"),
            competence="canvas",
            message="Reverted from workspace.",
            output_payload={"reverted_ids": ["node_1"]},
        )


class _FakeProposedActionsRuntime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.settings_manager.set_setting("codex_agent.permission_mode", "confirm")
        self.action_router.policy = AgentPolicy(codegen_review_enabled=False)

    def accept_user_task(self, text, *, source, context=None):
        del text, source, context
        return AgentResponse(
            answer="Нашел два возможных действия.",
            proposed_actions=(
                ProposedAction(
                    action_id="prop_confirm",
                    kind="canvas.rename_selected_element",
                    competence="canvas",
                    human_title="Переименовать элемент",
                    human_summary="Переименовать выбранный элемент.",
                    input_payload={"new_name": "Confirmed"},
                    preview_token="preview-token-confirmed",
                    risk_level=ActionRiskLevel.LOW,
                    permission_required=True,
                ),
                ProposedAction(
                    action_id="prop_direct",
                    kind="updates.open_settings",
                    competence="updates",
                    human_title="Открыть настройки обновлений",
                    human_summary="Открыть страницу настроек обновлений.",
                    input_payload={"page": "updates"},
                    preview_payload={
                        "artifact_refs": [
                            {
                                "id": "settings_preview",
                                "kind": "ui_state",
                                "label": "Settings preview",
                                "uri": "screph://settings/updates",
                                "metadata": {
                                    "description": "Preview route for settings handoff."
                                },
                            }
                        ]
                    },
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
                ProposedAction(
                    action_id="prop_policy_disabled",
                    kind="codegen.review_result",
                    competence="codegen",
                    human_title="Проверить результат Screph Code",
                    human_summary="Review отключен в настройках ассистента.",
                    input_payload={"result_id": "demo"},
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
            ),
        )


def _build_context_snapshot(
    subject_id: str = "node_1",
    *,
    project_path: str = "",
):
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element",
        subject_id=subject_id,
        project_path=project_path,
        metadata=None,
    )


def test_agent_workspace_action_record_card_emits_actions():
    preview_record = {
        "id": "act_preview",
        "action_kind": "canvas.rename_selected_element",
        "status": "preview",
        "metadata": {
            "action_request": {
                "kind": "canvas.rename_selected_element",
                "input_payload": {"new_name": "Button"},
            }
        },
    }
    apply_requests = []
    card = AgentActionRecordCard()
    card.apply_requested.connect(apply_requests.append)
    card.show_record(preview_record)

    assert card.apply_btn.isEnabled()
    assert not card.revert_btn.isVisible()
    card.apply_btn.click()
    assert apply_requests[0]["id"] == "act_preview"

    applied_record = {
        "id": "act_applied",
        "action_kind": "canvas.rename_selected_element",
        "status": "applied",
        "metadata": {
            "revert_token": {
                "adapter_key": "selector_canvas",
                "kind": "canvas.rename_selected_element",
            }
        },
    }
    revert_requests = []
    card.revert_requested.connect(revert_requests.append)
    card.show_record(applied_record)

    assert not card.apply_btn.isVisible()
    assert card.revert_btn.isEnabled()
    card.revert_btn.click()
    assert revert_requests[0]["id"] == "act_applied"

    approval_record = {
        "id": "act_blocked",
        "action_kind": "canvas.rename_selected_element",
        "status": "blocked",
        "error_code": "agent.confirmation_required",
        "metadata": {
            "action_request": {
                "kind": "canvas.rename_selected_element",
                "input_payload": {"new_name": "Button"},
            }
        },
    }
    approve_requests = []
    reject_requests = []
    card.approve_requested.connect(approve_requests.append)
    card.reject_requested.connect(reject_requests.append)
    card.show_record(approval_record)

    assert card.apply_btn.isEnabled()
    assert card.apply_btn.text() == "Применить"
    assert card.reject_btn.isEnabled()
    assert not card.revert_btn.isVisible()
    card.apply_btn.click()
    card.reject_btn.click()
    assert approve_requests[0]["id"] == "act_blocked"
    assert reject_requests[0]["id"] == "act_blocked"


def test_workspace_action_cards_apply_and_revert_records_results(tmp_path):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_actions",
    )
    preview_record = store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "preview",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Rename selected element",
            "metadata": {
                "action_request": {
                    "kind": "canvas.rename_selected_element",
                    "input_payload": {"new_name": "Button"},
                    "request_id": "preview_request",
                }
            },
        }
    )
    context = _build_context_snapshot(subject_id="node_1")
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )
    assert window.context.session_id == store.session_id

    window.views.actions_list.card_at(0).apply_btn.click()

    assert runtime.applied_requests[0].kind == "canvas.rename_selected_element"
    assert runtime.applied_requests[0].input_payload == {"new_name": "Button"}
    assert runtime.applied_requests[0].confirmed is True
    assert runtime.applied_requests[0].context.subject_id == context.subject_id
    assert runtime.applied_requests[0].context.session_id == store.session_id
    actions = store.load_actions(limit=10)
    assert len(actions) == 2
    apply_record = actions[-1]
    assert apply_record["status"] == "applied"
    assert apply_record["metadata"]["source_action_record_id"] == preview_record["id"]
    assert apply_record["metadata"]["phase"] == "apply"
    assert apply_record["metadata"]["revert_token"]["operation"] == "fake_revert"
    assert window.views.actions_list.card_count() == 2

    window.views.actions_list.card_at(1).revert_btn.click()

    assert runtime.reverted_tokens[0]["token"]["operation"] == "fake_revert"
    assert (
        runtime.reverted_tokens[0]["context"].session_id
        == store.session_id
    )
    assert (
        runtime.reverted_tokens[0]["context"].subject_id
        == context.subject_id
    )
    actions = store.load_actions(limit=10)
    assert len(actions) == 3
    assert actions[-1]["metadata"]["phase"] == "revert"
    assert actions[-1]["metadata"]["source_action_record_id"] == apply_record["id"]
    decisions = store.load_decision_records(limit=10)
    assert [record["metadata"]["phase"] for record in decisions] == ["apply", "revert"]
    assert decisions[0]["action_id"] == apply_record["id"]
    assert decisions[1]["action_id"] == actions[-1]["id"]
    messages = store.load_messages(limit=10)
    assert [message["role"] for message in messages] == ["assistant", "assistant"]
    timeline = store.load_timeline(limit=10)
    assert [event["kind"] for event in timeline] == [
        "action_apply_result",
        "action_revert_result",
    ]


def test_history_combines_message_search_and_optional_cross_project_diagnostics(tmp_path, qtbot):
    sessions_root = tmp_path / "sessions"
    other_store = AgentWorkspaceStore(
        sessions_root=sessions_root,
        session_id="other_session",
    )
    other_store.ensure_session({"surface": "cv", "competence": "cv"})
    other_store.append_message(role="assistant", content="CV состояние")

    current_store = AgentWorkspaceStore(
        sessions_root=sessions_root,
        session_id="current_session",
    )
    current_store.ensure_session({"surface": "selector", "competence": "canvas"})
    current_store.append_message(role="user", content="Проверь окно")
    current_store.append_message(role="assistant", content="Alpha login button")
    current_store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "preview",
            "summary": "Rename alpha login button",
        }
    )
    window = AgentWorkspaceWindow(
        runtime=_FakeWorkspaceActionRuntime(),
        context=_build_context_snapshot(subject_id="node_1"),
        store=current_store,
    )

    qtbot.addWidget(window)
    window.show()
    panel = window.views.history_panel
    records = panel.support.records
    assert panel.support.isHidden() and not hasattr(window.views, "sessions_view")
    assert [window.views.tabs.tabText(i) for i in range(window.views.tabs.count())] == [
        "Чат", window.views.tabs.tabText(1), "Действия", "Хронология", "Контекст", "Артефакты", "Настройки"]
    window.views.support_button.click()
    assert "current_session" in records.toPlainText()
    assert "other_session" not in records.toPlainText()
    panel.support.all_projects.click()
    assert "other_session" in records.toPlainText()
    panel.search_button.click()
    panel.search.setText("login alpha")
    panel.search.returnPressed.emit()
    qtbot.waitUntil(lambda: "Фрагмент совпадения" in records.toPlainText(), timeout=10000)
    assert "current_session" in records.toPlainText()
    assert "other_session" not in records.toPlainText()
    text, = shown_rows(panel).values()
    assert "Alpha login button" in text and "current_session" not in text
    panel.search.setText("CV состояние")
    qtbot.waitUntil(lambda: "other_session" in records.toPlainText(), timeout=10000)
    assert not shown_rows(panel)  # Another scope is available only in the read-only records.
    panel.support.close()
    panel.search.clear()
    assert window.store is current_store


def test_workspace_action_cards_approve_and_reject_confirmation_records(tmp_path):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_approvals",
    )
    blocked_record = store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "blocked",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Requires confirmation",
            "error_code": "agent.confirmation_required",
            "metadata": {
                "action_request": {
                    "kind": "canvas.rename_selected_element",
                    "input_payload": {"new_name": "Confirmed"},
                    "request_id": "blocked_request",
                }
            },
        }
    )
    context = _build_context_snapshot(subject_id="node_1")
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )

    window.views.actions_list.card_at(0).apply_btn.click()

    assert runtime.applied_requests[0].confirmed is True
    assert runtime.applied_requests[0].input_payload == {"new_name": "Confirmed"}
    assert runtime.applied_requests[0].preview_token == ""
    actions = store.load_actions(limit=10)
    assert [action["status"] for action in actions] == [
        "blocked",
        "approved",
        "applied",
    ]
    assert actions[1]["metadata"]["phase"] == "approval"
    assert actions[1]["metadata"]["decision"] == "approved"
    assert actions[1]["metadata"]["source_action_record_id"] == blocked_record["id"]
    assert actions[2]["metadata"]["phase"] == "approve_apply"
    assert actions[2]["metadata"]["source_action_record_id"] == actions[1]["id"]
    approval_decisions = store.load_decision_records(limit=10)
    assert [record["status"] for record in approval_decisions] == [
        "approved",
        "applied",
    ]
    assert approval_decisions[0]["metadata"]["phase"] == "approval"
    assert approval_decisions[1]["metadata"]["phase"] == "approve_apply"
    timeline = store.load_timeline(limit=10)
    assert [event["kind"] for event in timeline] == [
        "action_approval_decision",
        "action_approve_apply_result",
    ]

    reject_runtime = _FakeWorkspaceActionRuntime()
    reject_store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_reject",
    )
    reject_store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "blocked",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Requires confirmation",
            "error_code": "agent.confirmation_required",
            "metadata": {
                "action_request": {
                    "kind": "canvas.rename_selected_element",
                    "input_payload": {"new_name": "Rejected"},
                }
            },
        }
    )
    reject_window = AgentWorkspaceWindow(
        runtime=reject_runtime,
        context=context,
        store=reject_store,
    )

    reject_window.views.actions_list.card_at(0).reject_btn.click()

    assert reject_runtime.applied_requests == []
    rejected_actions = reject_store.load_actions(limit=10)
    assert [action["status"] for action in rejected_actions] == [
        "blocked",
        "rejected",
    ]
    assert rejected_actions[1]["metadata"]["decision"] == "rejected"
    rejected_decisions = reject_store.load_decision_records(limit=10)
    assert len(rejected_decisions) == 1
    assert rejected_decisions[0]["status"] == "rejected"
    assert rejected_decisions[0]["metadata"]["phase"] == "approval"
    assert reject_store.load_timeline(limit=10)[0]["kind"] == (
        "action_approval_decision"
    )


def test_workspace_restart_requires_new_preview_before_apply(tmp_path):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_restart_preview",
    )
    store.append_action_record(
        {
            "action_kind": "cv.patch_graph_spec",
            "status": "blocked",
            "surface": "cv",
            "competence": "cv",
            "summary": "Persisted CV proposal",
            "error_code": "agent.confirmation_required",
            "metadata": {
                "action_request": {
                    "kind": "cv.patch_graph_spec",
                    "input_payload": {"operations": [{"op": "auto_layout"}]},
                    "request_id": "persisted-request",
                    "preview_token_digest": "sha256:persisted-only",
                }
            },
        }
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot(),
        store=store,
    )

    recovered_card = window.views.actions_list.card_at(0)
    assert recovered_card.apply_btn.text() == "Подготовить заново"
    recovered_card.apply_btn.click()

    assert len(runtime.previewed_requests) == 1
    assert runtime.previewed_requests[0].confirmed is False
    assert runtime.applied_requests == []
    actions = store.load_actions(limit=10)
    assert [action["status"] for action in actions] == [
        "blocked",
        "preview",
    ]
    assert all(action["status"] != "approved" for action in actions)
    assert window.views.actions_list.card_at(1).apply_btn.text() == "Применить"

    window.views.actions_list.card_at(1).apply_btn.click()

    assert len(runtime.applied_requests) == 1
    assert (
        runtime.applied_requests[0].preview_token
        == "preview-token-after-restart"
    )
    actions = store.load_actions(limit=10)
    assert [action["status"] for action in actions] == [
        "blocked",
        "preview",
        "applied",
    ]


def test_workspace_context_change_immediately_marks_pending_preview_stale(
    tmp_path,
):
    runtime = _FakeProposedActionsRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_context_invalidation",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot(subject_id="node_1"),
        store=store,
    )
    window.submit_task_text("предложи действия")
    assert _wait_for_workspace_idle(window)
    assert window.views.actions_list.card_at(0).apply_btn.text() == "Применить"

    window.set_invocation_context(
        _build_context_snapshot(subject_id="node_2")
    )

    assert (
        window.views.actions_list.card_at(0).apply_btn.text()
        == "Подготовить заново"
    )


def test_workspace_links_response_proposed_actions_to_action_cards(tmp_path):
    runtime = _FakeProposedActionsRuntime()
    project_path = tmp_path / "project" / "demo.screph"
    project_path.parent.mkdir(parents=True)
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_proposed_actions",
    )
    context = _build_context_snapshot(
        subject_id="node_1",
        project_path=str(project_path),
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )
    assert window.context.session_id == store.session_id

    window.submit_task_text("предложи действия")
    assert _wait_for_workspace_idle(window)

    messages = store.load_messages(limit=10)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    actions = store.load_actions(limit=10)
    assert [action["action_kind"] for action in actions] == [
        "canvas.rename_selected_element",
        "updates.open_settings",
        "codegen.review_result",
    ]
    assert [action["status"] for action in actions] == [
        "blocked",
        "preview",
        "blocked",
    ]
    assert actions[0]["error_code"] == "agent.confirmation_required"
    assert actions[0]["metadata"]["phase"] == "proposed_action"
    assert actions[0]["metadata"]["proposed_action"]["action_id"] == "prop_confirm"
    assert actions[0]["metadata"]["action_request"]["input_payload"] == {
        "new_name": "Confirmed"
    }
    assert "preview_token" not in actions[0]["metadata"]["action_request"]
    assert actions[0]["metadata"]["action_request"][
        "preview_token_digest"
    ].startswith("sha256:")
    assert "preview_token" not in actions[0]["metadata"]["proposed_action"]
    assert actions[0]["metadata"]["proposed_action"][
        "preview_token_digest"
    ].startswith("sha256:")
    persisted_session = "\n".join(
        path.read_text(encoding="utf-8")
        for path in store.paths.session_dir.rglob("*")
        if path.is_file()
    )
    assert "preview-token-confirmed" not in persisted_session
    persisted_project_mirror = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (project_path.parent / ".screph_ai_assistant").rglob("*")
        if path.is_file()
    )
    assert "preview-token-confirmed" not in persisted_project_mirror
    assert actions[1]["metadata"]["requires_confirmation"] is False
    assert actions[2]["error_code"] == "agent.policy_disabled"
    assert actions[2]["metadata"]["policy_gate"] == "codegen_review"
    refs = store.load_artifact_refs(limit=10)
    assert [ref["id"] for ref in refs] == ["settings_preview"]
    assert refs[0]["source"] == "action"
    assert refs[0]["metadata"]["source_path"] == (
        "metadata.preview_payload.artifact_refs"
    )
    artifacts_text = window.views.artifacts_view.toPlainText()
    assert "Settings preview" in artifacts_text
    assert "screph://settings/updates" in artifacts_text
    assert window.views.actions_list.card_count() == 3
    assert window.views.actions_list.card_at(0).apply_btn.text() == "Применить"
    assert window.views.actions_list.card_at(1).apply_btn.text() == "Применить"
    assert "codegen_review" in window.views.actions_list.card_at(2).policy_label.text()
    assert not window.views.actions_list.card_at(2).apply_btn.isVisible()
    timeline = store.load_timeline(limit=10)
    assert [event["kind"] for event in timeline] == [
        "user_message",
        "agent_response",
        "action_proposed",
        "action_proposed",
        "action_proposed",
    ]

    window.views.actions_list.card_at(0).apply_btn.click()
    window.views.actions_list.card_at(1).apply_btn.click()

    assert [request.kind for request in runtime.applied_requests] == [
        "canvas.rename_selected_element",
        "updates.open_settings",
    ]
    assert runtime.applied_requests[0].confirmed is True
    assert runtime.applied_requests[1].confirmed is True
    assert runtime.applied_requests[0].preview_token == "preview-token-confirmed"
    assert (
        runtime.applied_requests[0].context.session_id
        == store.session_id
    )
    actions = store.load_actions(limit=10)
    assert [action["status"] for action in actions] == [
        "blocked",
        "preview",
        "blocked",
        "approved",
        "applied",
        "applied",
    ]
    assert actions[3]["metadata"]["decision"] == "approved"
    assert actions[4]["metadata"]["phase"] == "approve_apply"
    assert actions[5]["metadata"]["phase"] == "apply"
