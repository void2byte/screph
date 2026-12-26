from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.llm_handoff import build_llm_handoff_payload


def test_llm_handoff_keeps_the_project_path_and_all_context_fields():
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
            "metadata": {"secret": "example", "frame": 42, "note": "token=test"},
        },
    )

    handoff = build_llm_handoff_payload(request)

    assert handoff.payload["invocation_context"] == request.invocation_context
    assert handoff.payload["context_snapshot"] == request.context_snapshot


def test_handoff_attachment_consent_changes_only_the_selected_refs():
    from dataclasses import replace

    attachment = {
        "mode": "text_with_images", "allow_images": True, "allow_artifacts": True,
        "require_artifact_consent": True, "artifact_consent_granted": False,
        "image_refs": [{"id": "i", "path": r"C:\project\one.png"}],
        "artifact_refs": [{"id": "a", "path": r"C:\project\one.txt"}],
    }
    metadata = {"artifact_refs": attachment["artifact_refs"], "image_refs": attachment["image_refs"], "frame": 42}
    request = AgentChatRequest(request_id="r", session_id="s", text="read", invocation_context={},
                               context_snapshot={"payload": {"metadata": metadata}},
                               recent_actions=({"metadata": metadata},), attachment_context=attachment)
    denied = build_llm_handoff_payload(request).payload
    assert denied["attachment_context"]["image_refs"] == denied["attachment_context"]["artifact_refs"] == []
    assert denied["context_snapshot"]["payload"]["metadata"] == {"frame": 42}
    assert denied["recent_actions"] == [{"metadata": {"frame": 42}}]
    granted = replace(request, attachment_context={**attachment, "artifact_consent_granted": True})
    approved = build_llm_handoff_payload(granted).payload
    assert approved["attachment_context"] == granted.attachment_context
    assert approved["context_snapshot"] == denied["context_snapshot"]
    assert request.attachment_context["artifact_refs"][0]["id"] == "a"
    assert request.attachment_context["image_refs"][0]["id"] == "i"


def test_sending_a_message_only_approves_its_own_picture():
    from ai_agent.chat.transient_images import MESSAGE_PICTURE

    picture = {"id": "attached", "source": {"kind": MESSAGE_PICTURE}}
    attachment = {"mode": "text_with_images", "allow_images": True,
                  "image_refs": [picture, {"id": "unselected"}]}
    request = AgentChatRequest(request_id="r", session_id="s", text="read", invocation_context={},
                               context_snapshot={}, attachment_context=attachment)
    assert build_llm_handoff_payload(request).payload["attachment_context"]["image_refs"] == [picture]
