from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import time
import cv2
import numpy as np
import pytest
from PySide6.QtWidgets import QLabel, QWidget, QVBoxLayout
from test_selector_cv_metadata_persistence import _DummySaverPanel, _custom_method_contract, _attach_custom_saver_context, _returned_data

from screen_selector.cv.programmable.contracts import OperationContract, OperationPort, default_params, publish_source, ContractError
from screen_selector.cv.programmable.payloads import validate_outputs
from screen_selector.cv.programmable.values import CVValuePayload
from screen_selector.cv.programmable.wire import encode_memory_message, decode_memory_message, WireError
from screen_selector.cv.methods.core.types import CVFrame, CVResult, CVExecutionContext, CVResultStatus
from screen_selector.cv.methods.core.spatial import remap_detection_items
from screen_selector.cv.methods.custom import PythonCodeCVMethod
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, GraphOutputBinding, new_graph_edge
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.utils.geometry_preview import build_geometry_preview


IMAGE = np.full((100, 120, 3), (30, 45, 60), np.uint8)


def params(source, kinds):
    initial = default_params("python_code")
    initial["contract"] = OperationContract((OperationPort("image", "image"),), tuple(OperationPort(kind, kind) for kind in kinds)).to_dict()
    initial["trusted_code"] = True
    return publish_source(initial, source)


def context():
    return CVExecutionContext(allow_python_code_preview=True, python_executable=sys.executable)


@pytest.mark.parametrize("fmt,data", [
    ("rect_xywh", (12, 15, 30, 20)),
    ("rotated_rect", ((50, 40), (25, 15), -35)),
    ("polygon", np.array([[[10, 10]], [[20, 30]], [[30, 10]]], np.int32)),
    ("points", np.array([[[25, 40]], [[60, 30]]], np.float32)),
    ("line_segments", np.array([[[10, 10, 80, 50]]], np.int32)),
    ("hough_lines", np.array([[[30., 0.]]], np.float32)),
    ("circles", np.array([[[50, 50, 10, 99]]], np.float32)),
    ("ellipses", [((50, 40), (30, 12), 65)]),
    ("keypoints", [{"pt": [50, 50], "size": 12, "angle": 40}]),
    ("keypoints", [cv2.KeyPoint(50,50,12,40)]),
])
def test_explicit_opencv_geometry_formats_are_normalized_and_rendered(fmt, data):
    contract = OperationContract((OperationPort("image", "image"),), (OperationPort("elements", "elements"),))
    outputs = validate_outputs(contract, {"elements": [{"geometry_format": fmt, "data": data}]}, {"image": IMAGE})
    rendered = build_geometry_preview(elements=outputs["elements"], reference_image=IMAGE)
    assert rendered is not None and (rendered.width(), rendered.height()) == (120, 100)
    assert rendered.pixelColor(0, 0).getRgb()[:3] == (60, 45, 30)
    assert any(rendered.pixelColor(x, y).green() > 100 for y in range(100) for x in range(120))
    assert np.all(IMAGE[0, 0] == [30, 45, 60])


@pytest.mark.parametrize("value", [None, False, 0, [], {}, {"average": 7}, np.arange(12, dtype=np.float32).reshape(3, 4), np.array(5, dtype=np.int16)])
def test_values_preserve_presence_type_and_lossless_storage(value):
    payload = CVValuePayload(value)
    restored = CVValuePayload.from_data(json.loads(json.dumps(payload.to_data())))
    assert restored.summary() == payload.summary()
    if isinstance(value, np.ndarray):
        np.testing.assert_array_equal(restored.value, value)
        assert restored.value.dtype == value.dtype and restored.value.shape == value.shape
    else:
        assert restored.value == value
    frame = CVFrame().apply_result(CVResult(values=payload))
    assert frame.values is payload and frame.normalized_status() is CVResultStatus.OK
    assert frame.clone().values is payload


@pytest.mark.parametrize("value", [np.array([object()], dtype=object), np.array([float("nan")]), object()])
def test_values_reject_unsafe_objects_and_nonfinite_values(value):
    with pytest.raises(ValueError):
        CVValuePayload(value)


def test_values_decoder_rejects_oversize_and_mismatching_array_before_allocation(monkeypatch):
    monkeypatch.setattr(np, "frombuffer", lambda *a, **k: pytest.fail("allocated invalid array"))
    for shape, dtype in [([2**30], "float64"), ([2], "O"), ([3], "int32"), ([2], 123)]:
        with pytest.raises(ValueError):
            CVValuePayload.from_data({"schema": "screph.cv.values.v1", "payload": {"type": "ndarray", "shape": shape, "dtype": dtype, "bytes_base64": ""}})


