from types import SimpleNamespace

import numpy as np
import sys
import pytest

from screen_selector.cv.programmable.contracts import (
    OperationContract, OperationPort, ContractError, default_params, publish_source,
    resolve_contract, validate_published_source,
)
from screen_selector.cv.programmable.library import ProgrammableOperationLibrary
from screen_selector.cv.methods.custom import PythonCodeCVMethod, declared_frame_inputs
from screen_selector.cv.methods.core.types import CVExecutionContext, CVFrame, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node, reconcile_graph_node_contracts
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def _params(inputs=(('image', 'image'),), outputs=(('image', 'image'),), source=None):
    params = default_params('python_code')
    params['contract'] = OperationContract(tuple(OperationPort(*p) for p in inputs),
                                       tuple(OperationPort(*p) for p in outputs)).to_dict()
    params['trusted_code'] = True
    return publish_source(params, source or 'def process(inputs):\n    return {"image": inputs["image"]}\n')


def _context(**kwargs):
    return CVExecutionContext(allow_custom_execution=True, python_executable=sys.executable, **kwargs)


def _graph(params, output_kind='text', input_key='image', output_key='text'):
    return GraphSpec(nodes=[build_graph_node('source_image', node_id='src'),
                            build_graph_node('python_code', node_id='custom', params=params),
                            build_graph_node('result_output', node_id='result')],
                     edges=[new_graph_edge('src', 'image', 'custom', input_key),
                            new_graph_edge('custom', output_key, 'result', output_kind)],
                     output_binding=GraphOutputBinding(result_node_id='result'))


def test_contract_and_source_are_versioned_and_bound():
    params = _params()
    assert validate_published_source(params)
    params['contract']['outputs'][0]['kind'] = 'mask'
    with pytest.raises(ContractError, match='contract has changed'):
        validate_published_source(params)
    params = _params()
    params['source'] += '# altered'
    with pytest.raises(ContractError, match='changed since publication'):
        validate_published_source(params)
    with pytest.raises(ContractError):
        resolve_contract({'contract': {'version': 2, 'inputs': [], 'outputs': []}}, 'python_code')


@pytest.mark.parametrize("obsolete_type", ("code_block", "agent_block"))
def test_obsolete_programmable_operation_types_are_rejected(obsolete_type):
    with pytest.raises(ContractError, match="Unknown programmable operation type"):
        resolve_contract({}, obsolete_type)


def test_single_executes_image_and_does_not_expose_frame_payloads():
    image = np.full((6, 7, 3), 15, np.uint8)
    params = _params(source='def process(inputs):\n    assert set(inputs) == {"image"}\n    return {"image": 255 - inputs["image"]}\n')
    frame = CVFrame.from_roi_image(image)
    frame.text = 'private unrelated input'
    result = PythonCodeCVMethod().run_node(frame, params, context=_context())
    assert np.all(result.image == 240)
    assert np.all(image == 15)
    assert result.text is None


def test_automatic_run_is_rejected_before_execution(monkeypatch):
    from screen_selector.cv.programmable import code_process
    monkeypatch.setattr(code_process, 'execute_code', lambda *a, **k: pytest.fail('unexpected execution'))
    result = PythonCodeCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2,2,3),np.uint8)), _params())
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == 'custom_method_contract'


@pytest.mark.parametrize("edit", [{"trusted_code": False}, {"source_digest": "0" * 64},
                                  {"source_contract_digest": "0" * 64}])
def test_python_preview_rejects_untrusted_or_changed_publication_before_process(monkeypatch, edit):
    from screen_selector.cv.programmable import code_process
    monkeypatch.setattr(code_process, "execute_code", lambda *a, **k: pytest.fail("unexpected execution"))
    params = _params()
    params.update(edit)
    result = PythonCodeCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)),
        params, context=CVExecutionContext(allow_python_code_preview=True, python_executable=sys.executable))
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR


