"""MCP and the embedded agent share approved pixels and both owner read guards."""
from dataclasses import replace

from ai_agent.chat.contracts import AgentAttachmentContext
from tests.test_ai_agent_element_commands import commands  # noqa: F401
from tests.test_agent_cv_reference_image import reference_owner  # noqa: F401


def test_reference_tool_requires_approved_image_and_fresh_owner_reads(commands, reference_owner):
    runtime = commands.runtime
    assert runtime.action_router.adapters["cv_reference_image"].canvas is commands.canvas
    context = replace(commands.context, competence="cv")
    session = runtime.create_tool_session(commands.request, context)
    assert "cv.set_reference_image" not in {row["name"] for row in session.catalog}
    session.cancel()
    frame = runtime.capture_canvas_frame()
    request = replace(commands.request, transient_images=(frame,), attachment_context=AgentAttachmentContext(
        mode="text_with_images", allow_images=True, artifact_consent_granted=True,
        image_refs=(frame.reference(),)))
    session = runtime.create_tool_session(request, context)
    args = {"image_id": frame.image_id, "box": [12, 16, 24, 24],
            "expected_canvas_revision": "0" * 64, "expected_cv_revision": "0" * 64}
    try:
        assert "cv.set_reference_image" in {row["name"] for row in session.catalog}
        unknown = session.invoke("cv.set_reference_image", {**args, "image_id": "canvas-frame-" + "0" * 32})
        assert unknown.payload["error_code"] == "agent.image_not_from_this_turn"
        assert session.invoke("cv.set_reference_image", args).payload["error_code"] == "agent.canvas.object_read_required"
        assert session.invoke("agent.use_competence", {"competence": "canvas"}).payload["status"] == "applied"
        args["expected_canvas_revision"] = session.invoke("canvas.inspect_objects", {}).payload["output"]["revision"]
        session.invoke("agent.use_competence", {"competence": "cv"})
        assert session.invoke("cv.set_reference_image", args).payload["error_code"] == "agent.cv.workflow_read_required"
        args["expected_cv_revision"] = session.invoke("cv.inspect_workflow", {}).payload["output"]["revision"]
        assert session.invoke("cv.set_reference_image", args).payload["status"] == "preview"
    finally:
        session.cancel()
