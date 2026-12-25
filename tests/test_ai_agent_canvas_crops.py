"""Crop pixels, consent, cancellation and delivery through all Agent engines."""

from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from ai_agent.chat.llm_handoff import build_llm_handoff_payload
from ai_agent.chat.tool_agent import run_tool_agent
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.tools.service import AgentApplicationToolService
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse
from tests.test_ai_agent_canvas_frames import commands, frame_owner, _request
from tests.test_ai_agent_element_commands import _choice
from tests.test_ai_agent_canvas_geometry import geometry


def _session(commands):
    frame = commands.runtime.capture_canvas_frame()
    request = _request(commands, frame)
    session = commands.runtime.create_tool_session(request, commands.context)
    return frame, request, session


def test_crop_uses_exact_approved_pixels_and_source_coordinates(commands, frame_owner):
    # Distinct rows/columns detect offset, stride and channel mistakes.
    from PySide6.QtGui import QColor
    for y in range(5):
        for x in range(7):
            frame_owner.source.image.setPixelColor(x, y, QColor(20 * x, 30 * y, 40, 255))
    frame, request, session = _session(commands)
    execution = session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": [2, 1, 3, 2]})
    assert execution.payload["status"] == "applied"
    image, = execution.images
    assert (image.width, image.height) == (3, 2)
    assert image.rgba[:4] == bytes((40, 30, 40, 255))
    assert image.rgba[-4:] == bytes((80, 60, 40, 255))
    item, = execution.payload["output"]["delivered_images"]["items"]
    assert item["source"]["source_box"] == [2, 1, 3, 2]
    assert item["source"]["parent_image_id"] == frame.image_id
    assert "rgba" not in json.dumps(execution.payload).replace("rgba_pixels", "")
    assert not execution.proposed_actions and commands.history.stack.count() == 0
    denied = session.invoke("canvas.inspect_crop", {"image_id": image.image_id, "box": [0, 0, 1, 1]})
    assert denied.payload["error_code"] == "agent.image_not_from_this_turn"


@pytest.mark.parametrize("box", [[-1, 0, 2, 2], [0, 0, 0, 1], [5, 0, 3, 2], [0, 0, 2049, 1], [True, 0, 1, 1], [0.5, 0, 1, 1]])
def test_bad_crop_never_delivers_pixels(commands, frame_owner, box):
    frame, _, session = _session(commands)
    execution = session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": box})
    assert execution.payload["status"] == "blocked" and not execution.images


def test_crop_consent_budget_revocation_and_cancellation(commands, frame_owner):
    frame, request, session = _session(commands)
    denied = commands.runtime.create_tool_session(commands.request, commands.context)
    assert "canvas.inspect_crop" not in {row["name"] for row in denied.catalog}
    assert "canvas.create_feature" not in {row["name"] for row in denied.catalog}
    other = commands.runtime.capture_canvas_frame()
    assert session.invoke("canvas.inspect_crop", {"image_id": other.image_id, "box": [0, 0, 1, 1]}).payload["error_code"] == "agent.image_not_from_this_turn"
    for _ in range(6):
        assert session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": [0, 0, 1, 1]}).images
    assert session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": [0, 0, 1, 1]}).payload["error_code"] == "agent.canvas.crop_budget_exceeded"
    commands.settings.values["ai_agent.context.allow_images"] = False
    with pytest.raises(AgentImageError):
        session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": [0, 0, 1, 1]})
    session.cancel()
    with pytest.raises(ToolCallCancelled):
        session.invoke("canvas.inspect_crop", {"image_id": frame.image_id, "box": [0, 0, 1, 1]})