def test_python_preview_permission_does_not_authorize_ai_request(monkeypatch):
    from screen_selector.cv.methods.custom import AIRequestCVMethod
    from screen_selector.cv.programmable import llm_execution
    monkeypatch.setattr(llm_execution, "execute_ai_request", lambda *a, **k: pytest.fail("unexpected model call"))
    result = AIRequestCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)),
        default_params("ai_request"), context=CVExecutionContext(allow_python_code_preview=True))
    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR


def test_nonimage_single_is_rejected_and_connected_empty_is_valid():
    params = _params(inputs=(('shapes','contours'),), outputs=(('answer','text'),),
                     source='def process(inputs):\n    assert set(inputs) == {"shapes"}\n    return {"answer": str(len(inputs["shapes"]))}\n')
    method = PythonCodeCVMethod()
    assert not method.resolve_descriptor(params).supports_ui
    frame = CVFrame.from_roi_image(np.zeros((2,2,3),np.uint8))
    assert method.run_node_result(frame, params, context=_context()).normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    result = method.run_node_result(frame, params, context=_context(connected_inputs={'shapes': []}))
    assert result.text == '0'
    missing = method.run_node_result(frame, params, context=_context(connected_inputs={}))
    assert missing.normalized_status() == CVResultStatus.USER_CONFIG_ERROR


def test_output_must_exactly_match_and_preserve_raster_geometry():
    image = CVFrame.from_roi_image(np.zeros((4,4,3),np.uint8))
    for source in ('def process(inputs):\n return {}',
                   'def process(inputs):\n return {"image": inputs["image"][:2]}'):
        result = PythonCodeCVMethod().run_node_result(image, _params(source=source), context=_context())
        assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR


def test_graph_resolves_instance_ports_and_arbitrary_keys():
    params = _params(inputs=(('pixels','image'),), outputs=(('answer','text'),),
                     source='def process(inputs):\n assert set(inputs) == {"pixels"}\n return {"answer": str(inputs["pixels"].shape[0])}')
    graph = _graph(params, input_key='pixels', output_key='answer')
    # Stored snapshots are not authority, but params own the instance contract.
    graph.nodes[1].inputs = ()
    resolved = reconcile_graph_node_contracts(graph).spec
    assert [p.key for p in resolved.nodes[1].inputs] == ['pixels']
    assert analyze_graph_spec(resolved).compatible
    frame, trace = run_method_flow_on_frame_traced(CVFrame.from_roi_image(np.zeros((6,7,3),np.uint8)),
        graph, panel=SimpleNamespace(_allow_custom_execution=True), python_executable=sys.executable)
    assert frame.text == '6', frame.issue_data()
    assert next(row for row in trace if row['id'] == 'custom')['runtime_state'] == 'executed'


def test_python_graph_routes_two_distinct_images_by_key():
    params = _params(
        inputs=(("left", "image"), ("right", "image"), ("missing", "image", True)),
        outputs=(("answer", "text"),),
        source='def process(inputs):\n'
               '    assert set(inputs) == {"left", "right"}\n'
               '    return {"answer": str([int(inputs[k][0, 0, 0]) for k in ("left", "right")])}',
    )
    graph = _graph(params, input_key="left", output_key="answer")
    graph.nodes.append(build_graph_node("preprocess_brightness_contrast", node_id="bright",
                                        params={"alpha": 1.0, "beta": 30}))
    graph.edges[:0] = [new_graph_edge("src", "image", "bright", "image"),
                       new_graph_edge("bright", "image", "custom", "right")]
    assert analyze_graph_spec(graph).compatible
    result, _ = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((6, 7, 3), 15, np.uint8)), graph,
        panel=SimpleNamespace(_allow_custom_execution=True), python_executable=sys.executable,
    )
    assert result.text == "[15, 45]", result.issue_data()


