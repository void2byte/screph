from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from ai_agent import (
    ActionRiskLevel,
    ActionResult,
    ActionStatus,
    AgentResponse,
    AgentWorkspaceStore,
    ProposedAction,
    build_default_action_registry,
    build_workspace_chat_request,
    compact_chat_request,
    inspect_workspace_artifact_consent,
)
from ai_agent.permissions import AgentPolicy
from ai_agent.redaction import RedactionPolicy
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.settings_test_double import MutableSettingsTestDouble


_APP = QApplication.instance() or QApplication([])


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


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


class _FakeWorkspaceActionRuntime:
    def __init__(self):
        self.settings_manager = _SettingsManager()
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.history_store = None
        self._attachments = {}
        self.applied_requests = []
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(), policy=AgentPolicy(), adapters={}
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


class _FakeProposedActionsRuntime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(),
            policy=AgentPolicy(),
            adapters={},
        )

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


def _build_context_snapshot_for_test(
    *,
    project_path: str = "",
    subject_id: str = "",
    metadata=None,
):
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element" if subject_id else "",
        subject_id=subject_id,
        project_path=project_path,
        metadata=metadata,
    )


def test_workspace_context_view_shows_redacted_context_report(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="redacted_context_workspace",
    )
    context = _build_context_snapshot_for_test(
        project_path=r"C:\project\demo.screph",
        subject_id="node_1",
        metadata={
            "api_key": "sk-123456789012345678901234",
            "debug_path": r"C:\Users\demo\secret.txt",
        },
    )

    window = AgentWorkspaceWindow(
        runtime=_FakeWorkspaceActionRuntime(),
        context=context,
        store=store,
    )

    context_text = window.views.context_view.toPlainText()
    assert "sk-123456789012345678901234" not in context_text
    assert r"C:\Users\demo\secret.txt" not in context_text
    assert "[REDACTED_SECRET]" in context_text
    assert "[REDACTED_ABSOLUTE_PATH:secret.txt]" in context_text
    assert "current_redaction_report" in context_text
    snapshots = store.load_context_snapshots(limit=10)
    assert snapshots[-1]["redaction_report"]["has_redactions"] is True


def test_workspace_chat_request_builder_uses_redacted_snapshot_and_policy(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_request_builder",
    )
    user_message = store.append_message(role="user", content="объясни артефакт")
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "CV preview",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "cv_report",
                        "kind": "report",
                        "label": "CV report",
                        "path": "cv/report.json",
                    }
                ]
            },
        }
    )
    snapshot = store.append_context_snapshot(
        {
            "source": "cv",
            "competence": "cv",
            "metadata": {"api_key": "sk-123456789012345678901234"},
        }
    )

    blocked_request = build_workspace_chat_request(
        store,
        text="объясни артефакт",
        invocation_context={"surface": "cv_panel", "competence": "cv"},
        context_snapshot=snapshot,
        settings=SimpleNamespace(
            context_payload_mode="text_only",
            allow_images=False,
            allow_artifacts=False,
            require_artifact_consent=True,
            show_redaction_report=True,
        ),
        user_message_id=user_message["id"],
    )
    blocked_payload = blocked_request.as_dict()
    assert blocked_payload["context_snapshot"]["payload"]["metadata"][
        "api_key"
    ] == "[REDACTED_SECRET]"
    assert blocked_payload["attachment_context"]["artifact_refs"] == []
    assert blocked_payload["attachment_context"]["blocked_artifact_ref_count"] == 1
    assert blocked_payload["recent_messages"][-1]["id"] == user_message["id"]
    compact = compact_chat_request(blocked_request)
    assert compact["attachment_context"]["blocked_artifact_ref_count"] == 1
    assert compact["redaction"]["has_redactions"] is True

    allowed_request = build_workspace_chat_request(
        store,
        text="объясни артефакт",
        invocation_context={"surface": "cv_panel", "competence": "cv"},
        context_snapshot=snapshot,
        settings=SimpleNamespace(
            context_payload_mode="text_with_artifacts",
            allow_images=False,
            allow_artifacts=True,
            require_artifact_consent=False,
            show_redaction_report=True,
        ),
        user_message_id=user_message["id"],
    )
    allowed_payload = allowed_request.as_dict()
    assert allowed_payload["attachment_context"]["artifact_refs"][0]["id"] == (
        "cv_report"
    )
    assert allowed_payload["attachment_context"]["blocked_artifact_ref_count"] == 0


