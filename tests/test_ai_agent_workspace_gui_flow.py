from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from ai_agent.chat.workspace_state import AgentWorkspaceState
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import (
    ActionResult,
    ActionStatus,
)
from ai_agent.ui.workspace import AgentWorkspaceWindow

_APP = QApplication.instance() or QApplication([])


class _FakeSettingsManager:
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
    def __init__(self):
        self.settings_manager = _FakeSettingsManager()
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.applied_requests = []
        self.reverted_tokens = []
        self.history_store = None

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


def _build_context_snapshot(subject_id: str = "node_1"):
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element",
        subject_id=subject_id,
        project_path="",
        metadata=None,
    )


def test_workspace_restart_recovery_shows_confirmation_card_without_auto_apply(
    tmp_path,
):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="recoverable_session",
        mirror_project_history=False,
    )
    store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "blocked",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Requires confirmation",
            "error_code": "agent.confirmation_required",
            "metadata": {
                "phase": "proposed_action",
                "requires_confirmation": True,
                "action_request": {
                    "kind": "canvas.rename_selected_element",
                    "input_payload": {"new_name": "Recovered"},
                    "request_id": "recover_request",
                },
            },
        }
    )

    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot(),
        store=store,
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace_state.json"),
    )

    assert "Восстановлены действия" in window.views.status_label.text()
    assert runtime.applied_requests == []
    assert window.views.actions_list.card_count() == 1
    card = window.views.actions_list.card_at(0)
    assert card.apply_btn.text() == "Подтвердить"
    assert card.reject_btn.isEnabled()
    window.close()


def test_workspace_context_switch_updates_model_role_and_image_controls(tmp_path, qtbot):
    context = _build_context_snapshot()
    window = AgentWorkspaceWindow(
        runtime=_FakeWorkspaceActionRuntime(),
        context=context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="role_switch"),
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace_state.json"),
    )
    qtbot.addWidget(window)
    assert window.views.llm_model_selector._role == "agent"
    assert not window.views.frame_attachment.isHidden()

    window.set_invocation_context(replace(context, competence="model_training"))
    assert window.views.llm_model_selector._role == "model_training"
    assert window.views.frame_attachment.isHidden()

    window.set_invocation_context(context)
    assert window.views.llm_model_selector._role == "agent"
    assert not window.views.frame_attachment.isHidden()


def test_workspace_window_restores_and_saves_active_tab_and_session(
    tmp_path,
    monkeypatch,
):
    sessions_root = tmp_path / "sessions"
    state_path = tmp_path / "workspace_state.json"
    runtime = _FakeWorkspaceActionRuntime()

    monkeypatch.setattr(
        "ai_agent.chat.workspace_store.default_sessions_root",
        lambda: sessions_root,
    )

    persisted_store = AgentWorkspaceStore(
        sessions_root=sessions_root,
        session_id="persisted_session",
        mirror_project_history=False,
    )
    persisted_store.ensure_session({"surface": "workspace"})

    state_store = AgentWorkspaceStateStore(state_path)
    state_store.save(
        AgentWorkspaceState(
            selected_session_id="persisted_session",
            active_tab="actions",
        )
    )

    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot(),
        state_store=state_store,
    )

    assert window.store.session_id == "persisted_session"
    assert window.views.tabs.currentIndex() == 2

    window.views.tabs.setCurrentWidget(window.views.artifacts_view)
    window.close()

    restored = state_store.load()
    assert restored.selected_session_id == "persisted_session"
    assert restored.active_tab == "artifacts"