@pytest.mark.parametrize(("inputs", "outputs"), [
    ((), (("value", "text"),)),
    ((("a", "image"), ("b", "image", True)), (("value", "text"),)),
    ((("a", "image"),), (("one", "text"), ("two", "text"))),
])
def test_graph_only_ports_do_not_fit_one_frame_slot_per_kind(inputs, outputs):
    params = _params(inputs=inputs, outputs=outputs)
    contract = resolve_contract(params, "python_code")
    assert not contract.supports_linear
    assert not contract.supports_single_image
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8))
    for single in (True, False):
        with pytest.raises(ContractError, match="graph"):
            declared_frame_inputs(frame, params, "python_code", single=single)
    if inputs:
        assert not resolve_contract(params, "ai_request").supports_linear
    else:
        with pytest.raises(ContractError, match="VLM requests"):
            resolve_contract(params, "ai_request")


def test_python_can_produce_named_values_without_inputs():
    params = _params(inputs=(), outputs=(("low", "values"), ("high", "values"), ("label", "text")),
                     source='def process(inputs):\n    assert inputs == {}\n'
                            '    return {"low": None, "high": 12, "label": "range"}')
    result = PythonCodeCVMethod().run_node_result(
        CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)), params,
        context=_context(connected_inputs={}),
    )
    assert result.normalized_status() == CVResultStatus.OK, result.issues
    assert result.values is None
    assert result.port_outputs["low"].value is None
    assert result.port_outputs["high"].value == 12
    assert result.port_outputs["label"] == result.text == "range"


def test_ai_request_needs_named_branches_instead_of_python_lists():
    from screen_selector.cv.programmable.llm_execution import AIRequestError, execute_ai_request

    contract = OperationContract(
        (OperationPort("boxes", "detections", multi_input=True),),
        (OperationPort("picked", "detections"),),
    )
    with pytest.raises(AIRequestError, match="separate name"):
        execute_ai_request("Select", {"boxes": [[], []]}, contract, route=SimpleNamespace(),
                           invoke=lambda request: pytest.fail("unexpected model call"))


def test_python_port_keys_must_be_unique_only_within_their_direction():
    ports = tuple(OperationPort(f"input_{i}", "image") for i in range(10))
    contract = OperationContract(ports, (ports[0],))
    assert resolve_contract({"contract": contract.to_dict()}, "python_code") == contract
    with pytest.raises(ContractError, match="input port key 'input_0'"):
        OperationContract((*ports, OperationPort("input_0", "mask")), (ports[0],))


def test_python_settings_preserve_and_edit_repeated_ports(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QToolButton
    from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget

    params = _params(inputs=(("left", "image"), ("image_3", "text"), ("right", "image", True)),
                     outputs=(("low", "mask"), ("high", "mask")))
    widget = ProgrammableOperationSettingsWidget("python_code", params, wide_layout=True)
    qtbot.addWidget(widget)
    assert widget.input_ports.ports() == params["contract"]["inputs"]
    assert widget.output_ports.ports() == params["contract"]["outputs"]
    changes = []
    widget.params_changed.connect(changes.append)
    add = widget.findChild(QToolButton, "cvProgrammableInputAdd_image")
    assert add.accessibleName() and add.toolTip()
    qtbot.mouseClick(add, Qt.MouseButton.LeftButton)
    assert changes[-1]["contract"]["inputs"][-1]["key"] == "image_4"
    widget.input_ports.rows["image_4"][1].setText("center")
    widget.output_ports.rows["mask_2"][1].setText("upper")
    widget.retranslate_ui()
    edited = widget.get_params()
    assert [p["key"] for p in edited["contract"]["inputs"]] == ["left", "image_3", "right", "center"]
    assert edited["contract"]["inputs"][2]["optional"]
    assert [p["key"] for p in edited["contract"]["outputs"]] == ["low", "upper"]
    qtbot.mouseClick(widget.findChild(QToolButton, "cvProgrammableInputRemove_image_4"),
                     Qt.MouseButton.LeftButton)
    assert changes[-1]["contract"]["inputs"] == params["contract"]["inputs"]
    qtbot.mouseClick(widget.findChild(QToolButton, "cvProgrammableOutputAdd_mask"),
                     Qt.MouseButton.LeftButton)
    assert len(changes[-1]["contract"]["outputs"]) == 3
    widget.set_params(params)
    assert widget.input_ports.ports() == params["contract"]["inputs"]
    assert widget.output_ports.ports() == params["contract"]["outputs"]


def test_linear_python_step_uses_explicit_runtime_without_panel_settings():
    image = np.full((3, 4, 3), 7, np.uint8)
    spec = PipelineSpec(steps=[StepSpec(id='code', type='python_code', params=_params())])
    frame, _trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(image), spec,
        panel=SimpleNamespace(_allow_custom_execution=True),
        python_executable=sys.executable,
    )
    assert frame.normalized_status() == CVResultStatus.OK
    np.testing.assert_array_equal(frame.image, image)


