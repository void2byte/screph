from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType

import numpy as np
import pytest
from PIL import Image

from llm.core.contracts import LLMProfile, LLMUsage
from llm.core.chatgpt_runtime import _output_schema
from screen_selector.cv.programmable.contracts import OperationContract, OperationPort
from screen_selector.cv.programmable.generation import generate_code
from screen_selector.cv.programmable.llm_execution import AIRequestError, execute_ai_request
from screen_selector.cv.programmable import model_route
from screen_selector.cv.programmable.model_route import PreparedModelRoute


class _Response:
    def __init__(self, text: str, *, error_code=""):
        self.text = text
        self.profile_id = "selected"
        self.model = "openai/gpt-test"
        self.latency_ms = 12
        self.usage = LLMUsage(prompt_tokens=2, completion_tokens=3)
        self.error_code = error_code


def _route(*, image=False, role="agent", kind="direct"):
    profile = LLMProfile("selected", "Selected", kind, "openai/gpt-test")
    return PreparedModelRoute(
        role=role,
        profile_id=profile.id,
        model_id=profile.model,
        profile=profile,
        capabilities=MappingProxyType({"accepts_images": image, "structured_json": True}),
        _profile_service=object(),
    )


def _invoke(payload, seen=None):
    def invoke(request):
        if seen is not None:
            seen.append(request)
        return _Response(json.dumps(payload))
    return invoke


def test_capability_snapshot_uses_cached_chatgpt_model_modalities(monkeypatch):
    profile = LLMProfile("account", "Account", "chatgpt", "account-only-model")
    cached_model = type("Model", (), {"id": "account-only-model", "modalities": ("text", "image")})()
    service = type("Service", (), {"snapshot": type("State", (), {"models": (cached_model,)})()})()
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: service)
    snapshot = model_route._capability_snapshot(profile, profile.model, settings_manager=object())
    assert snapshot["accepts_images"] is True


def test_ai_request_returns_bounded_text_and_uses_single_frozen_request():
    contract = OperationContract((OperationPort("prompt", "text"),), (OperationPort("answer", "text"),))
    requests = []
    result = execute_ai_request(
        "Summarize", {"prompt": "visible OCR"}, contract, route=_route(),
        invoke=_invoke({"status": "selected", "outputs": {"answer": "found"}}, requests),
    )
    assert result.outputs == {"answer": "found"}
    assert result.metrics["completion_tokens"] == 3
    request = requests[0]
    assert request.expected_profile.id == "selected"
    assert request.retry_count == 0
    assert request.image_path is None
    assert request.allow_tool_calls_passthrough is False
    assert request.response_format == {"type": "json_object"}


def test_chatgpt_ai_request_schema_is_runtime_accepted_and_covers_mixed_outputs():
    contract = OperationContract(
        (OperationPort("candidates", "detections"),),
        (OperationPort("answer", "text"), OperationPort("kept", "detections")),
    )
    original = [{"id": "save", "bbox": [1, 2, 3, 4], "label": "Save"}]

    def invoke(request):
        assert request.response_format["type"] == "json_schema"
        assert request.response_format["json_schema"]["strict"] is True
        schema = _output_schema(request.response_format)
        assert schema["additionalProperties"] is False
        assert schema["required"] == ["status", "outputs"]
        outputs = schema["properties"]["outputs"]
        assert outputs["additionalProperties"] is False
        assert outputs["required"] == ["answer", "kept"]
        assert outputs["properties"]["answer"] == {"type": "string", "maxLength": 16 * 1024}
        selection = outputs["properties"]["kept"]
        assert selection["additionalProperties"] is False
        assert selection["required"] == ["selected_ids"]
        assert selection["properties"]["selected_ids"]["items"] == {"type": "string"}
        return _Response(json.dumps({
            "status": "selected",
            "outputs": {"answer": "Save", "kept": {"selected_ids": ["save"]}},
        }))

    result = execute_ai_request(
        "Find the Save button",
        {"candidates": original},
        contract,
        route=_route(kind="chatgpt"),
        invoke=invoke,
    )
    assert result.outputs == {"answer": "Save", "kept": [original[0]]}


def test_ai_request_reconstructs_selected_original_geometry_without_rewriting():
    contract = OperationContract(
        (OperationPort("candidates", "contours"),), (OperationPort("kept", "contours"),)
    )
    original = [
        {"id": "a", "geometry": [[[1, 2]], [[3, 4]]], "label": "first"},
        {"id": "b", "geometry": [[[5, 6]]], "label": "second"},
    ]
    result = execute_ai_request(
        "Select", {"candidates": original}, contract, route=_route(),
        invoke=_invoke({"status": "selected", "outputs": {"kept": {"selected_ids": ["b"]}}}),
    )
    assert result.outputs["kept"] == [original[1]]
    assert result.outputs["kept"][0] is original[1]