def test_workspace_chat_request_preserves_selected_context_and_history_whole(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_request_budgeted",
    )
    for index in range(22):
        store.append_message(
            role="user" if index % 2 == 0 else "assistant",
            content=f"message_{index} " + ("x" * 900),
            metadata={
                "codegen": {
                    "current_file": "main.py",
                    "selection": "print('hello')" * 40,
                }
            },
        )
    for index in range(15):
        store.append_action_record(
            {
                "action_kind": f"canvas.action_{index}",
                "status": "preview",
                "summary": f"summary_{index} " + ("y" * 800),
                "metadata": {
                    "action_request": {
                        "kind": "canvas.rename_selected_element",
                        "input_payload": {"new_name": "Button" * 30},
                    }
                },
            }
        )
    snapshot = store.append_context_snapshot(
        {
            "source": "selector",
            "competence": "canvas",
            "project_path": str(tmp_path / "demo.screph"),
            "metadata": {
                "note": "N" * 8_000,
                "artifact_refs": [
                    {
                        "id": f"context_ref_{index}",
                        "kind": "report",
                        "label": f"Context ref {index}",
                        "uri": f"screph://artifact/context/{index}",
                    }
                    for index in range(8)
                ],
            },
        },
        redaction_policy=RedactionPolicy(
            default_payload_mode="text_with_artifacts",
            allow_artifacts=True,
            require_artifact_consent=False,
        ),
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "history attachments",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": f"history_ref_{index}",
                        "kind": "report",
                        "label": f"History ref {index}",
                        "uri": f"screph://artifact/history/{index}",
                    }
                    for index in range(8)
                ]
            },
        }
    )

    request = build_workspace_chat_request(
        store,
        text="объясни состояние и используй историю",
        invocation_context={"surface": "cv_panel", "competence": "cv"},
        context_snapshot=snapshot,
        settings=SimpleNamespace(
            context_payload_mode="text_with_artifacts",
            allow_images=False,
            allow_artifacts=True,
            require_artifact_consent=False,
            attachment_retention_mode="metadata_only",
            show_redaction_report=True,
        ),
    )

    payload = request.as_dict()
    compact = compact_chat_request(request)
    assert len(payload["recent_messages"]) == 20
    assert len(payload["recent_actions"]) == 16
    assert payload["recent_messages"] == store.load_messages(limit=20)
    assert payload["recent_actions"] == store.load_actions(limit=20)
    assert payload["context_snapshot"] == snapshot
    assert payload["context_snapshot"]["payload"]["metadata"]["note"] == "N" * 8_000
    assert len(payload["attachment_context"]["artifact_refs"]) == 16
    assert "context_budget" not in request.metadata
    assert "run_limits" not in request.metadata
    assert "context_budget" not in compact
    assert compact["attachment_context"]["artifact_ref_count"] == 16