@pytest.mark.parametrize("ports", ["{}", "{'optional': 'image?'}"])
def test_python_can_start_graph_without_a_connected_input(ports):
    params = publish_source(default_params("python_code"), f"""INPUTS = {ports}
OUTPUTS = {{"image": "text"}}
def process(inputs):
    assert inputs == {{}}
    return {{"image": "generated"}}""")
    params["trusted_code"] = True
    node = build_graph_node("python_code", node_id="custom", params=params)
    graph = GraphSpec(nodes=[node, build_graph_node("result_output", node_id="result")],
        edges=[new_graph_edge("custom", "image", "result", "text")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    assert analyze_graph_spec(graph).compatible
    frame, _ = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((6, 7, 3), np.uint8)), graph,
        panel=SimpleNamespace(_allow_custom_execution=True), python_executable=sys.executable,
    )
    assert frame.text == "generated", frame.issue_data()


def test_library_roundtrip_filters_single_and_does_not_inherit_permissions(tmp_path):
    library = ProgrammableOperationLibrary(tmp_path)
    image = library.save('Invert', 'python_code', _params())
    other = library.save('Contours count', 'python_code', _params(inputs=(('contours','contours'),), outputs=(('text','text'),)))
    assert image.supports_single_image
    assert not other.supports_single_image
    restored = library.load(image.id)
    assert restored.params['source_digest'] == image.params['source_digest']
    assert restored.params['trusted_code'] is False
    assert len(library.list_presets()) == 2
    assert library.delete(other.id)


def test_captured_worker_distinguishes_explicit_run_and_automatic_preview():
    from dataclasses import replace
    from test_cv_apply_recipe_transport import _capture_graph_request, _execute_request
    params = _params(outputs=(('text','text'),), source='def process(inputs):\n return {"text": "done"}')
    request = replace(_capture_graph_request(_graph(params), settings_snapshot={
        "runtime_dependencies": {"components": {"cv.runtime": {
            "selected_source": "custom", "custom_path": sys.executable,
        }}},
    }), automatic_revision=7)
    assert _execute_request(request).frame.text == 'done'
    blocked = _execute_request(replace(request, automatic=True)).frame
    assert blocked.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert any(issue['code'] == 'custom_method_contract' for issue in blocked.issue_data())