def test_real_opencv_keypoint_and_match_use_safe_worker_wire(tmp_path):
    encoded = encode_memory_message({"elements": [{"geometry_format": "keypoints", "data": [cv2.KeyPoint(20, 30, 8, 45)]}],
                                     "values": [cv2.DMatch(1, 2, 3.5)]}, identity={})
    returned, _ = decode_memory_message(encoded, expected_identity={})
    assert returned["elements"][0]["data"][0]["pt"] == [20., 30.]
    assert returned["values"][0] == {"opencv_type": "DMatch", "queryIdx": 1, "trainIdx": 2, "imgIdx": -1, "distance": 3.5}


def test_plain_numeric_tuple_is_not_inferred_as_geometry():
    assert build_geometry_preview(elements=[{"statistics": [10, 20, 30, 40]}], reference_image=IMAGE) is None
    contract = OperationContract((OperationPort("image", "image"),), (OperationPort("elements", "elements"),))
    with pytest.raises(ContractError):
        validate_outputs(contract, {"elements": [(10, 20, 30, 40)]}, {"image": IMAGE})


@pytest.mark.parametrize("record", [
    {"geometry_format":"guess", "data":[1,2,3,4]},
    {"geometry_format":"line_segments", "data":[[1,2,3]]},
    {"geometry_format":"circles", "data":[[1,2,-3]]},
    {"geometry_format":"keypoints", "data":[{"pt":[1,2],"size":3,"angle":"invalid"}]},
])
def test_malformed_geometry_is_rejected_at_the_output_boundary(record):
    contract = OperationContract((OperationPort("image","image"),),(OperationPort("elements","elements"),))
    with pytest.raises(ContractError):
        validate_outputs(contract,{"elements":[record]},{"image":IMAGE})


def test_geometry_preview_respects_nonrectangular_roi_shape():
    from screen_selector.cv.async_ops.processing import _clip_frame_to_roi_shape
    frame = CVFrame.from_roi_image(IMAGE)
    frame.preview_qimg = build_geometry_preview(elements=[{"geometry_type":"polyline","points":[[5,50],[110,50]],"closed":False}],reference_image=IMAGE)
    shape_mask = np.zeros(IMAGE.shape[:2],np.uint8)
    shape_mask[:,40:80] = 255
    clipped = _clip_frame_to_roi_shape(frame,shape_mask)
    assert clipped.preview_qimg.pixelColor(5,50).alpha() == 0
    assert clipped.preview_qimg.pixelColor(60,50).green() > 100


def test_ai_request_values_ports_are_rejected_before_execution():
    from screen_selector.cv.programmable.contracts import resolve_contract
    with pytest.raises(ContractError,match="Python operations"):
        resolve_contract({"contract":OperationContract((OperationPort("values","values"),),(OperationPort("text","text"),)).to_dict()},"ai_request")


@pytest.mark.parametrize("mode", ["single", "linear", "graph"])
def test_real_python_preview_mixed_outputs_and_nonvisual_replacement(mode):
    source = 'import cv2\nimport numpy as np\ndef process(inputs):\n    return {"image": 255-inputs["image"], "elements": [{"geometry_format": "keypoints", "data": [cv2.KeyPoint(50,50,12)]}], "values": np.arange(6,dtype=np.int16).reshape(2,3)}\n'
    p = params(source, ("image", "elements", "values"))
    def run(p):
        if mode == "single":
            return PythonCodeCVMethod().run_node(CVFrame.from_roi_image(IMAGE), p, context=context())
        panel = SimpleNamespace(_allow_python_code_preview=True)
        if mode == "linear":
            frame, _ = run_pipeline_on_frame_traced(CVFrame.from_roi_image(IMAGE), PipelineSpec(steps=[StepSpec(id="code",type="python_code",params=p)]), panel=panel, python_executable=sys.executable)
        else:
            graph = GraphSpec(nodes=[build_graph_node("source_image",node_id="src"), build_graph_node("python_code",node_id="code",params=p), build_graph_node("result_output",node_id="result")],
                edges=[new_graph_edge("src","image","code","image"), *[new_graph_edge("code",port["key"],"result",port["kind"]) for port in p["contract"]["outputs"]]], output_binding=GraphOutputBinding(result_node_id="result"))
            frame, _ = run_method_flow_on_frame_traced(CVFrame.from_roi_image(IMAGE), graph, panel=panel, python_executable=sys.executable)
        return frame
    mixed = run(p)
    assert mixed.normalized_status() is CVResultStatus.OK
    assert mixed.preview_qimg is not None and mixed.elements and mixed.values.value.shape == (2,3)
    assert mixed.preview_qimg.pixelColor(0,0).getRgb()[:3] == (195,210,225)
    for literal in ("None", "False", "0", "{}", "[]"):
        nonvisual = run(params(f'def process(inputs):\n    return {{"values": {literal}}}\n', ("values",)))
        assert nonvisual.normalized_status() is CVResultStatus.OK
        assert nonvisual.values is not None and nonvisual.preview_qimg is None
        assert nonvisual.elements is None and nonvisual.mask is None


