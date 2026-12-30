"""Exercise the text route with the real recipe and a deterministic neural engine."""

from contextlib import closing, nullcontext
import hashlib

import numpy as np
import pytest

from automation_runtime.recognition_service import ProjectRecognition
from runtime.program.recognition import service_client
from screen_selector.cv.methods.text_ocr import neural_runner, runner
from screph_client import framing
from screph_client.contracts import RECOGNITION_SCHEMA
from tests.test_recognition_lan import BACKEND, KEY, _project, _serving
from vision.ocr_lan_server import RouteRefusal


def _report():
    line = dict(text="A", line_id=0, score=.91, quad=[[0, 0], [8, 0], [8, 8], [0, 8]])
    return dict(lines=[line], rapidocr_version="test", onnxruntime_version="test", device="cpu",
                elapsed_ms=120, inference_ms=100, model_assets=[dict(sha256="a"*64), dict(sha256="b"*64)])


@pytest.mark.parametrize("transport", ["http", "zenoh"])
def test_text_client_warmup_and_repeat_through_listener(tmp_path, transport, monkeypatch):
    calls = []
    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", lambda *_: pytest.fail("desktop settings"))

    def recognize(image, *, backend, timeout_sec):
        calls.append(image.shape)
        return _report()

    source = _project(tmp_path)
    pins = {"demo": hashlib.sha256(source.read_bytes()).hexdigest()}
    image = np.zeros((16, 24, 3), np.uint8)
    with (_serving(source, tmp_path, pins=pins, reader=recognize) as session,
          (closing(service_client("127.0.0.1", session.port, KEY)) if transport == "zenoh"
           else nullcontext(session.client)) as client):
        client.read_text(image, backend=BACKEND, use_cache=False)
        first = client.read_text(image, backend=BACKEND)
        assert client.last_timing["cache_hit"] is False
        request = client.last_timing["request_id"]
        assert first["ocr_elapsed_ms"] == 120 and first["ocr_inference_ms"] == 100
        repeat = client.read_text(image.copy(), backend=BACKEND, timeout_sec=12)
        assert client.last_timing["cache_hit"] is True
        assert client.last_timing["request_id"] != request
        assert repeat == dict(first, ocr_elapsed_ms=0., ocr_inference_ms=0.)
        assert repeat["ocr_line_data"][0]["text"] == "A"
        client.read_text(image, backend=BACKEND, use_cache=False)
        assert client.last_timing["cache_hit"] is False
        assert len(calls) == 3


@pytest.fixture
def text(tmp_path):
    calls = []

    def recognize(image, *, backend, timeout_sec):
        calls.append(backend)
        return _report()

    service = ProjectRecognition({"demo": tmp_path / "demo.json"}, None, pinned_projects={"demo": "a"*64},
                                 text_recognizer=recognize, text_backends=(BACKEND, "rapidocr_ppocrv6_tiny"))
    with closing(service):
        def read(image, client="127.0.0.1", **changes):
            arrays, data = framing.encode_arrays([image])
            head = dict(schema=RECOGNITION_SCHEMA, arrays=arrays, image=0, cv_session="1"*32, backend=BACKEND,
                        scale=2, conf_min=40, timeout_s=10)
            head.update(changes)
            return service.routes()["/text"](framing.pack_parts(head, data), client)[0]

        yield read, calls


def test_text_reuse_is_bound_to_client_session_geometry_pixels_and_recipe(text):
    read, calls = text
    image = np.zeros((16, 24, 3), np.uint8)
    first = read(image)
    assert not first["cache_hit"]
    first["metrics"]["ocr_line_data"].clear()
    assert read(image)["metrics"]["ocr_line_data"][0]["text"] == "A"
    for changed in (dict(client="127.0.0.2"), dict(cv_session="2"*32), dict(backend="rapidocr_ppocrv6_tiny"),
                    dict(scale=1), dict(language="rus"), dict(preprocess="otsu"), dict(conf_min=92)):
        assert read(image, **changed)["cache_hit"] is False
        assert read(image, **changed)["cache_hit"] is True
    assert not read(image.reshape(24, 16, 3))["cache_hit"]
    image[0, 0, 0] = 1
    assert not read(image)["cache_hit"]
    assert len(calls) == 10
    with pytest.raises(RouteRefusal, match="cv_session_invalid"):
        read(image, cv_session=None)
    with pytest.raises(RouteRefusal, match="text_recipe_invalid"):
        read(image, use_cache="false")


def test_text_errors_and_fallback_are_never_reused(text, monkeypatch):
    read, _ = text
    results = iter([dict(error="unavailable"), dict(ocr_data=[], ocr_remote_fallback="offline"), dict(ocr_data=[])])

    def run(*args, **kwargs):
        return None, [], next(results), None

    monkeypatch.setattr(runner, "run_text_ocr", run)
    image = np.zeros((16, 24), np.uint8)
    assert read(image)["metrics"]["error"] == "unavailable"
    assert read(image)["metrics"]["ocr_remote_fallback"] == "offline"
    assert read(image)["cache_hit"] is False
    assert read(image)["cache_hit"] is True


@pytest.mark.parametrize("enabled", [False, True])
def test_stateless_text_never_reuses_another_session_and_service_can_disable_cache(tmp_path, enabled):
    calls = []

    def recognize(*args, **kwargs):
        calls.append(1)
        return _report()

    service = ProjectRecognition({"demo": tmp_path / "demo.json"}, None, pinned_projects={"demo": "a"*64},
                                 text_recognizer=recognize, text_backends=(BACKEND,), reuse={"reuse_text": enabled})
    with closing(service):
        def read(**options):
            arrays, data = framing.encode_arrays([np.zeros((16, 24), np.uint8)])
            head = dict(schema=RECOGNITION_SCHEMA, arrays=arrays, image=0, backend=BACKEND,
                        scale=2, conf_min=40, timeout_s=10, **options)
            return service.routes()["/text"](framing.pack_parts(head, data), "127.0.0.1")[0]
        assert not read(cv_session="1"*32, use_cache=True)["cache_hit"]
        assert not read()["cache_hit"]
        assert not read()["cache_hit"]
        assert read(cv_session="1"*32, use_cache=True)["cache_hit"] == enabled
        assert len(calls) == (3 if enabled else 4)
        with pytest.raises(RouteRefusal, match="cv_session_invalid"):
            read(use_cache=True)


def test_expired_input_cannot_hit_or_populate_text_cache(text, monkeypatch):
    read, calls = text
    image = np.zeros((16, 24), np.uint8)
    with monkeypatch.context() as patch:
        patch.setattr(framing, "frame_valid", lambda _: not calls)
        with pytest.raises(RouteRefusal) as failure:
            read(image)
        assert failure.value.error == "frame_expired"
    assert not read(image)["cache_hit"]
    monkeypatch.setattr(framing, "frame_valid", lambda pixels: pixels is image)
    with pytest.raises(RouteRefusal) as failure:
        read(image)
    assert failure.value.error == "frame_expired"