def test_workspace_artifact_consent_inspects_context_and_history_refs(tmp_path):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="artifact_consent_state",
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "CV preview",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "history_report",
                        "kind": "report",
                        "label": "History report",
                        "path": "reports/history.json",
                    }
                ]
            },
        }
    )
    settings = SimpleNamespace(
        context_payload_mode="text_with_artifacts",
        allow_images=False,
        allow_artifacts=True,
        require_artifact_consent=True,
        show_redaction_report=True,
        policy=AgentPolicy(),
    )
    context_payload = {
        "source": "cv",
        "competence": "cv",
        "metadata": {
            "artifact_refs": [
                {
                    "id": "context_report",
                    "kind": "report",
                    "label": "Context report",
                    "path": "reports/context.json",
                }
            ]
        },
    }

    blocked = inspect_workspace_artifact_consent(
        store,
        settings=settings,
        context_payload=context_payload,
    )

    assert blocked.prompt_required is True
    assert blocked.artifact_policy == "consent_required"
    assert blocked.workspace_artifact_ref_count == 1
    assert blocked.context_artifact_ref_count == 1
    assert blocked.blocked_artifact_ref_count == 2
    assert blocked.included_artifact_ref_count == 0

    allowed = inspect_workspace_artifact_consent(
        store,
        settings=settings,
        context_payload=context_payload,
        artifact_consent_granted=True,
        prompt_shown=True,
    )

    assert allowed.prompt_required is False
    assert allowed.prompt_shown is True
    assert allowed.artifact_policy == "included"
    assert allowed.included_artifact_ref_count == 2
    assert allowed.blocked_artifact_ref_count == 0


def test_workspace_submit_artifact_consent_grants_refs(tmp_path, monkeypatch):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="artifact_consent_granted",
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "CV preview",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "history_report",
                        "kind": "report",
                        "label": "History report",
                        "path": "reports/history.json",
                    }
                ]
            },
        }
    )
    runtime = _FakeProposedActionsRuntime()
    runtime.settings = SimpleNamespace(
        context_payload_mode="text_with_artifacts",
        allow_images=False,
        allow_artifacts=True,
        require_artifact_consent=True,
        show_redaction_report=True,
        policy=AgentPolicy(),
    )
    prompts = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: prompts.append(args)
        or QMessageBox.StandardButton.Yes,
    )
    context = _build_context_snapshot_for_test(
        subject_id="node_with_artifact",
        metadata={
            "artifact_refs": [
                {
                    "id": "context_report",
                    "kind": "report",
                    "label": "Context report",
                    "path": "reports/context.json",
                }
            ]
        },
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )

    window.submit_task_text("используй артефакты")
    assert _wait_for_workspace_idle(window)

    timeline = store.load_timeline(limit=10)
    snapshots = store.load_context_snapshots(limit=10)
    consent = timeline[0]["metadata"]["artifact_consent"]
    compact_request = timeline[0]["metadata"]["chat_request"]
    assert len(prompts) == 1
    assert consent["prompt_shown"] is True
    assert consent["artifact_consent_granted"] is True
    assert consent["artifact_ref_count"] == 2
    assert compact_request["attachment_context"]["artifact_ref_count"] == 2
    assert compact_request["attachment_context"]["blocked_artifact_ref_count"] == 0
    assert compact_request["attachment_context"]["artifact_consent_granted"] is True
    assert snapshots[-1]["payload"]["metadata"]["artifact_refs"][0]["id"] == (
        "context_report"
    )
    assert window.views.actions_list.card_count() == 4


def test_workspace_submit_artifact_consent_denies_refs(tmp_path, monkeypatch):
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="artifact_consent_denied",
    )
    store.append_action_record(
        {
            "action_kind": "cv.explain_current_state",
            "status": "preview",
            "summary": "CV preview",
            "metadata": {
                "artifact_refs": [
                    {
                        "id": "history_report",
                        "kind": "report",
                        "label": "History report",
                        "path": "reports/history.json",
                    }
                ]
            },
        }
    )
    runtime = _FakeProposedActionsRuntime()
    runtime.settings = SimpleNamespace(
        context_payload_mode="text_with_artifacts",
        allow_images=False,
        allow_artifacts=True,
        require_artifact_consent=True,
        show_redaction_report=True,
        policy=AgentPolicy(),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.No,
    )
    context = _build_context_snapshot_for_test(
        subject_id="node_with_artifact",
        metadata={
            "artifact_refs": [
                {
                    "id": "context_report",
                    "kind": "report",
                    "label": "Context report",
                    "path": "reports/context.json",
                }
            ]
        },
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )

    window.submit_task_text("не используй артефакты")
    assert _wait_for_workspace_idle(window)

    timeline = store.load_timeline(limit=10)
    snapshots = store.load_context_snapshots(limit=10)
    consent = timeline[0]["metadata"]["artifact_consent"]
    compact_request = timeline[0]["metadata"]["chat_request"]
    assert consent["prompt_shown"] is True
    assert consent["artifact_consent_granted"] is False
    assert consent["artifact_policy"] == "consent_required"
    assert consent["blocked_artifact_ref_count"] == 2
    assert compact_request["attachment_context"]["artifact_ref_count"] == 0
    assert compact_request["attachment_context"]["blocked_artifact_ref_count"] == 1
    assert compact_request["attachment_context"]["artifact_consent_granted"] is False
    assert snapshots[-1]["payload"]["metadata"]["artifact_refs"]["redacted"] is True


