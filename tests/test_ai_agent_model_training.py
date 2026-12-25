from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.model_training import (
    ModelTrainingAgentPort,
    ModelTrainingAgentPortError,
    build_model_training_invocation_context,
    model_training_context_document,
)
from ai_agent.chat import (
    AgentChatRequest,
    AgentWorkspaceStateStore,
    AgentWorkspaceStore,
    build_workspace_chat_request,
)
from ai_agent.chat.llm_bridge import (
    _action_contract_lines,
    _llm_feature_for_request,
    _normalize_response_payload,
)
from ai_agent.chat.roles import (
    AgentRoleResolutionError,
    resolve_agent_role,
)
from ai_agent.ui.model_training_workspace import (
    ModelTrainingAgentWorkspaceWindow,
)
from tests.settings_test_double import MutableSettingsTestDouble
from tests.test_training_agent_context import _context
from training_experiments.autotuning import (
    TrainingAgentActivity,
    TrainingAgentMetric,
)


class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value


class _FakeRuntime:
    def __init__(self) -> None:
        self.settings_manager = _FakeSettingsManager()
        self.settings = SimpleNamespace(
            policy=SimpleNamespace(),
            show_redaction_report=True,
            attachment_retention_mode="copy",
        )
        self.history_store = None


def _payload(snapshot) -> dict[str, object]:
    return {
        "source": snapshot.source,
        "competence": snapshot.competence,
        "subject_type": snapshot.subject_type,
        "subject_id": snapshot.subject_id,
        "project_path": snapshot.project_path,
        "session_id": snapshot.session_id,
        "metadata": deepcopy(dict(snapshot.metadata)),
    }


def _port(context=None) -> ModelTrainingAgentPort:
    captured = context or _context()
    return ModelTrainingAgentPort(lambda: captured)


def test_model_training_port_builds_digest_bound_no_action_invocation() -> None:
    snapshot = _port().capture_snapshot(session_id="session_training")
    payload = _payload(snapshot)

    invocation = build_model_training_invocation_context(payload)
    document = model_training_context_document(payload)

    assert snapshot.source == "learning.model_training"
    assert snapshot.competence == "model_training"
    assert snapshot.project_path == ""
    assert snapshot.session_id == "session_training"
    assert invocation.competence == "model_training"
    assert invocation.role_hint == "model_training"
    assert invocation.allowed_actions == ()
    assert invocation.policy_gates["enforce_allowed_actions"] is True
    assert invocation.policy_gates["model_training_read_only"] is True
    assert document["policy"]["allowed_actions"] == []

    tampered = deepcopy(payload)
    tampered["metadata"]["model_training_context"]["recipe"]["values"]["epochs"] = 999
    with pytest.raises(ModelTrainingAgentPortError, match="digest"):
        build_model_training_invocation_context(tampered)


def test_model_training_role_is_exact_and_cannot_be_reused_as_fallback() -> None:
    role = resolve_agent_role(
        {
            "surface": "learning.model_training",
            "competence": "model_training",
            "role_hint": "agent",
            "project_bound": True,
            "safety_scope": "model_training_read_only",
        }
    )

    assert role.key == "model_training"
    assert role.competence == "model_training"
    assert role.can_prepare_actions is False
    assert role.can_execute_actions is False

    with pytest.raises(AgentRoleResolutionError, match="cannot fall back"):
        resolve_agent_role(
            {"competence": "model_training"},
            settings=SimpleNamespace(competence_roles={"model_training": "agent"}),
        )

    with pytest.raises(AgentRoleResolutionError, match="reserved"):
        resolve_agent_role(
            {"competence": "cv"},
            settings=SimpleNamespace(competence_roles={"cv": "model_training"}),
        )


def test_model_training_request_excludes_actions_images_and_artifacts(tmp_path) -> None:
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="model_training_request",
        mirror_project_history=False,
    )
    store.append_action_record(
        {
            "action_kind": "canvas.rename_selected_element",
            "status": "preview",
            "competence": "canvas",
        }
    )
    store.append_message(
        role="assistant",
        content="artifact",
        metadata={
            "artifact_refs": [
                {
                    "id": "artifact_private",
                    "path": r"C:\private\weights.pt",
                    "kind": "weights",
                }
            ]
        },
    )
    snapshot = _port().capture_snapshot(session_id=store.session_id)
    payload = _payload(snapshot)
    invocation = build_model_training_invocation_context(payload)

    request = build_workspace_chat_request(
        store,
        text="Что делать дальше?",
        invocation_context=invocation,
        context_snapshot={"id": "ctx_training", "payload": payload},
        settings=SimpleNamespace(
            allow_images=True,
            allow_artifacts=True,
            require_artifact_consent=False,
            attachment_retention_mode="copy",
        ),
        artifact_consent_granted=True,
    )

    assert request.metadata["agent_role"]["key"] == "model_training"
    assert request.recent_actions == ()
    assert request.attachment_context.mode == "text_only"
    assert request.attachment_context.artifact_refs == ()
    assert request.attachment_context.image_refs == ()
    assert request.attachment_context.allow_artifacts is False
    assert request.attachment_context.allow_images is False
    assert request.attachment_context.artifact_consent_granted is False
    assert request.attachment_context.blocked_artifact_ref_count == 1
    # The generic context budget must not replace the signed document with a
    # textual preview: a model then cannot read even ordinary recipe fields.
    delivered = model_training_context_document(request.context_snapshot["payload"])
    assert delivered == model_training_context_document(payload)
    assert delivered["recipe"]["values"]["epochs"] == 12
    from ai_agent.chat.llm_handoff import build_llm_handoff_payload
    handoff = build_llm_handoff_payload(request)
    assert handoff.payload["context_snapshot"]["payload"]["metadata"]["model_training_context"]["recipe"]["values"]["epochs"] == 12


