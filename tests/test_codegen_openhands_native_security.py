from types import SimpleNamespace
import json

from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.openhands_security import (
    OPENHANDS_SECURITY_CONFIRMATION_KIND,
    configure_openhands_native_security,
    ensure_openhands_confirmation_request,
    pending_openhands_actions,
    reject_openhands_pending_actions,
)
from ide_interaction.codegen.agent_ide import (
    AgentIdeActionRequestStore,
    AgentIdeActionResolution,
)


class _FactoryValue:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _PatternFactory(_FactoryValue):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.high_patterns = list(kwargs.get("high_patterns") or [("base-high", "", "")])
        self.medium_patterns = list(
            kwargs.get("medium_patterns") or [("base-medium", "", "")]
        )


class _Risk:
    HIGH = "high"


class _Status:
    WAITING_FOR_CONFIRMATION = "waiting_for_confirmation"


class _ConversationState:
    @staticmethod
    def get_unmatched_actions(events):
        return list(events)


class _Conversation:
    def __init__(self, *, status="idle", events=()):
        self.state = SimpleNamespace(
            execution_status=status,
            events=list(events),
        )
        self.security_analyzer = None
        self.confirmation_policy = None
        self.rejection_reason = ""

    def set_security_analyzer(self, analyzer):
        self.security_analyzer = analyzer

    def set_confirmation_policy(self, policy):
        self.confirmation_policy = policy

    def reject_pending_actions(self, reason):
        self.rejection_reason = str(reason)


class _Action:
    def __init__(self, command):
        self.command = command

    def model_dump(self, *, mode):
        assert mode == "json"
        return {"command": self.command, "cwd": "."}


def _primitives():
    return {
        "EnsembleSecurityAnalyzer": _FactoryValue,
        "PolicyRailSecurityAnalyzer": _FactoryValue,
        "PatternSecurityAnalyzer": _PatternFactory,
        "ConfirmRisky": _FactoryValue,
        "NeverConfirm": _FactoryValue,
        "SecurityRisk": _Risk,
        "ConversationExecutionStatus": _Status,
        "ConversationState": _ConversationState,
    }


def _pending_event():
    return SimpleNamespace(
        id="action-1",
        tool_call_id="tool-call-1",
        tool_name="screph_command",
        summary="Удалить временный каталог",
        security_risk=SimpleNamespace(value="high"),
        action=_Action("Remove-Item -Recurse .tmp/cache"),
    )


def _request(tmp_path):
    return CodegenChatRequest(
        system_prompt="system",
        user_message="message",
        session_id="session-1",
        conversation_id="conversation-1",
        action_request_store_path=tmp_path / "requests",
        tool_policy="full",
        permission_mode="confirm",
        terminal_access_approved=True,
        turn_id="turn-1",
    )


def test_full_policy_uses_sdk_native_risky_confirmation():
    conversation = _Conversation()

    configure_openhands_native_security(
        conversation=conversation,
        primitives=_primitives(),
        tool_policy="full",
        permission_mode="confirm",
    )

    analyzers = conversation.security_analyzer.kwargs["analyzers"]
    assert len(analyzers) == 2
    assert any(
        detector_id == "screph.windows.file_delete"
        for _pattern, _description, detector_id in analyzers[1].high_patterns
    )
    assert conversation.security_analyzer.kwargs["propagate_unknown"] is True
    assert conversation.confirmation_policy.kwargs == {
        "threshold": "high",
        "confirm_unknown": True,
    }


def test_edit_policy_keeps_native_confirmation_disabled():
    conversation = _Conversation()

    configure_openhands_native_security(
        conversation=conversation,
        primitives=_primitives(),
        tool_policy="edit",
        permission_mode="confirm",
    )

    assert conversation.confirmation_policy.kwargs == {}


def test_full_access_skips_sdk_confirmation_without_disabling_risk_analysis():
    conversation = _Conversation()
    configure_openhands_native_security(conversation=conversation, primitives=_primitives(),
        tool_policy="full", permission_mode=CodegenChatRequest("system", "message").permission_mode)
    assert conversation.confirmation_policy.kwargs == {}
    assert conversation.security_analyzer.kwargs["propagate_unknown"] is True