def test_ai_request_sends_allowlisted_detection_semantics_and_returns_exact_record():
    contract = OperationContract(
        (OperationPort("candidates", "detections"),), (OperationPort("kept", "detections"),)
    )
    original = [{
        "id": "save", "bbox": [10, 20, 50, 30], "class_name": "button",
        "confidence": 0.91, "text": "Save", "private_metadata": "do not send",
    }]
    def invoke(request):
        item = json.loads(request.user_prompt)["inputs"]["ports"]["candidates"]["items"][0]
        assert item == {
            "id": "save", "geometry": {"bbox": [10, 20, 50, 30]},
            "semantic": {"class_name": "button", "confidence": 0.91, "text": "Save"},
        }
        return _Response(json.dumps({"status": "selected", "outputs": {"kept": {"selected_ids": ["save"]}}}))
    result = execute_ai_request("Select save", {"candidates": original}, contract, route=_route(), invoke=invoke)
    assert result.outputs["kept"][0] is original[0]


def test_ai_request_rejects_detection_record_without_known_geometry():
    contract = OperationContract((OperationPort("candidates", "detections"),), (OperationPort("kept", "detections"),))
    with pytest.raises(AIRequestError, match="recognized"):
        execute_ai_request("Select", {"candidates": [{"id": "x", "label": "button"}]}, contract,
                      route=_route(), invoke=lambda request: pytest.fail("must not dispatch"))


def test_geometry_selection_distinguishes_same_id_from_two_named_inputs():
    contract = OperationContract(
        (OperationPort("left", "detections"), OperationPort("right", "detections")),
        (OperationPort("keep", "detections"), OperationPort("drop", "detections")),
    )
    left = {"id": "button", "bbox": [1, 2, 3, 4]}
    right = {"id": "button", "bbox": [21, 22, 23, 24]}

    def invoke(request):
        ports = json.loads(request.user_prompt)["inputs"]["ports"]
        assert ports["left"]["items"][0]["id"] == "left:button"
        assert ports["right"]["items"][0]["id"] == "right:button"
        return _Response(json.dumps({"status": "selected", "outputs": {
            "keep": {"selected_ids": ["right:button"]}, "drop": {"selected_ids": ["left:button"]},
        }}))

    result = execute_ai_request("Select", {"left": [left], "right": [right]}, contract,
                                route=_route(), invoke=invoke)
    assert result.outputs["keep"][0] is right
    assert result.outputs["drop"][0] is left
    assert left["id"] == right["id"] == "button"
    with pytest.raises(AIRequestError, match="unknown or duplicate"):
        execute_ai_request("Select", {"left": [left], "right": [right]}, contract, route=_route(),
                           invoke=_invoke({"status": "selected", "outputs": {
                               "keep": {"selected_ids": ["button"]}, "drop": {"selected_ids": []},
                           }}))


def test_graph_routes_multiple_images_and_text_outputs_with_one_model_call(monkeypatch):
    from types import SimpleNamespace
    from llm.core.image_inputs import image_input_paths
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphOutputBinding, GraphSpec, new_graph_edge
    from screen_selector.cv.programmable import llm_execution
    from screen_selector.cv.programmable.contracts import default_params

    contract = OperationContract(
        tuple(OperationPort(name, "image") for name in ("left", "center", "right")),
        (OperationPort("detail", "text"), OperationPort("summary", "text")),
    )
    params = dict(default_params("ai_request"), instruction="Compare", allow_image_upload=True,
                  contract=contract.to_dict())
    graph = GraphSpec(
        nodes=[build_graph_node("source_image", node_id="src"),
               build_graph_node("ai_request", node_id="ask", params=params),
               build_graph_node("result_output", node_id="out")],
        edges=[new_graph_edge("src", "image", "ask", port.key) for port in reversed(contract.inputs)]
              + [new_graph_edge("ask", "summary", "out", "text")],
        output_binding=GraphOutputBinding(result_node_id="out"),
    )
    assert not compile_graph_spec(graph).linear_pipeline_exportable
    paths = []

    def invoke(request, route, callback):
        paths.extend(image_input_paths(request))
        ports = json.loads(request.user_prompt)["inputs"]["ports"]
        assert [ports[p.key]["attachment_index"] for p in contract.inputs] == [0, 1, 2]
        return _Response(json.dumps({"status": "selected", "outputs": {"detail": "a", "summary": "b"}}))

    monkeypatch.setattr(model_route, "prepare_route", lambda *a, **k: _route(image=True))
    monkeypatch.setattr(llm_execution, "_invoke", invoke)
    panel = SimpleNamespace(_allow_custom_execution=True, mw=SimpleNamespace(settings_manager=object()))
    frame, _ = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((8, 8, 3), np.uint8)),
                                               graph, panel=panel)
    assert frame.text == "b", frame.issue_data()
    assert len(paths) == 3 and not any(p.exists() for p in paths)


