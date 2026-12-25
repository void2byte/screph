"""Derived CV images cross the existing tool image port with original consent."""

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from ai_agent.adapters.cv_run_images import MAX_RUN_IMAGE_EDGE
from ai_agent.adapters.cv_workflow import _Run, _frame_evidence
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.chat.llm_handoff import build_llm_handoff_payload
from ai_agent.chat.tool_agent import run_tool_agent
from ai_agent.tools.service import AgentApplicationToolService
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.result_identity import ResultPublication
from tests.test_ai_agent_canvas_frames import commands, frame_owner, _request
from tests.test_ai_agent_cv_workflow import _panel
from tests.test_ai_agent_element_commands import _choice


def _session(commands):
    parent = commands.runtime.capture_canvas_frame()
    panel, _jobs, _source = _panel()
    canvas = commands.canvas
    source = canvas.image_source
    panel.canvas_controller = canvas
    panel.mw = SimpleNamespace(canvas_controller=canvas)
    canvas.data_manager.current_project_id = "cv-test-project"
    canvas._project_generation = 0
    frame = CVFrame.from_roi_image(np.full((5, 7, 3), (10, 20, 30), np.uint8))
    frame.mask = np.arange(35, dtype=np.uint8).reshape(5, 7)
    panel._last_result_frame = frame
    panel.last_mask = frame.mask
    panel.last_roi = frame.image
    panel._result_publication_mask = panel.last_mask
    panel._result_publication_roi = panel.last_roi
    panel._result_publication = ResultPublication("runtime-job", "cv_apply", "cv-test-project", 0, "recipe-A", "context", "method")
    owner_request = SimpleNamespace(
        execution_recipe_hash="recipe-A", roi_rect=(0, 0, 7, 5),
        execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(
            canonical_source_ref=source.source_ref, source_revision=canvas.source_revision)),
    )
    commands.runtime.attach("cv", panel)
    adapter = commands.runtime.action_router.adapters["cv"]
    job_id = "a" * 32
    run = _Run(owner_request, {"canonical_source_sha256": source.context.source_image_sha256},
               "revision", state="completed", runtime_job_id="runtime-job", frame_owner=frame,
               result=_frame_evidence(frame, owner_request))
    adapter.workflow._runs[job_id] = run
    adapter.workflow._run_still_current = lambda candidate: candidate is run
    request = _request(commands, parent)
    session = commands.runtime.create_tool_session(request, commands.context)
    session.invoke("agent.use_competence", {"competence": "cv"})
    return parent, panel, adapter, job_id, request, session


@pytest.mark.parametrize("image_kind,first_pixel", [("result", bytes((30, 20, 10, 255))), ("mask", bytes((0, 0, 0, 255)))])
def test_cv_run_image_uses_accepted_output_and_transient_image_port(commands, frame_owner, image_kind, first_pixel):
    parent, _panel, _adapter, job_id, _request, session = _session(commands)
    result = session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": image_kind})
    assert result.payload["status"] == "applied", result
    image, = result.images
    assert image.rgba[:4] == first_pixel and (image.width, image.height) == (7, 5)
    assert image.source["parent_image_id"] == parent.image_id
    assert image.source["job_id"] == job_id and image.source["recipe_hash"] == "recipe-A"
    assert image.reference()["sha256"] != parent.reference()["sha256"]
    session.validate_images()  # validates the original, not derived pixel digest
    assert "rgba" not in json.dumps(result.payload).replace("rgba_pixels", "")
    assert result.payload["output"]["delivered_images"]["format"] == "cv_run_preview"
    assert not result.proposed_actions