def test_geometry_remaps_to_base_roi_instead_of_retaining_current_coordinates():
    items = [{"geometry_type": "polyline", "points": [[10, 20], [30, 40]], "closed": False},
             {"geometry_type": "keypoint", "pt": [10, 20], "size": 8, "angle": 0}]
    remapped = remap_detection_items(items, np.array([[2,0,5],[0,3,7],[0,0,1]], np.float64))
    assert remapped[0]["points"] == [[25., 67.], [65.,127.]]
    assert remapped[1]["pt"] == [25.,67.] and remapped[1]["support_points"]


def test_real_preview_widget_publishes_mixed_then_null_without_save(qtbot, monkeypatch):
    from screen_selector.cv.panel import apply_handler
    from screen_selector.cv.results import cv_saver
    from screen_selector.cv.result_store.package_writer import build_returned_data_projection
    from screen_selector.cv.pipeline.result_identity import displayed_publication
    from test_cv_apply_recipe_transport import _capture_graph_request, _execute_request
    from runtime.qt_jobs import JobRequest, JobResult, JobStatus

    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    preview = QLabel()
    preview.setMinimumSize(360, 250)
    layout.addWidget(preview)
    metrics = QLabel()
    layout.addWidget(metrics)
    emitted, overlays = [], []
    panel = SimpleNamespace(preview=preview, metrics_label=metrics, result_ready=SimpleNamespace(emit=emitted.append),
        _format_metrics_label=lambda mode: "", _update_overlay_for_roi=lambda: overlays.append("updated"),
        mw=SimpleNamespace(canvas_controller=SimpleNamespace(data_manager=SimpleNamespace(current_project_id="test-project"), _project_generation=1)),
        _auto_save_on_apply=True)
    monkeypatch.setattr(apply_handler, "clear_overlay", lambda p: overlays.append("cleared"))
    monkeypatch.setattr(cv_saver, "save_preview_to_results", lambda *a, **k: pytest.fail("transient preview persisted"))
    monkeypatch.setattr(cv_saver, "save_mask_to_results", lambda *a, **k: pytest.fail("transient mask persisted"))
    settings = {"runtime_dependencies": {"components": {"cv.runtime": {"selected_source":"custom", "custom_path":sys.executable}}}}
    def publish(p, job_id):
        request = _capture_graph_request(None, pipeline_spec=PipelineSpec(steps=[StepSpec(id="code",type="python_code",params=p)]), settings_snapshot=settings, force_save=False)
        worker = _execute_request(request)
        panel.roi_source_router = SimpleNamespace(descriptor=SimpleNamespace(available=True, token=SimpleNamespace(to_dict=request.roi_input_token)))
        panel._full_image_processor = SimpleNamespace(store_full_mask=lambda *args: pytest.fail("no mask returned"))
        job = JobRequest(job_id=job_id, operation="cv_apply", generation=1, context_revision=request.context_revision,
                         created_monotonic=time.monotonic(), deadline_monotonic=None)
        result = JobResult(request=job, status=JobStatus.SUCCEEDED, value=worker)
        receipt = apply_handler._handle_apply_job_result(panel, result, request)
        assert receipt.accepted and receipt.reason == "published"
        assert displayed_publication(panel).run_id == job_id
        assert panel._last_result_frame.values is not None
        assert emitted[-1]["result_kind"] == "live_preview" and emitted[-1]["save_requested"] is False
        return worker.frame
    mixed = publish(params('def process(inputs):\n    return {"elements":[{"geometry_format":"rect_xywh","data":[1,1,5,4]}], "values":0}\n', ("elements","values")), "mixed")
    assert not preview.pixmap().isNull()
    window.show()
    qtbot.waitExposed(window)
    artifact = Path('.tmp-py/cv-geometry-preview')
    artifact.mkdir(parents=True, exist_ok=True)
    assert window.grab().save(str(artifact / 'mixed.png'))
    null = publish(params('def process(inputs):\n    return {"values":None}\n', ("values",)), "null")
    assert preview.pixmap().isNull() and overlays[-1] == "cleared"
    assert null.values.summary() == {"classification":"null"}
    stored = build_returned_data_projection(result_payloads=cv_saver._build_result_payloads(panel, null), metrics_payload={}, mask=None, contours=None)
    assert CVValuePayload.from_data(stored["values"]).value is None
    assert window.grab().save(str(artifact / 'nonvisual.png'))