@pytest.mark.parametrize("ids", [["unknown"], ["a", "a"]])
def test_ai_request_rejects_unknown_or_duplicate_geometry_ids(ids):
    contract = OperationContract((OperationPort("items", "detections"),), (OperationPort("kept", "detections"),))
    with pytest.raises(AIRequestError, match="unknown or duplicate") as exc:
        execute_ai_request(
            "Select", {"items": [{"id": "a", "geometry": {"x": 1, "y": 2}}]}, contract,
            route=_route(), invoke=_invoke({"status": "selected", "outputs": {"kept": {"selected_ids": ids}}}),
        )
    assert exc.value.code == "invalid_selection"


@pytest.mark.parametrize("status", ["insufficient_input", "refusal"])
def test_ai_request_does_not_turn_insufficient_or_refusal_into_empty_success(status):
    contract = OperationContract((OperationPort("prompt", "text"),), (OperationPort("answer", "text"),))
    with pytest.raises(AIRequestError) as exc:
        execute_ai_request("help", {"prompt": "x"}, contract, route=_route(), invoke=_invoke({"status": status, "outputs": {}}))
    assert exc.value.code == status


def test_ai_request_none_requires_empty_text_output():
    contract = OperationContract((OperationPort("prompt", "text"),), (OperationPort("answer", "text"),))
    with pytest.raises(AIRequestError) as exc:
        execute_ai_request("help", {"prompt": "x"}, contract, route=_route(), invoke=_invoke({"status": "none", "outputs": {"answer": "invented"}}))
    assert exc.value.code == "invalid_none"


def test_ai_request_preserves_provider_error_code_before_json_parsing():
    contract = OperationContract((OperationPort("prompt", "text"),), (OperationPort("answer", "text"),))
    with pytest.raises(AIRequestError) as exc:
        execute_ai_request("help", {"prompt": "x"}, contract, route=_route(),
                      invoke=lambda request: _Response("not json", error_code="timeout"))
    assert exc.value.code == "timeout"


def test_ai_request_cancellation_prevents_dispatch():
    contract = OperationContract((OperationPort("prompt", "text"),), (OperationPort("answer", "text"),))
    with pytest.raises(AIRequestError) as exc:
        execute_ai_request("help", {"prompt": "x"}, contract, route=_route(), cancel_requested=lambda: True, invoke=lambda request: pytest.fail("must not dispatch"))
    assert exc.value.code == "cancelled"


def test_image_input_is_a_real_temporary_attachment_and_its_pixels_are_decodable():
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("answer", "text"),))
    frame = np.array([[[1, 2, 3], [40, 50, 60]]], dtype=np.uint8)
    paths = []
    def invoke(request):
        assert len(request.image_paths) == 1
        path = request.image_paths[0]
        assert Path(path).is_file()
        paths.append(path)
        assert np.array_equal(np.asarray(Image.open(path)), frame[:, :, ::-1])
        return _Response(json.dumps({"status": "selected", "outputs": {"answer": "ok"}}))
    execute_ai_request(
        "describe", {"frame": frame}, contract, route=_route(image=True),
        metadata={"source_identity": "canvas-source", "image_dimensions": {"width": 20, "height": 10}},
        invoke=invoke,
    )
    assert not Path(paths[0]).exists()