def test_real_sdk_analyzer_flags_powershell_delete_as_high_risk():
    from openhands.sdk.security import (
        ConfirmRisky,
        EnsembleSecurityAnalyzer,
        NeverConfirm,
        PatternSecurityAnalyzer,
        PolicyRailSecurityAnalyzer,
        SecurityRisk,
    )

    conversation = _Conversation()
    primitives = {
        "EnsembleSecurityAnalyzer": EnsembleSecurityAnalyzer,
        "PolicyRailSecurityAnalyzer": PolicyRailSecurityAnalyzer,
        "PatternSecurityAnalyzer": PatternSecurityAnalyzer,
        "ConfirmRisky": ConfirmRisky,
        "NeverConfirm": NeverConfirm,
        "SecurityRisk": SecurityRisk,
    }
    configure_openhands_native_security(
        conversation=conversation,
        primitives=primitives,
        tool_policy="full",
        permission_mode="confirm",
    )
    event = SimpleNamespace(
        tool_name="screph_command",
        tool_call=SimpleNamespace(
            name="screph_command",
            arguments=json.dumps(
                {"command": "Remove-Item -Recurse -Force .tmp/cache"}
            ),
        ),
        thought=[],
        reasoning_content=None,
        summary="remove temporary cache",
    )

    risk = conversation.security_analyzer.security_risk(event)

    assert risk == SecurityRisk.HIGH
    assert conversation.confirmation_policy.should_confirm(risk) is True


def test_pending_actions_are_read_only_in_waiting_state():
    event = _pending_event()
    conversation = _Conversation(
        status="waiting_for_confirmation",
        events=(event,),
    )

    assert pending_openhands_actions(
        conversation=conversation,
        primitives=_primitives(),
    ) == (event,)

    conversation.state.execution_status = "running"
    assert pending_openhands_actions(
        conversation=conversation,
        primitives=_primitives(),
    ) == ()


def test_confirmation_request_is_durable_idempotent_and_resumable(tmp_path):
    request = _request(tmp_path)
    event = _pending_event()

    first = ensure_openhands_confirmation_request(
        request=request,
        pending_actions=(event,),
    )
    second = ensure_openhands_confirmation_request(
        request=CodegenChatRequest(
            **{
                **vars(request),
                "turn_id": "turn-2",
            }
        ),
        pending_actions=(event,),
    )

    assert first.record.request.request_id == second.record.request.request_id
    assert first.record.request.action_kind == OPENHANDS_SECURITY_CONFIRMATION_KIND
    assert first.record.request.target == "user"
    assert first.record.request.kind == "approval"
    assert first.actions[0]["arguments"]["command"].startswith("Remove-Item")
    assert first.decision == "pending"

    store = AgentIdeActionRequestStore(request.action_request_store_path)
    store.resolve(
        AgentIdeActionResolution.create(
            request_id=first.record.request.request_id,
            status="resolved",
            responder="user",
            message="Разрешаю.",
        )
    )
    approved = ensure_openhands_confirmation_request(
        request=request,
        pending_actions=(event,),
    )

    assert approved.decision == "approved"


def test_rejected_confirmation_creates_sdk_rejection_observation(tmp_path):
    request = _request(tmp_path)
    event = _pending_event()
    pending = ensure_openhands_confirmation_request(
        request=request,
        pending_actions=(event,),
    )
    store = AgentIdeActionRequestStore(request.action_request_store_path)
    store.resolve(
        AgentIdeActionResolution.create(
            request_id=pending.record.request.request_id,
            status="rejected",
            responder="user",
            message="Команда слишком опасна.",
        )
    )
    rejected = ensure_openhands_confirmation_request(
        request=request,
        pending_actions=(event,),
    )
    conversation = _Conversation(
        status="waiting_for_confirmation",
        events=(event,),
    )

    reject_openhands_pending_actions(
        conversation=conversation,
        confirmation=rejected,
    )

    assert rejected.decision == "rejected"
    assert conversation.rejection_reason == "Команда слишком опасна."