def test_large_training_context_is_delivered_whole(tmp_path) -> None:
    """The selected context has no size budget: nothing is cut and nothing is refused."""
    from ai_agent.chat.llm_handoff import build_llm_handoff_payload

    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="large", mirror_project_history=False)
    payload = _payload(_port().capture_snapshot(session_id=store.session_id))
    invocation = build_model_training_invocation_context(payload)
    payload["metadata"]["large_extra"] = "x" * 30_000
    request = build_workspace_chat_request(store, text="Explain the recipe", invocation_context=invocation,
                                           context_snapshot={"payload": payload})
    assert request.context_snapshot["payload"] == payload
    delivered = build_llm_handoff_payload(request).payload["context_snapshot"]["payload"]
    assert delivered["metadata"]["large_extra"] == "x" * 30_000
    assert model_training_context_document(delivered) == model_training_context_document(payload)


def test_model_training_llm_contract_rejects_every_proposed_action() -> None:
    request = AgentChatRequest(
        request_id="request_model_training",
        session_id="session_model_training",
        text="Запусти обучение",
        invocation_context={
            "surface": "learning.model_training",
            "competence": "model_training",
            "allowed_actions": [],
            "policy_gates": {"enforce_allowed_actions": True},
        },
        metadata={"agent_role": {"key": "model_training"}},
    )

    assert (
        _llm_feature_for_request(
            request,
            agent_role={"key": "model_training"},
        )
        == "model_training"
    )
    assert _action_contract_lines(build_default_action_registry(), request) == [
        "- No actions are allowlisted for this competence; explain only."
    ]

    normalized = _normalize_response_payload(
        {
            "answer": "Предлагаю запустить обучение.",
            "warnings": [],
            "proposed_actions": [
                {
                    "kind": "canvas.rename_selected_element",
                    "human_title": "Run",
                    "human_summary": "Forbidden action",
                    "input_payload": "{}",
                }
            ],
            "semantic_intent": {
                "raw_text": "запусти обучение",
                "normalized_text": "запусти обучение",
                "confidence": 0.99,
                "target_feature": "model_training",
                "candidate_action_kind": "canvas.rename_selected_element",
                "extracted_slots": "{}",
                "requires_confirmation": True,
            },
        },
        request=request,
        action_registry=build_default_action_registry(),
    )

    assert normalized["proposed_actions"] == ()
    assert normalized["invalid_proposed_action_count"] == 1
    assert "agent.action_not_allowlisted" in normalized["warnings"]


def test_model_training_workspace_is_non_modal_scrollable_and_refreshable(
    qtbot,
    tmp_path,
) -> None:
    base = _context()
    activities = tuple(
        TrainingAgentActivity(
            kind="run",
            ref=f"run:{index:03d}",
            state="completed",
            terminal=True,
            metrics=(
                TrainingAgentMetric(
                    metric_ref="accuracy",
                    split="validation",
                    value=0.8 + index / 1000,
                ),
            ),
        )
        for index in range(40)
    )
    contexts = [replace(base, activities=activities), base]
    capture_count = 0

    def capture():
        nonlocal capture_count
        context = contexts[min(capture_count, len(contexts) - 1)]
        capture_count += 1
        return context

    window = ModelTrainingAgentWorkspaceWindow(
        runtime=_FakeRuntime(),
        port=ModelTrainingAgentPort(capture),
        store=AgentWorkspaceStore(
            sessions_root=tmp_path / "sessions",
            session_id="model_training_window",
            mirror_project_history=False,
        ),
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace_state.json"),
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    assert window.windowModality() == Qt.WindowModality.NonModal
    assert window.training_context_view.isReadOnly()
    assert window.training_context_view.objectName() == "model_training_context_view"
    assert (
        window.training_context_refresh_btn.objectName()
        == "model_training_context_refresh"
    )
    assert window.training_context_refresh_btn.accessibleName()
    assert window.training_context_view.accessibleName()
    assert window.views.llm_model_selector._role == "model_training"
    assert "run:039" in window.training_context_view.toPlainText()

    window.views.tabs.setCurrentWidget(window.training_context_view.parentWidget())
    window.resize(520, 320)
    qtbot.waitUntil(
        lambda: window.training_context_view.verticalScrollBar().maximum() > 0
    )

    consent = window._resolve_artifact_consent_for_turn(window._context_payload())
    assert consent.prompt_required is False
    assert consent.allow_artifacts is False

    qtbot.mouseClick(
        window.training_context_refresh_btn,
        Qt.MouseButton.LeftButton,
    )
    assert capture_count == 2
    assert "run:039" not in window.training_context_view.toPlainText()
    assert "Контекст обучения обновлён" in window.views.status_label.text()
