from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from runtime.inspection import FrameReference
from runtime.ml.streaming_inference.contracts import (
    STREAMING_INFERENCE_PROTOCOL_VERSION,
    ModelFramePrediction,
    ImageModelRuntimeConfig,
    StreamingInferenceContractError,
    frame_ref_to_document,
)
from runtime.ml.streaming_inference.session import (
    PersistentStreamingInferenceSession,
)
from runtime.ml.streaming_inference.worker import serve_stream


def _config_document(**updates):
    document = {
        "schema_version": "screph.image-model-runtime-config.v1",
        "artifact_root": "C:/exact/artifacts",
        "model_manifest_ref": "models/promoted/model-1/manifest.json",
        "model_manifest_digest": "sha256:" + "a" * 64,
        "device": "cpu",
        "confidence_threshold": 0.4,
    }
    document.update(updates)
    return document


def _frame_ref() -> FrameReference:
    return FrameReference(
        session_id="runtime-session-1",
        source_id="video-source-1",
        frame_id="video-source-1:7",
        sequence=7,
        coordinate_space_revision="video-space-v1",
        captured_at_ns=123,
        media_timestamp_ns=456,
    )


class _FakeInferenceService:
    model_id = "model:exact"
    task_ref = "detection.axis_aligned_boxes.v1"
    device = "cpu"

    def __init__(self, config):
        self.config = config
        self.frames = []
        self.closed = False

    def infer(self, frame):
        self.frames.append(frame)
        return ModelFramePrediction(
            frame_ref=frame.frame_ref,
            model_id=self.model_id,
            model_manifest_digest=self.config.model_manifest_digest,
            task_ref=self.task_ref,
            device=self.device,
            latency_ms=1.25,
            predictions=(
                {
                    "class_id": "button",
                    "class_name": "Button",
                    "confidence": 0.9,
                    "bbox": {"x": 1.0, "y": 0.0, "w": 1.0, "h": 2.0},
                },
            ),
            metadata={"preview_only": True},
        )

    def close(self):
        self.closed = True


def _json_line(document) -> bytes:
    return json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"