def test_selected_context_refs_have_no_quota_and_source_history_stays_paged(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="selected-refs")
    for index in range(3):
        store.append_action_record({
            "action_kind": "cv.explain_current_state", "status": "preview",
            "metadata": {"artifact_refs": [{"id": f"historical-{index}",
                "uri": f"screph://artifact/history/{index}"}]},
        })
    refs = [{"id": f"selected-{index}", "uri": f"screph://artifact/context/{index}",
             "label": "Selected context " + "x" * 1000,
             "metadata": {"details": "D" * 2_000}} for index in range(65)]
    snapshot = {"payload": {"source": "selector", "competence": "cv",
        "metadata": {"artifact_refs": refs}}}
    settings = SimpleNamespace(context_payload_mode="text_with_artifacts",
        allow_artifacts=True, allow_images=False, require_artifact_consent=True,
        attachment_retention_mode="metadata_only")
    consent = inspect_workspace_artifact_consent(store, settings=settings,
        context_payload=snapshot["payload"], artifact_ref_limit=1)
    assert consent.context_artifact_ref_count == 65
    assert consent.workspace_artifact_ref_count == 1 and consent.prompt_required
    blocked = build_workspace_chat_request(store, text="Read selected refs", invocation_context={},
        context_snapshot=snapshot, settings=settings, artifact_ref_limit=1)
    assert blocked.attachment_context.artifact_refs == ()
    assert blocked.attachment_context.blocked_artifact_ref_count == 66
    allowed = build_workspace_chat_request(store, text="Read selected refs", invocation_context={},
        context_snapshot=snapshot, settings=settings, artifact_ref_limit=1,
        artifact_consent_granted=True)
    actual = allowed.attachment_context.artifact_refs
    assert len(actual) == 66
    assert {row["id"] for row in actual} == {"historical-2", *(row["id"] for row in refs)}
    assert list(actual[1:]) == refs
    attachments = store.load_attachment_records(limit=100)
    assert {row["artifact_id"] for row in attachments} == {row["id"] for row in actual}


def test_selected_history_keeps_full_metadata_without_replaying_old_task_authority(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="history-authority")
    content = "User-selected history " * 1000
    store.append_message(role="assistant", content=content, metadata={
        "task_memory": {"goal_and_constraints": "obsolete", "observations": ["invalidated"]},
        "artifact_refs": [{"id": "full-ref", "uri": "screph://artifact/long", "label": "R" * 10_000}],
        "notes": "N" * 10_000,
    })
    request = build_workspace_chat_request(store, text="New task", invocation_context={}, context_snapshot={})
    message = request.recent_messages[0]
    assert message["content"] == content
    assert message["metadata"]["notes"] == "N" * 10_000
    assert message["metadata"]["artifact_refs"][0]["label"] == "R" * 10_000
    assert "task_memory" not in message["metadata"]
    assert store.load_messages(limit=1)[0]["metadata"]["task_memory"]["goal_and_constraints"] == "obsolete"
