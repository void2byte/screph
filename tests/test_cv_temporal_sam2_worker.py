from importlib import util

import numpy as np

from screen_selector.cv.temporal.sam2_backend import sam2_preflight
from screen_selector.cv.temporal.worker_transport import (
    IsolatedTemporalWorkerTransport,
    TemporalWorkerCrashedError,
)
import pytest
from screen_selector.cv.providers import build_default_temporal_provider_registry


def test_sam2_runtime_is_installed_but_missing_model_blocks_explicitly(
    tmp_path,
    monkeypatch,
):
    original_find_spec = util.find_spec
    monkeypatch.setattr(
        "training_experiments.sam2_video_backend.util.find_spec",
        lambda name: object() if name == "sam2" else original_find_spec(name),
    )

    issues = sam2_preflight({"model_path": tmp_path / "missing.pt", "config_file": ""})

    assert {item.code for item in issues} == {
        "backend_missing_model",
        "backend_invalid_input",
    }
    assert any(
        item.repair_action == "install_model_asset:sam2.1_hiera_tiny" for item in issues
    )

    descriptor = next(
        item
        for item in build_default_temporal_provider_registry().descriptors()
        if item.provider_id == "meta.sam2_worker.v1"
    )
    assert descriptor.available is False
    assert descriptor.unavailable_code == "backend_missing_model"
    assert descriptor.repair_action == "install_model_asset:sam2.1_hiera_tiny"


def test_isolated_worker_shared_memory_transport_is_measured():
    frame = np.full((32, 48, 3), 17, np.uint8)
    with IsolatedTemporalWorkerTransport() as transport:
        result = transport.array_summary(frame)
        benchmark = transport.benchmark(frame, iterations=2)

    assert result == {"ok": True, "mean": 17.0, "bytes": frame.nbytes}
    assert benchmark.payload_bytes == frame.nbytes
    assert benchmark.mean_roundtrip_ms > 0


def test_worker_crash_is_never_reported_as_empty_result():
    transport = IsolatedTemporalWorkerTransport()
    with pytest.raises(TemporalWorkerCrashedError, match="exited with code"):
        transport.crash_diagnostic()
    transport.close()