def test_streaming_inference_contracts_import_without_heavy_ml_or_ui():
    code = """
import sys
import runtime.ml.streaming_inference.contracts
blocked = ("PySide6", "cv2", "numpy", "torch", "torchvision")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_runtime_config_requires_exact_device_and_schema():
    with pytest.raises(StreamingInferenceContractError, match="exact runtime device"):
        ImageModelRuntimeConfig.from_document(
            _config_document(device="auto")
        )
    with pytest.raises(StreamingInferenceContractError, match="schema"):
        ImageModelRuntimeConfig.from_document(
            _config_document(schema_version="unknown")
        )
    with pytest.raises(StreamingInferenceContractError, match="artifact_root"):
        ImageModelRuntimeConfig.from_document(_config_document(artifact_root=None))


def test_prediction_and_frame_metadata_round_trip_without_mutable_aliases():
    from dataclasses import replace

    metadata = {"source": {"members": ["first"]}}
    frame_ref = replace(_frame_ref(), metadata=metadata)
    raw_prediction = {"class_id": "button", "bbox": {"x": 1, "outline": [[1, 2], [3, 4]]}}
    prediction = ModelFramePrediction(
        frame_ref=frame_ref, model_id="model", model_manifest_digest="sha256:" + "a" * 64,
        task_ref="detection.axis_aligned_boxes.v1", device="cpu", latency_ms=1.0,
        predictions=(raw_prediction,), metadata=metadata,
    )
    metadata["source"]["members"].append("second")
    raw_prediction["bbox"]["x"] = 900
    document = json.loads(json.dumps(prediction.to_document()))
    restored = ModelFramePrediction.from_document(document)
    assert restored == prediction
    assert restored.predictions[0]["bbox"]["x"] == 1
    assert restored.metadata["source"]["members"] == ("first",)
    assert restored.frame_ref.metadata["source"]["members"] == ("first",)
    document["predictions"][0]["bbox"]["x"] = 800
    assert prediction.predictions[0]["bbox"]["x"] == 1


def test_persistent_worker_loads_once_and_preserves_exact_frame_identity(tmp_path):
    frame_path = tmp_path / "frame.bgra"
    pixels = bytes([10, 20, 30, 255] * 4)
    frame_path.write_bytes(pixels)
    created = []

    def service_factory(config):
        service = _FakeInferenceService(config)
        created.append(service)
        return service

    load = {
        "event": "load",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "configuration": _config_document(),
        "frame_buffer_path": str(frame_path.resolve()),
        "frame_capacity": len(pixels),
    }
    infer = {
        "event": "infer",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "frame_ref": frame_ref_to_document(_frame_ref()),
        "frame_bytes": len(pixels),
        "width": 2,
        "height": 2,
        "stride": 8,
        "pixel_format": "bgra8",
    }
    stop = {
        "event": "stop",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "reason": "test_complete",
    }
    output = io.BytesIO()

    exit_code = serve_stream(
        io.BytesIO(_json_line(load) + _json_line(infer) + _json_line(stop)),
        output,
        service_factory=service_factory,
    )

    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert exit_code == 0
    assert [event["event"] for event in events] == [
        "hello",
        "ready",
        "prediction",
        "stopped",
    ]
    assert len(created) == 1
    assert created[0].closed is True
    assert created[0].frames[0].pixels == pixels
    prediction = ModelFramePrediction.from_document(events[2]["prediction"])
    assert prediction.frame_ref == _frame_ref()
    assert prediction.predictions[0]["class_id"] == "button"


def test_worker_protocol_violation_is_terminal_not_empty_success(tmp_path):
    frame_path = tmp_path / "frame.bgra"
    frame_path.write_bytes(bytes(16))
    load = {
        "event": "load",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "configuration": _config_document(),
        "frame_buffer_path": str(frame_path.resolve()),
        "frame_capacity": 16,
    }
    invalid = {
        "event": "infer",
        "protocol_version": "0.0",
    }
    output = io.BytesIO()

    exit_code = serve_stream(
        io.BytesIO(_json_line(load) + _json_line(invalid)),
        output,
        service_factory=_FakeInferenceService,
    )

    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert exit_code == 1
    assert events[-1]["event"] == "error"
    assert events[-1]["terminal"] is True
    assert not any(event["event"] == "prediction" for event in events)


def test_worker_stderr_drain_does_not_depend_on_session_command_lock(monkeypatch):
    from screph_process import pipe_transport

    class Owner:
        kind = "windows_job"
        cleanup_status = "job_terminated_and_closed"
        released = True
        contained = True

        def __init__(self):
            self.process = SimpleNamespace(pid=1, stdin=io.BytesIO(), stdout=io.BytesIO(),
                                           stderr=io.BytesIO(b"worker diagnostic"))

        def start(self, command, cwd, *, env):
            pass

        def has_exited(self):
            return False

        def read_available(self, stream, budget):
            return stream.read(budget)

        def write_available(self, data):
            return len(data)

        def wait_for_io(self, pending, stopped, timeout):
            stopped.wait(timeout)

        def interrupt(self):
            pass

        def signal_stop(self):
            pass

        def finish_process(self, *, timeout):
            return True, 0

        def close_containment(self):
            pass

    monkeypatch.setattr(pipe_transport, "_create_process_owner", lambda error, containment: Owner())
    session = object.__new__(PersistentStreamingInferenceSession)
    session._lock = threading.Lock()
    session._transport = pipe_transport.BoundedProcessTransport(
        ("synthetic-worker",), max_command_bytes=16, max_stdout_bytes=32, max_stderr_bytes=64)
    try:
        with session._lock:
            session._transport.start()
            deadline = time.monotonic() + 1
            while session._stderr_text() != "worker diagnostic":
                assert time.monotonic() < deadline
                time.sleep(.002)
    finally:
        session._transport.kill()
        session._transport._thread.join(1)
    assert not session._transport._thread.is_alive()
    assert session._transport.snapshot()["cleanup"]["complete"]