def test_cv_run_image_blocks_unapproved_source_stale_publication_and_budget(commands, frame_owner):
    _parent, panel, adapter, job_id, _request, session = _session(commands)
    args = {"job_id": job_id, "image_kind": "mask"}
    run = adapter.workflow._runs[job_id]
    run.input_token["canonical_source_sha256"] = "0" * 64
    assert session.invoke("cv.inspect_run_image", args).payload["error_code"] == "agent.cv.run_image_unavailable"
    run.input_token["canonical_source_sha256"] = commands.canvas.image_source.context.source_image_sha256
    panel._result_publication = replace(panel._result_publication, run_id="other-job")
    assert not session.invoke("cv.inspect_run_image", args).images
    panel._result_publication = replace(panel._result_publication, run_id="runtime-job")
    for _ in range(6):
        assert session.invoke("cv.inspect_run_image", args).images
    assert session.invoke("cv.inspect_run_image", args).payload["error_code"] == "agent.cv.image_budget_exceeded"
    session.cancel()
    with pytest.raises(ToolCallCancelled):
        session.invoke("cv.inspect_run_image", args)


def test_cv_run_image_consent_and_revocation(commands, frame_owner):
    _parent, _panel, _adapter, job_id, _request, session = _session(commands)
    denied = commands.runtime.create_tool_session(commands.request, commands.context)
    denied.invoke("agent.use_competence", {"competence": "cv"})
    assert "cv.inspect_run_image" not in {row["name"] for row in denied.catalog}
    commands.settings.values["ai_agent.context.allow_images"] = False
    with pytest.raises(AgentImageError):
        session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "mask"})


def test_cv_run_image_bounds_preview_and_preserves_output_size(commands, frame_owner):
    _parent, panel, _adapter, job_id, _request, session = _session(commands)
    panel._last_result_frame.mask = np.full((100, 3000), 255, np.uint8)
    image, = session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "mask"}).images
    assert image.width == MAX_RUN_IMAGE_EDGE
    assert image.source["result_size"] == (3000, 100)
    assert max(image.width, image.height) <= MAX_RUN_IMAGE_EDGE


@pytest.mark.parametrize("nonvisual", ["base_only", "declared_text"])
def test_existing_run_never_substitutes_source_for_nonvisual_result(commands, frame_owner, nonvisual):
    _parent, panel, _adapter, job_id, _request, session = _session(commands)
    frame = panel._last_result_frame
    frame.base_image = np.zeros((5, 7, 3), np.uint8)
    if nonvisual == "base_only":
        frame.image = None
    else:
        frame.data["declared_result_kinds"] = ["text"]
    result = session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "result"})
    assert result.payload["error_code"] == "agent.cv.run_image_unavailable"
    assert not result.images


def test_cv_run_image_delivered_to_native_and_custom_with_correct_manifest(commands, frame_owner):
    _parent, _panel, _adapter, job_id, request, session = _session(commands)
    args = {"job_id": job_id, "image_kind": "mask"}
    service = AgentApplicationToolService(session, policy=build_llm_handoff_payload(request).policy)
    output = service.call_content("cv.inspect_run_image", args)
    assert output.content[1]["type"] == "image" and output.content[1]["mimeType"] == "image/png"
    paths = []
    image_flags = []

    def invoke(call):
        image_flags.append(call.preserve_image_resolution)
        if not call.image_path:
            return LLMInvokeResponse(_choice("cv.inspect_run_image", args), "p", "m")
        paths.append(Path(call.image_path))
        manifest = json.loads(call.user_prompt)["task_context"]["delivered_images"]
        assert manifest["format"] == "cv_run_preview"
        assert manifest["items"][0]["source"]["job_id"] == job_id
        item = manifest["items"][0]
        with Image.open(call.image_path) as image:
            assert image.size == (item["width"], item["height"])
        assert paths[-1].exists()
        return LLMInvokeResponse(json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "inspected"}), "p", "m")

    result = run_tool_agent(request, llm_runtime=SimpleNamespace(invoke=invoke),
                            invoke_request=LLMInvokeRequest("p", "agent", "", ""),
                            handoff=build_llm_handoff_payload(request), dispatcher=session,
                            progress=lambda _: None)
    assert result.status == "completed", result
    assert len(paths) == 1 and not paths[0].exists()
    assert image_flags == [False, True]
