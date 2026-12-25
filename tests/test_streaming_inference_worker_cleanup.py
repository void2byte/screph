"""A stop ACK cannot turn failed worker-resource cleanup into exit success."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from runtime.ml.streaming_inference import worker
from runtime.ml.streaming_inference.contracts import STREAMING_INFERENCE_PROTOCOL_VERSION


@pytest.mark.parametrize("failed_resource", [None, "service", "frame_map", "frame_file"])
def test_stop_exit_waits_for_every_worker_resource(
    tmp_path, monkeypatch, capsys, failed_resource
):
    frame_path = tmp_path / "frame.bgra"
    frame_path.write_bytes(bytes(16))
    closed = []

    class Tracked:
        def __init__(self, resource, name):
            self.resource = resource
            self.name = name

        def __getattr__(self, name):
            return getattr(self.resource, name)

        def close(self):
            self.resource.close()
            closed.append(self.name)
            if self.name == failed_resource:
                raise RuntimeError("private fixture detail must not be logged")

    class Service:
        model_id = "model:fixture"
        task_ref = "detection.axis_aligned_boxes.v1"
        device = "cpu"

        def close(self):
            pass

    original_open = Path.open
    original_mmap = worker.mmap.mmap

    def tracked_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        return Tracked(stream, "frame_file") if path == frame_path else stream

    monkeypatch.setattr(Path, "open", tracked_open)
    monkeypatch.setattr(
        worker.mmap, "mmap",
        lambda *args, **kwargs: Tracked(original_mmap(*args, **kwargs), "frame_map"),
    )
    load = {
        "event": "load",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "configuration": {
            "schema_version": "screph.image-model-runtime-config.v1",
            "artifact_root": str(tmp_path),
            "model_manifest_ref": "models/promoted/fixture/manifest.json",
            "model_manifest_digest": "sha256:" + "a" * 64,
            "device": "cpu",
            "confidence_threshold": 0.4,
        },
        "frame_buffer_path": str(frame_path),
        "frame_capacity": 16,
    }
    stop = {
        "event": "stop",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "reason": "source_finished",
    }
    source = io.BytesIO(
        b"".join(json.dumps(document).encode() + b"\n" for document in (load, stop))
    )
    output = io.BytesIO()

    result = worker.serve_stream(
        source, output, service_factory=lambda _config: Tracked(Service(), "service")
    )

    assert closed == ["service", "frame_map", "frame_file"]
    assert result == (0 if failed_resource is None else 1)
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events[-1] == {
        "event": "stopped",
        "protocol_version": STREAMING_INFERENCE_PROTOCOL_VERSION,
        "reason": "source_finished",
    }
    diagnostic = capsys.readouterr().err
    assert "private fixture detail" not in diagnostic
    assert ("RuntimeError" in diagnostic) is (failed_resource is not None)
