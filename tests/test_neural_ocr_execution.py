"""Bounded OCR execution and native geometry without optional model downloads."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from screen_selector.cv.methods.text_ocr.neural_records import neural_records
from vision import ocr_neural


BACKEND = "rapidocr_ppocrv6_tiny"


def _quad(x=2, y=4, width=8, height=6):
    return [[x, y], [x + width, y], [x + width, y + height], [x, y + height]]


def _line():
    return {"text": "AB CD", "line_id": 0, "score": .9, "quad": _quad(2, 4, 20, 6),
            "characters": [
                {"text": char, "score": .8, "quad": _quad(2 + i * 4, 4, 4, 6)}
                for i, char in enumerate("ABCD")
            ]}


def _records(line):
    return neural_records({"lines": [line]}, width=60, height=40, scale=2, conf_min=40)


@pytest.mark.parametrize("backend,code", [("unknown", "ocr_backend_invalid"),
                                          (BACKEND, "ocr_backend_unavailable")])
def test_selected_backend_failure_never_consults_tesseract(monkeypatch, backend, code):
    from screen_selector.cv.methods.text_ocr import runner, neural_runner
    def forbidden(*args, **kwargs):
        pytest.fail("Neural OCR must never resolve or call Tesseract")
    monkeypatch.setattr(runner, "text_ocr_settings_for_panel", forbidden)
    def missing(panel):
        raise ocr_neural.NeuralOCRConfigurationError("Selected managed runtime missing")
    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", missing)
    _, contours, metrics, _ = runner.run_text_ocr(
        np.zeros((40, 60), np.uint8), TextOCRParams(backend=backend))
    assert not contours and metrics["error_code"] == code
    assert metrics["error"]
    if backend == BACKEND:
        assert metrics["ocr_dependency"] == ocr_neural.COMPONENT_ID


def _asset_specs(tmp_path):
    names = ocr_neural.PROFILES[BACKEND][-2:]
    specs = []
    for name in names:
        path = tmp_path / (name + ".onnx")
        path.write_bytes(b"pinned model fixture")
        specs.append(SimpleNamespace(
            id="rapidocr." + name, is_pinned=True, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            size_bytes=path.stat().st_size, resolve_target=lambda path=path: path))
    return specs


@pytest.mark.parametrize("fault", ["missing_catalog", "missing_file", "unpinned"])
def test_selected_model_preflight_fails_before_worker(tmp_path, monkeypatch, fault):
    specs = _asset_specs(tmp_path)
    if fault == "missing_catalog":
        specs.pop()
    elif fault == "missing_file":
        specs[-1].resolve_target().unlink()
    else:
        specs[-1].is_pinned = False
    monkeypatch.setattr(ocr_neural, "managed_asset_specs_for_component", lambda _: specs)
    monkeypatch.setattr(ocr_neural._WarmWorker, "start", lambda *a, **k: pytest.fail("Worker must not start"))
    with pytest.raises(ocr_neural.NeuralOCRConfigurationError, match="unavailable"):
        ocr_neural.recognize_neural(np.zeros((40, 60), np.uint8), backend=BACKEND, command=[sys.executable])


@pytest.mark.parametrize("fault", ["size", "digest", "missing"])
def test_actual_worker_rejects_corrupt_model_before_engine_construction(tmp_path, monkeypatch, fault):
    """Run the shipped worker code; stub SDK imports, never emulate its pin check."""
    from vision.ocr_neural_worker import WORKER_SOURCE
    asset = tmp_path / "selected.onnx"
    asset.write_bytes(b"pinned bytes")
    request = {"version":"PP-OCRv6","model_type":"tiny","language":"en","assets": [{
        "path": str(asset), "sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
        "size_bytes": asset.stat().st_size,
    }]*2, "execution": ocr_neural.DEFAULT_EXECUTION.to_dict()}
    if fault == "size":
        asset.write_bytes(b"short")
    elif fault == "digest":
        asset.write_bytes(b"changed data")  # Same byte count; only SHA can reject it.
    else:
        asset.unlink()
    prelude = '''
import importlib.metadata, sys, types
importlib.metadata.version = lambda name: "3.10.0"
ort = types.ModuleType("onnxruntime")
ort.__version__ = "test-only"
sys.modules["onnxruntime"] = ort
rapid = types.ModuleType("rapidocr")
def forbidden(*args, **kwargs):
    raise AssertionError("Engine construction bypassed model integrity validation")
for name in ("RapidOCR", "EngineType", "ModelType", "OCRVersion"):
    setattr(rapid, name, forbidden)
sys.modules["rapidocr"] = rapid
'''
    monkeypatch.setattr(ocr_neural,"WORKER_SOURCE",prelude + "\nexec(" + repr(WORKER_SOURCE) + ")")
    worker=ocr_neural._WarmWorker(('fixture',))
    try:
        worker.start([sys.executable])
        with pytest.raises(ocr_neural.NeuralOCRConfigurationError) as caught:
            worker.recognize(np.zeros((20,40),np.uint8),request,time.monotonic()+20)
        if fault in ('size','digest'):assert fault+' mismatch' in str(caught.value)
        else:assert 'unavailable' in str(caught.value)
    finally:worker.close()


def test_timeout_releases_inference_slot_and_reaps_worker(tmp_path, monkeypatch):
    specs = _asset_specs(tmp_path)
    monkeypatch.setattr(ocr_neural, "managed_asset_specs_for_component", lambda _: specs)
    slot = threading.BoundedSemaphore(1)
    monkeypatch.setattr(ocr_neural, "_INFERENCE_SLOT", slot)
    monkeypatch.setattr(ocr_neural, "WORKER_SOURCE", "import time; time.sleep(60)")
    workers = []
    real_start = ocr_neural._WarmWorker.start
    def start(worker, command, **options):
        workers.append(worker)
        real_start(worker, command, **options)
    monkeypatch.setattr(ocr_neural._WarmWorker, "start", start)
    with pytest.raises(TimeoutError, match="deadline"):
        ocr_neural.recognize_neural(np.zeros((40, 60), np.uint8), backend=BACKEND,
                                   command=[sys.executable], timeout_sec=.01)
    assert slot.acquire(blocking=False), "Timeout leaked the sole inference slot"
    slot.release()
    assert workers[0].exited()
    assert workers[0].transport.snapshot()["cleanup"]["complete"] is True
    assert ocr_neural._WORKER is None


def test_native_lines_and_complete_ctc_words_reverse_scaled_boxes():
    words, lines, texts = _records(_line())
    assert texts == ["AB CD"]
    assert lines[0]["box"] == [1, 2, 10, 3]
    assert [word["box"] for word in words] == [[1, 2, 4, 3], [5, 2, 4, 3]]
    assert [word["text"] for word in words] == ["AB", "CD"]
    for record in [*lines, *words]:
        assert record["engine"] == "rapidocr" and record["native_line_id"] == 0
        assert not set(record) & {"page_num", "block_num", "par_num", "line_num", "word_num"}


@pytest.mark.parametrize("fault", ["missing", "partial", "mismatch", "multichar"])
def test_no_invented_words_without_complete_native_character_alignment(fault):
    line = _line()
    if fault == "missing":
        line.pop("characters")
    elif fault == "partial":
        line["characters"].pop()
    elif fault == "mismatch":
        line["characters"][0]["text"] = "X"
    else:
        line["characters"][0]["text"] = "AB"
    words, lines, texts = _records(line)
    assert not words and len(lines) == 1 and texts == ["AB CD"]


@pytest.mark.parametrize("fault", ["nan", "infinity", "outside", "boolean", "low_confidence", "nan_confidence", "float_id"])
def test_native_line_rejects_invalid_geometry_confidence_identity(fault):
    line = _line()
    if fault == "nan": line["quad"][0][0] = float("nan")
    elif fault == "infinity": line["quad"][0][1] = float("inf")
    elif fault == "outside": line["quad"][0][0] = -0.1
    elif fault == "boolean": line["quad"][0][0] = True
    elif fault == "low_confidence": line["score"] = .399
    elif fault == "nan_confidence": line["score"] = float("nan")
    else: line["line_id"] = 0.0
    assert _records(line) == ([], [], [])


def test_float_native_geometry_uses_outward_rounding_after_scale():
    line = _line()
    line["quad"] = _quad(2.5, 4.5, 8.1, 6.1)
    assert _records(line)[1][0]["box"] == [1, 2, 5, 4]


@pytest.mark.parametrize("fault", ["outside", "nonfinite", "low_confidence"])
def test_bad_character_geometry_never_creates_word_candidate(fault):
    line = _line()
    member = line["characters"][0]
    if fault == "outside": member["quad"][0][0] = -1
    elif fault == "nonfinite": member["quad"][0][0] = float("nan")
    else:
        for char in line["characters"][:2]: char["score"] = .1
    words, lines, _ = _records(line)
    assert [word["text"] for word in words] == ["CD"]
    assert len(lines) == 1


def test_neural_source_regions_preserve_native_identity_and_offset_once():
    from tests.test_automation_project_cv import _identity_result, _regions
    frame = _identity_result()
    frame.elements = []
    words, lines, _ = _records(_line())
    frame.metrics.update(ocr_data=words, ocr_line_data=lines)
    rows, mapping = _regions(frame)
    assert mapping == "identity"
    assert [row["origin"] for row in rows] == ["ocr_line", "ocr_word", "ocr_word"]
    assert rows[0]["bbox_xyxy"] == [21, 12, 31, 15]
    assert rows[1]["bbox_xyxy"] == [21, 12, 25, 15]
    assert rows[2]["bbox_xyxy"] == [25, 12, 29, 15]
    for row in rows:
        assert row["engine"] == "rapidocr" and row["native_line_id"] == 0
        assert row["provenance"]["input_roi_xyxy"] == [20, 10, 80, 50]
        assert "line_num" not in row


def test_generic_pixel_mapping_refuses_identity_affine_placeholder():
    from tests.test_automation_project_cv import _identity_result, _regions
    from vision.calibration.mapping import PixelMapping
    frame = _identity_result()
    frame.metrics["ocr_line_data"] = [{"text": "AB", "box": [1, 2, 4, 3], "conf": 90,
                                        "engine": "rapidocr", "native_line_id": 0}]
    frame.data["spatial"]["pixel_mapping"] = PixelMapping.from_matrix(np.eye(3)).to_data()
    rows, mapping = _regions(frame)
    assert rows == () and mapping == "unavailable_pixel_mapping"

def test_neural_runner_applies_shared_preprocess_and_preserves_native_results(monkeypatch, qapp):
    from screen_selector.cv.methods.text_ocr import runner, neural_runner
    captured = []
    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", lambda panel: ["selected-python"])
    execution = ocr_neural.NeuralOCRExecution(threads=6, device="cpu")
    monkeypatch.setattr(neural_runner, "neural_ocr_execution_for_panel", lambda panel: execution)
    def recognize(image, **kwargs):
        captured.append((image.copy(), kwargs))
        return {"lines": [_line()], "rapidocr_version": "3.10.0", "onnxruntime_version": "test",
                "model_assets": [{"filename": "det.onnx", "sha256": "a" * 64},
                                 {"filename": "rec.onnx", "sha256": "b" * 64}],
                "device": "cpu", "elapsed_ms": 2, "inference_ms": 1}
    monkeypatch.setattr(neural_runner, "recognize_neural", recognize)
    monkeypatch.setattr(runner, "text_ocr_settings_for_panel",
                        lambda panel: pytest.fail("Neural route consulted Tesseract settings"))
    image = np.zeros((40, 60, 3), np.uint8)
    params = TextOCRParams(backend=BACKEND, scale=2, preprocess="none", invert=True)
    mask, contours, metrics, preview = runner.run_text_ocr(image, params)
    prepared, kwargs = captured[0]
    assert prepared.shape == (80, 120) and np.all(prepared == 255)
    assert kwargs == {"backend": BACKEND, "command": ["selected-python"], "timeout_sec": 30.0,
                      "execution": execution}
    assert metrics["ocr_backend"] == BACKEND and metrics["ocr_engine"] == "rapidocr"
    assert metrics["ocr_text"] == "AB CD" and metrics["ocr_device"] == "cpu"
    assert metrics["ocr_line_data"][0]["box"] == [1, 2, 10, 3]
    assert metrics["ocr_data"][0]["box"] == [1, 2, 4, 3]
    assert mask.shape == (40, 60) and mask.any() and len(contours) == 2
    assert (preview.width(), preview.height()) == (60, 40)


@pytest.mark.parametrize('configuration',[False,True])
def test_runner_keeps_primary_classification_and_sanitized_transport_cleanup_diagnostics(monkeypatch,configuration):
    from screen_selector.cv.methods.text_ocr import runner,neural_runner
    primary=(ocr_neural.NeuralOCRConfigurationError('Selected runtime unavailable') if configuration
             else PermissionError(13,'credential=must-not-leak','private-report-path'))
    if not configuration:
        primary.ocr_transport_stage='report_read'
        primary.winerror=32
    cleanup=PermissionError(13,'cleanup-private-args','private-cleanup-path')
    cleanup.ocr_transport_stage='cleanup';cleanup.winerror=32
    primary.ocr_cleanup_error=cleanup
    def fail(*args,**kwargs):raise primary
    monkeypatch.setattr(neural_runner,'neural_ocr_command_for_panel',lambda panel:[sys.executable])
    monkeypatch.setattr(neural_runner,'recognize_neural',fail)
    _,contours,metrics,_=runner.run_text_ocr(np.zeros((40,60),np.uint8),TextOCRParams(backend=BACKEND))
    assert not contours
    assert metrics['error_code']==('ocr_backend_unavailable' if configuration else 'ocr_runtime_error')
    assert metrics['ocr_failure']['type']==type(primary).__name__
    assert metrics['ocr_failure']['cleanup']==dict(type='PermissionError',stage='cleanup',errno=13,winerror=32)
    if not configuration:
        assert metrics['ocr_failure']['stage']=='report_read'
        assert 'report_read' in metrics['error']
    assert 'cleanup also failed' in metrics['error']
    assert 'must-not-leak' not in metrics['error'] and 'private-report-path' not in metrics['error']
    assert 'cleanup-private-args' not in metrics['error'] and 'private-cleanup-path' not in metrics['error']


@pytest.mark.parametrize("threads,device", [(0, "cpu"), (65, "cpu"), (True, "cpu"), (2.0, "cpu"),
                                            (2, "gpu"), (2, "")])
def test_execution_rejects_values_outside_the_operator_contract(threads, device):
    with pytest.raises(ocr_neural.NeuralOCRConfigurationError):
        ocr_neural.NeuralOCRExecution(threads=threads, device=device)


def test_execution_is_part_of_worker_identity_and_request(monkeypatch, tmp_path):
    specs = _asset_specs(tmp_path)
    monkeypatch.setattr(ocr_neural, "managed_asset_specs_for_component", lambda _: specs)
    command = [sys.executable]
    default_identity, default_request = ocr_neural._configuration(BACKEND, command)
    assert default_request["execution"] == {"threads": 2, "device": "auto"}
    assert ocr_neural._configuration(BACKEND, command, ocr_neural.DEFAULT_EXECUTION)[0] == default_identity
    digests = {ocr_neural.neural_ocr_runtime_identity(backend=BACKEND, command=command, execution=value)
               for value in (None, ocr_neural.NeuralOCRExecution(2, "cpu"),
                             ocr_neural.NeuralOCRExecution(6, "cpu"),
                             ocr_neural.NeuralOCRExecution(2, "cuda"),
                             ocr_neural.NeuralOCRExecution(2, "directml"))}
    assert len(digests) == 5  # A changed execution is another model owner.
    with pytest.raises(ocr_neural.NeuralOCRConfigurationError, match="NeuralOCRExecution"):
        ocr_neural._configuration(BACKEND, command, {"threads": 2, "device": "cpu"})


def test_worker_refuses_a_device_its_python_cannot_provide(tmp_path, monkeypatch):
    """Run the shipped worker; a stub onnxruntime offers only the CPU provider."""
    from vision.ocr_neural_worker import WORKER_SOURCE
    asset = tmp_path / "selected.onnx"
    asset.write_bytes(b"pinned bytes")
    request = {"version": "PP-OCRv6", "model_type": "tiny", "language": "en", "assets": [{
        "path": str(asset), "sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
        "size_bytes": asset.stat().st_size}] * 2, "execution": {"threads": 2, "device": "cuda"}}
    prelude = '''
import importlib.metadata, sys, types
importlib.metadata.version = lambda name: "3.10.0"
ort = types.ModuleType("onnxruntime")
ort.__version__ = "test-only"
ort.get_available_providers = lambda: ["CPUExecutionProvider"]
sys.modules["onnxruntime"] = ort
rapid = types.ModuleType("rapidocr")
def forbidden(*args, **kwargs):
    raise AssertionError("Engine constructed on a device the Python cannot provide")
for name in ("RapidOCR", "EngineType", "ModelType", "OCRVersion"):
    setattr(rapid, name, forbidden)
sys.modules["rapidocr"] = rapid
'''
    monkeypatch.setattr(ocr_neural, "WORKER_SOURCE", prelude + "\nexec(" + repr(WORKER_SOURCE) + ")")
    worker = ocr_neural._WarmWorker(("fixture",))
    try:
        worker.start([sys.executable])
        with pytest.raises(ocr_neural.NeuralOCRConfigurationError) as caught:
            worker.recognize(np.zeros((20, 40), np.uint8), request, time.monotonic() + 20)
        assert "CUDAExecutionProvider" in str(caught.value) and "CPU device" in str(caught.value)
    finally:
        worker.close()


_FAKE_GPU_RUNTIME = '''
import importlib.metadata, sys, types
importlib.metadata.version = lambda name: "3.10.0"
GPU_STARTS = %(gpu_starts)r
ort = types.ModuleType("onnxruntime")
ort.__version__ = "test-only"
ort.get_available_providers = lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
sys.modules["onnxruntime"] = ort
rapid = types.ModuleType("rapidocr")
class _Stage:
    def __init__(self, providers):
        self.session = types.SimpleNamespace(session=types.SimpleNamespace(get_providers=lambda: providers))
class RapidOCR:
    def __init__(self, params):
        wants_gpu = bool(params.get("EngineConfig.onnxruntime.use_cuda"))
        # onnxruntime keeps the session alive on CPU when its GPU provider cannot start.
        providers = (["CUDAExecutionProvider", "CPUExecutionProvider"] if wants_gpu and GPU_STARTS
                     else ["CPUExecutionProvider"])
        self.text_det, self.text_rec = _Stage(providers), _Stage(providers)
    def __call__(self, image):
        return types.SimpleNamespace(txts=None, boxes=None, scores=None, word_results=None)
class _Value:
    ONNXRUNTIME = "onnxruntime"
    def __init__(self, value): pass
rapid.RapidOCR, rapid.EngineType, rapid.ModelType, rapid.OCRVersion = RapidOCR, _Value, _Value, _Value
sys.modules["rapidocr"] = rapid
'''


@pytest.mark.parametrize("policy,gpu_starts,expected", [
    ("auto", True, "cuda"),      # A GPU that really starts is used by default.
    ("auto", False, "cpu"),      # Listed but not starting: the policy resolves to CPU.
    ("cuda", True, "cuda"),
    ("cuda", False, None),       # An exact selection never continues on CPU.
    ("cpu", True, "cpu"),
])
def test_worker_device_policy_reports_the_device_that_ran(tmp_path, monkeypatch, policy, gpu_starts, expected):
    from vision.ocr_neural_worker import WORKER_SOURCE
    asset = tmp_path / "selected.onnx"
    asset.write_bytes(b"pinned bytes")
    request = {"version": "PP-OCRv6", "model_type": "tiny", "language": "en", "assets": [{
        "path": str(asset), "sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
        "size_bytes": asset.stat().st_size}] * 2, "execution": {"threads": 3, "device": policy}}
    prelude = _FAKE_GPU_RUNTIME % {"gpu_starts": gpu_starts}
    monkeypatch.setattr(ocr_neural, "WORKER_SOURCE", prelude + "\nexec(" + repr(WORKER_SOURCE) + ")")
    worker = ocr_neural._WarmWorker(("fixture",))
    try:
        worker.start([sys.executable])
        image, deadline = np.zeros((20, 40), np.uint8), time.monotonic() + 20
        if expected is None:
            with pytest.raises(ocr_neural.NeuralOCRConfigurationError, match="selected device"):
                worker.recognize(image, request, deadline)
        else:
            report = worker.recognize(image, request, deadline)
            assert (report["device"], report["device_policy"]) == (expected, policy)
    finally:
        worker.close()