def test_custom_next_model_call_receives_crop_and_temp_is_removed(commands, frame_owner):
    frame, request, session = _session(commands)
    paths = []
    image_flags = []
    def invoke(call):
        image_flags.append(call.preserve_image_resolution)
        if not paths and not call.image_path:
            return LLMInvokeResponse(_choice("canvas.inspect_crop", {"image_id": frame.image_id, "box": [2, 1, 3, 2]}), "p", "m")
        paths.append(Path(call.image_path))
        with Image.open(call.image_path) as image:
            assert image.size == (3, 2) and image.getpixel((0, 0)) == (120, 30, 40, 255)
        payload = json.loads(call.user_prompt)
        assert payload["task_context"]["delivered_images"]["format"] == "source_crop"
        return LLMInvokeResponse(json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Фрагмент рассмотрен"}), "p", "m")
    result = run_tool_agent(request, llm_runtime=SimpleNamespace(invoke=invoke),
        invoke_request=LLMInvokeRequest("p", "agent", "", "", preserve_image_resolution=True), handoff=build_llm_handoff_payload(request),
        dispatcher=session, progress=lambda _: None)
    assert result.status == "completed", result
    assert len(paths) == 1 and not paths[0].exists()
    assert image_flags == [False, True]


@pytest.mark.parametrize("engine", ["mcp", "openhands"])
def test_native_tool_content_contains_png_and_stays_within_lease(commands, frame_owner, engine):
    frame, request, session = _session(commands)
    service = AgentApplicationToolService(session, policy=build_llm_handoff_payload(request).policy)
    arguments = {"image_id": frame.image_id, "box": [1, 2, 4, 2]}
    if engine == "mcp":
        from ai_agent.tools.mcp_server import ApplicationMcpServer
        portal = ApplicationMcpServer(service)
        result = portal._call_tool("screph_call", {"name": "canvas.inspect_crop", "arguments": arguments})
        content = portal._to_mcp_result(result)
        assert content.content[1].type == "image" and content.content[1].mime_type == "image/png"
        # The public transport accepts SDK-independent ImageContent unchanged.
        raw = result.content[1]["data"]
        assert result.content[1]["type"] == "image"
        portal.close()
    else:
        from ai_agent.backends.openhands.tools import ApplicationExecutor, CallAction, application_tool_lease
        executor = ApplicationExecutor("crop-test", service, catalog=False)
        action = CallAction(name="canvas.inspect_crop", arguments=arguments)
        with application_tool_lease("crop-test", service):
            result = executor(action, conversation=SimpleNamespace(id="crop-test"))
            assert not result.is_error, result
            raw = result.content[1].image_urls[0].split(",", 1)[1]
            assert type(result).model_validate_json(result.model_dump_json()).content[1].image_urls
        assert executor(action, conversation=SimpleNamespace(id="crop-test")).is_error
    with Image.open(BytesIO(b64decode(raw))) as image:
        assert image.size == (4, 2) and image.getpixel((0, 0)) == (120, 30, 40, 255)


def test_structural_mutations_require_same_turn_inspection(commands, geometry):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    args = {"targets": [{"object_kind": "element", "id": "2"}], "dx": 1, "dy": 0,
            "expected_revision": commands.service.capture_turn_revision().digest}
    assert session.invoke("canvas.move_objects", args).payload["error_code"] == "agent.canvas.object_read_required"
    revision = session.invoke("canvas.inspect_objects", {}).payload["output"]["revision"]
    execution = session.invoke("canvas.move_objects", {**args, "expected_revision": revision})
    assert execution.payload["status"] == "preview", execution
    assert commands.history.stack.count() == 0
    session.cancel()
    from ai_agent.contracts import ActionRequest, ActionStatus
    proposal, = execution.proposed_actions
    result = commands.runtime.apply_action(ActionRequest(kind=proposal["kind"], input_payload=proposal["input_payload"],
        preview_token=proposal["preview_token"], confirmed=True, context=commands.context))
    assert result.status == ActionStatus.BLOCKED


def test_malformed_image_id_is_rejected_before_membership_check(commands, frame_owner):
    _, _, session = _session(commands)
    for kind in ("canvas.inspect_crop", "canvas.create_feature"):
        result = session.invoke(kind, {"image_id": [], "box": [0, 0, 1, 1]})
        assert result.payload["error_code"] == "agent.invalid_tool_arguments" and not result.images


def test_geometry_card_exposes_before_after_for_review(commands, geometry, qtbot):
    from ai_agent.ui.action_card import AgentActionRecordCard

    session = commands.runtime.create_tool_session(commands.request, commands.context)
    revision = session.invoke("canvas.inspect_objects", {}).payload["output"]["revision"]
    prepared = session.invoke("canvas.move_objects", {"targets": [{"object_kind": "element", "id": "2"}],
        "dx": 5, "dy": 7, "expected_revision": revision})
    proposal, = prepared.proposed_actions
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    card.show_record({"action_kind": proposal["kind"], "status": "blocked",
        "error_code": "agent.confirmation_required", "metadata": {
            "action_request": {"kind": proposal["kind"]}, "preview_payload": proposal["preview_payload"]}})
    assert not card.command_details.isHidden() and card.details_toggle.isChecked()
    assert "0, 0, 3, 4 → 5, 7, 3, 4" in card.command_details.toPlainText()
    assert not card.apply_btn.isHidden()
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds.left == 0 and commands.history.stack.count() == 0
    session.cancel()


def test_feature_tool_round_trip_through_runtime_and_session(commands, frame_owner):
    from ai_agent.contracts import ActionRequest, ActionStatus

    frame, _, session = _session(commands)
    revision = session.invoke("canvas.inspect_objects", {}).payload["output"]["revision"]
    args = {"expected_revision": revision, "image_id": frame.image_id,
            "kind": "pixel", "name": "Color sample", "point": {"x": 1, "y": 2}}
    prepared = session.invoke("canvas.create_feature", args)
    proposal, = prepared.proposed_actions
    assert prepared.payload["status"] == "preview"
    result = commands.runtime.apply_action(ActionRequest(kind=proposal["kind"], input_payload=args,
        preview_token=proposal["preview_token"], confirmed=True, context=commands.context))
    assert result.status == ActionStatus.APPLIED
    feature = commands.canvas.features_cache[result.output_payload["created_ids"][0]]
    assert feature.color["rgb"] == [120, 30, 40]
    assert commands.history.stack.count() == 1