def test_multiformat_geometry_widget_artifact(qtbot):
    from PySide6.QtGui import QPixmap
    from screen_selector.cv.programmable.payloads import validate_outputs
    image = np.zeros((400,640,3), np.uint8)
    image[:] = (45, 40, 35)
    image[40:360,40:600] = (70,65,60)
    records = [
        {"geometry_format":"rotated_rect", "data": ((150,120),(130,65),-25)},
        {"geometry_format":"line_segments", "data": np.array([[[70,300,280,250]]], np.int32)},
        {"geometry_format":"hough_lines", "data": np.array([[[320,0]]],np.float32)},
        {"geometry_format":"ellipses", "data": [((450,120),(160,80),35)]},
        {"geometry_format":"circles", "data": np.array([[[480,280,48]]],np.float32)},
        {"geometry_format":"keypoints", "data": [{"pt":[365,310],"size":25,"angle":45}]},
    ]
    contract = OperationContract((OperationPort("image","image"),),(OperationPort("elements","elements"),))
    output = validate_outputs(contract, {"elements":records}, {"image":image})
    contour = np.array([[[65,195]],[[150,190]],[[200,230]],[[90,245]]],np.int32)
    rendered = build_geometry_preview(elements=output["elements"], contours=[contour], reference_image=image)
    widget = QLabel()
    qtbot.addWidget(widget)
    widget.setPixmap(QPixmap.fromImage(rendered))
    widget.show()
    qtbot.waitExposed(widget)
    assert rendered.width() == 640 and rendered.height() == 400
    artifact = Path('.tmp-py/cv-geometry-preview')
    artifact.mkdir(parents=True,exist_ok=True)
    assert widget.grab().save(str(artifact/'formats.png'))


def test_values_lossless_envelope_is_not_truncated_by_result_writer():
    from screen_selector.cv.result_store.package_writer import _safe_json_value, build_returned_data_projection
    value = np.arange(12,dtype=np.uint16).reshape(3,4)
    for _ in range(15):
        value = {"nested":value}
    payload = CVValuePayload(value)
    stored = _safe_json_value(build_returned_data_projection(result_payloads={"values":payload}, metrics_payload={},mask=None,contours=None))
    result = CVValuePayload.from_data(stored["values"]).value
    for _ in range(15):
        result = result["nested"]
    np.testing.assert_array_equal(result, np.arange(12,dtype=np.uint16).reshape(3,4))


@pytest.mark.parametrize("value", [None, False, np.arange(12,dtype=np.int16).reshape(3,4)])
def test_values_only_result_is_saved_without_fake_image_and_actual_data_retained(tmp_path, value):
    from screen_selector.selector.domain.models import ScreenElement
    from screen_selector.cv.results.cv_saver import save_preview_to_results
    roi = np.full((4,5,3),20,np.uint8)
    frame = CVFrame.from_roi_image(roi).apply_result(CVResult(values=CVValuePayload(value),replace_derived_payloads=True))
    panel = _DummySaverPanel("PythonCode", {"contract":_custom_method_contract("values")})
    panel.last_mask = None
    panel.last_contours = None
    panel.last_values = frame.values
    element = ScreenElement(0,0,5,4,id="1",name="ROI")
    _attach_custom_saver_context(panel,tmp_path,element,roi)
    entry = save_preview_to_results(panel,None,overwrite=False,result_frame=frame)
    assert entry is not None and entry.image_path == "" and entry.output_kind == "values"
    assert entry.cv_metadata["primary_output_source"] == "structured_result"
    assert all(str(asset.get("mime") or "") != "image/png" for asset in entry.cv_metadata["assets"])
    stored = _returned_data(entry.cv_metadata)
    assert "values" in stored["canonical_payload_keys"]
    restored = CVValuePayload.from_data(stored["values"])
    assert restored.summary() == frame.values.summary()
    if isinstance(value,np.ndarray):
        np.testing.assert_array_equal(restored.value,value)
    else:
        assert restored.value == value
    from test_selector_cv_metadata_persistence import _canonical_source_element, _DummyCanvasController
    from screen_selector.selector.persistence.data_manager import DataManager
    project_element = _canonical_source_element(x1=0,y1=0,x2=5,y2=4,id="1",name="ROI",image_series=[entry],properties={})
    project_path = tmp_path / 'values-project.json'
    manager = DataManager(_DummyCanvasController({"1":project_element}))
    assert manager.save_annotations(str(project_path),project_name="Values only")
    reopened = DataManager(_DummyCanvasController())
    assert reopened.load_annotations(str(project_path)).elements_loaded
    loaded = next(iter(reopened.graph_manager.elements.values())).image_series[0]
    assert loaded.output_kind == "values" and loaded.image_path == ""
    final = CVValuePayload.from_data(loaded.cv_metadata["result_payloads"]["values"])
    assert final.summary() == restored.summary()
    if isinstance(value,np.ndarray):
        np.testing.assert_array_equal(final.value,value)
    else:
        assert final.value == value