def test_raster_attachment_indexes_bind_declared_image_and_mask_ports():
    contract = OperationContract(
        (OperationPort("frame", "image"), OperationPort("roi_mask", "mask")),
        (OperationPort("answer", "text"),),
    )
    frame = np.array([[[1, 2, 3]]], dtype=np.uint8)
    mask = np.array([[255]], dtype=np.uint8)
    def invoke(request):
        prompt = json.loads(request.user_prompt)
        ports = prompt["inputs"]["ports"]
        assert ports["frame"]["attachment_index"] == 0
        assert ports["roi_mask"]["attachment_index"] == 1
        assert ports["frame"]["attachment_format"] == "png"
        assert np.array_equal(np.asarray(Image.open(request.image_paths[0])), frame[:, :, ::-1])
        assert np.array_equal(np.asarray(Image.open(request.image_paths[1])), mask)
        return _Response(json.dumps({"status": "selected", "outputs": {"answer": "ok"}}))
    execute_ai_request("describe", {"frame": frame, "roi_mask": mask}, contract,
                  route=_route(image=True), invoke=invoke)


@pytest.mark.parametrize("frame", [
    np.array([[1, 2]], dtype=np.uint8),
    np.array([[[1], [2]]], dtype=np.uint8),
])
def test_grayscale_image_forms_allowed_by_the_shared_payload_contract_are_attached(frame):
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("answer", "text"),))
    def invoke(request):
        decoded = np.asarray(Image.open(request.image_paths[0]))
        assert np.array_equal(decoded, np.squeeze(frame, axis=2) if frame.ndim == 3 else frame)
        return _Response(json.dumps({"status": "selected", "outputs": {"answer": "ok"}}))
    execute_ai_request("describe", {"frame": frame}, contract, route=_route(image=True), invoke=invoke)


def test_mask_input_is_attached_as_single_channel_png():
    contract = OperationContract((OperationPort("mask", "mask"),), (OperationPort("answer", "text"),))
    mask = np.array([[0, 255], [10, 30]], dtype=np.uint8)
    def invoke(request):
        assert len(request.image_paths) == 1
        decoded = np.asarray(Image.open(request.image_paths[0]))
        assert np.array_equal(decoded, mask)
        return _Response(json.dumps({"status": "selected", "outputs": {"answer": "ok"}}))
    execute_ai_request("describe", {"mask": mask}, contract, route=_route(image=True), invoke=invoke)


@pytest.mark.parametrize("outcome", ["error", "cancel"])
def test_image_attachment_is_cleaned_after_error_or_cancellation(outcome):
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("answer", "text"),))
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    paths, cancelled = [], [False]
    def invoke(request):
        paths.extend(request.image_paths)
        assert Path(paths[0]).exists()
        if outcome == "error":
            raise RuntimeError("transport failed")
        cancelled[0] = True
        return _Response(json.dumps({"status": "selected", "outputs": {"answer": "ok"}}))
    with pytest.raises((RuntimeError, AIRequestError)):
        execute_ai_request("describe", {"frame": frame}, contract, route=_route(image=True),
                      cancel_requested=lambda: cancelled[0], invoke=invoke)
    assert paths and not Path(paths[0]).exists()


def test_code_generator_validates_the_returned_process_function():
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("result", "image"),))
    generated = generate_code(
        "Copy the input", contract, route=_route(role="codegen"),
        invoke=_invoke({"source": "def process(inputs):\n    return {'result': inputs['frame']}\n", "summary": "Copies frame."}),
    )
    assert generated.summary == "Copies frame."
    with pytest.raises(AIRequestError, match="Python code operation contract"):
        generate_code("bad", contract, route=_route(role="codegen"), invoke=_invoke({"source": "x = 1", "summary": "bad"}))


def test_chatgpt_code_generation_schema_is_runtime_accepted():
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("result", "image"),))

    def invoke(request):
        assert request.response_format["type"] == "json_schema"
        assert request.response_format["json_schema"]["strict"] is True
        schema = _output_schema(request.response_format)
        assert schema == {
            "type": "object",
            "additionalProperties": False,
            "required": ["source", "summary"],
            "properties": {
                "source": {"type": "string", "maxLength": 64 * 1024},
                "summary": {"type": "string", "maxLength": 4096},
            },
        }
        return _Response(json.dumps({
            "source": "def process(inputs):\n    return {'result': inputs['frame']}\n",
            "summary": "Copies frame.",
        }))

    generated = generate_code("Copy frame", contract, route=_route(role="codegen", kind="chatgpt"), invoke=invoke)
    assert generated.summary == "Copies frame."


def test_code_generator_preserves_provider_error_code_before_json_parsing():
    contract = OperationContract((OperationPort("frame", "image"),), (OperationPort("result", "image"),))
    with pytest.raises(AIRequestError) as exc:
        generate_code(
            "Copy the input",
            contract,
            route=_route(role="codegen"),
            invoke=lambda request: _Response("not json", error_code="timeout"),
        )
    assert exc.value.code == "timeout"