def test_captured_graph_ai_request_fanout_calls_provider_once_without_hidden_image(monkeypatch):
    from test_cv_apply_recipe_transport import _capture_graph_request, _execute_request
    from screen_selector.cv.programmable import llm_execution, model_route
    from screen_selector.cv.programmable import code_process
    contours = [np.array([[[0,0]],[[4,0]],[[4,4]]], np.int32)]
    producer = _params(outputs=(('shapes','contours'),))
    monkeypatch.setattr(code_process, 'execute_code', lambda *a, **k: {'shapes': contours})
    ai_request = default_params('ai_request')
    ai_request['instruction'] = 'Select all shapes and describe the result'
    ai_request['contract'] = OperationContract((OperationPort('candidates','contours'),),
        (OperationPort('chosen','contours'),OperationPort('description','text'))).to_dict()
    calls = []
    monkeypatch.setattr(model_route, 'prepare_route', lambda *a, **k: object())
    def execute(instruction, inputs, contract, **kwargs):
        assert set(inputs) == {'candidates'}
        calls.append(True)
        return SimpleNamespace(outputs={'chosen': inputs['candidates'], 'description': 'one'}, metrics={})
    monkeypatch.setattr(llm_execution, 'execute_ai_request', execute)
    graph = GraphSpec(nodes=[build_graph_node('source_image',node_id='src'),
        build_graph_node('python_code',node_id='producer',params=producer),
        build_graph_node('ai_request',node_id='ai_request',params=ai_request),
        build_graph_node('result_output',node_id='result')],
        edges=[new_graph_edge('src','image','producer','image'),
               new_graph_edge('producer','shapes','ai_request','candidates'),
               new_graph_edge('ai_request','chosen','result','contours'),
               new_graph_edge('ai_request','description','result','text')],
        output_binding=GraphOutputBinding(result_node_id='result'))
    result = _execute_request(_capture_graph_request(graph, settings_snapshot={
        'llm': {},
        'runtime_dependencies': {'components': {'cv.runtime': {
            'selected_source': 'custom', 'custom_path': sys.executable,
        }}},
    })).frame
    assert calls == [True]
    assert result.text == 'one', result.issue_data()
    assert len(result.contours) == 1


def test_saved_choices_use_captured_params_after_library_removed(tmp_path, monkeypatch):
    from screen_selector.cv.methods.core.registry import get_method
    library = ProgrammableOperationLibrary(tmp_path)
    preset = library.save('Snapshot', 'python_code', _params())
    library.delete(preset.id)
    method = get_method(preset.id)
    params = dict(preset.params, trusted_code=True)
    frame = method.run_node(CVFrame.from_roi_image(np.zeros((3,3,3),np.uint8)), params, context=_context())
    assert frame.image.shape == (3,3,3)


def test_invalid_imported_graph_contract_is_repairable():
    graph = _graph(_params(outputs=(('text','text'),)))
    graph.nodes[1].params['contract']['outputs'] = []
    report = analyze_graph_spec(graph)
    assert not report.compatible
    assert any('at least one output' in message for message in report.node_reports['custom'].issues)


def test_code_can_use_cv2_and_zero_mask_is_an_empty_success():
    params = _params(outputs=(('mask','mask'),), source='import cv2\ndef process(inputs):\n return {"mask": cv2.cvtColor(inputs["image"], cv2.COLOR_BGR2GRAY)}')
    result = PythonCodeCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((5,6,3),np.uint8)), params, context=_context())
    assert result.normalized_status() == CVResultStatus.OK_EMPTY
    assert result.mask.shape == (5,6)


def test_single_catalog_shows_only_image_compatible_saved_methods(tmp_path, monkeypatch):
    from screen_selector.cv.panel import method_catalog
    from screen_selector.cv.programmable import library as library_module
    lib = ProgrammableOperationLibrary(tmp_path)
    image = lib.save('Image method', 'python_code', _params())
    other = lib.save('Contours method', 'python_code', _params(inputs=(('contours','contours'),), outputs=(('text','text'),)))
    pair = lib.save('Pair', 'python_code', _params(inputs=(('left', 'image'), ('right', 'image'))))
    monkeypatch.setattr(library_module, 'ProgrammableOperationLibrary', lambda: lib)
    context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    entries = method_catalog.available_single_method_entries(SimpleNamespace(execution_context=context), presentation=False)
    keys = {row[2] for row in entries}
    assert {'PythonCode', 'AIRequest', image.id} <= keys
    assert other.id not in keys
    assert pair.id not in keys

