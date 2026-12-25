from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.llm_handoff import build_llm_handoff_payload


def test_llm_handoff_redacts_absolute_project_path():
    project_path = r"C:\Users\Alice\ConfidentialClient\project.screph"
    request = AgentChatRequest(
        request_id="privacy-request",
        session_id="privacy-session",
        text="объясни проект",
        invocation_context={
            "source": "selector",
            "project_path": project_path,
        },
        context_snapshot={
            "source": "selector",
            "project_path": project_path,
        },
    )

    handoff = build_llm_handoff_payload(request)

    assert project_path not in str(handoff.payload)
    assert handoff.has_redactions
    assert (
        handoff.report["summary"]["by_reason"][
            "absolute_path_outside_allowed_roots"
        ]
        == 2
    )
