from __future__ import annotations

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.providers.registry import TemporalProviderRegistry
from screen_selector.cv.providers.sequence_models import register_sequence_model_providers
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.contracts import TemporalRangeBudget, TemporalRunSpec
from screen_selector.cv.temporal.runner import SequentialTemporalRunner, TemporalCancellationToken
from screen_selector.cv.temporal.service import TemporalRunService
from runtime.ml.sequence_environment import SequenceModelEnvironment
from vision.sequence_models.assets import sequence_model_asset
from vision.sequence_models.contracts import SequenceModelConfig


class Reader:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.index = 0
        self.opened = self.closed = False

    def open(self, _spec):
        self.opened = True

    def read_next(self):
        if self.index >= len(self.snapshot.entries):
            return None
        entry = self.snapshot.entries[self.index]
        self.index += 1
        return DecodedFramePacket(entry.sequence_number, entry.source_frame_ref,
            entry.timeline_placement, np.zeros((32, 48, 3), np.uint8), "BGR")

    def close(self, _reason):
        self.closed = True


class Session:
    def __init__(self, root):
        self.root = root
        self.closed = False
        self.calls = 0
        self.emitted = 0
        self.stop = Event()
        self.opening = Event()
        self.block_open = False
        self.fail_masks = False

    def open(self):
        self.opening.set()
        if self.block_open:
            assert self.stop.wait(5)
            raise RuntimeError("cancelled")
        return {"ready": True}

    def process(self, image):
        self.calls += 1
        h, w = image.shape[:2]
        return {"kind": "flow", "width": w, "height": h, "empty": self.calls == 1,
                "vectors": [] if self.calls == 1 else [{"x": 2, "y": 3, "dx": 2., "dy": 0.}],
                "mean_magnitude": 2., "max_magnitude": 2., "mean_angle_radians": 0.}

    def segment_video(self, video_dir, seed_bbox, frame_count):
        assert len(list(Path(video_dir).glob("*.jpg"))) == frame_count
        assert seed_bbox == [2., 3., 12., 10.]
        if self.fail_masks:
            raise RuntimeError("predictor failed")
        for index in range(frame_count):
            self.emitted += 1
            mask = np.zeros((32, 48), np.uint8)
            mask[3:13, 2+index:14+index] = 255
            ok, encoded = cv2.imencode(".png", mask)
            assert ok
            data = encoded.tobytes()
            path = self.root / f"mask-{index}.png"
            path.write_bytes(data)
            yield {"frame_index": index, "mask_path": str(path), "size_bytes": len(data),
                   "sha256": hashlib.sha256(data).hexdigest(), "confidence": .8,
                   "confidence_method": "mean_foreground_sigmoid_mask_logit_uncalibrated"}

    def reset(self, reason):
        self.calls = 0

    def request_stop(self, reason):
        self.stop.set()

    def close(self, reason):
        self.closed = True
        for path in self.root.glob("mask-*.png"):
            path.unlink()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    checkpoint = tmp_path / "weights"
    checkpoint.write_bytes(b"test")
    sha = hashlib.sha256(b"test").hexdigest()
    monkeypatch.setattr("screen_selector.cv.temporal.processors.sequence_model.sequence_model_asset",
                        lambda identity: replace(sequence_model_asset(identity), size_bytes=4, sha256=sha))
    session = Session(tmp_path)

    class Environment:
        def config(self, model, adapter, device, params):
            return SequenceModelConfig(adapter, model, str(checkpoint), sha, device, params)

        def resolve_python(self, adapter):
            return ("selected-python",)

        def create_session(self, config, **kwargs):
            return session

    registry = TemporalProviderRegistry()
    register_sequence_model_providers(registry, environment=Environment())
    entries = tuple(TemporalInputEntry(i, SourceFrameRef("asset", "revision", i)) for i in range(3))
    snapshot = TemporalInputSnapshot("frozen", entries)
    return registry, snapshot, session


def execute(tmp_path, setup, provider, *, params=None, scale=1., budget=None):
    registry, snapshot, session = setup
    spec = TemporalRunSpec("sequence-model-test", provider, snapshot, params=params or {},
        processing_scale=scale, gap_policy="fail", budget=budget or TemporalRangeBudget())
    store = TemporalRunStoreService(tmp_path / "runs")
    processor = registry.create(provider)
    outcome = TemporalRunService(store).execute(run_spec=spec, reader=Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test"), processor=processor)
    return outcome, store.query_service(), processor


def test_raft_identity_and_displacement_survive_run_publication(tmp_path, setup):
    outcome, query, processor = execute(tmp_path, setup, "torchvision.raft_small.v1", scale=.5)
    assert outcome.status.value == "completed", outcome.issues
    provenance = query.get_run_provenance(outcome.run_id)
    assert provenance["model_assets"][0]["asset_id"] == "raft-small"
    assert provenance["target"] == "cpu"
    rows = query.query_run_observations(outcome.run_id)
    assert query.get_run_runtime_receipt(outcome.run_id) == {"ready": True}
    assert rows[1].payload["mean_magnitude"] == 4
    assert rows[1].payload["vectors"][0]["dx"] == 4
    assert rows[1].payload["source_frame_ref"] == setup[1].entries[0].source_frame_ref.to_dict()
    assert rows[1].payload["target_frame_ref"] == setup[1].entries[1].source_frame_ref.to_dict()
    assert setup[2].closed


def test_sam_masks_are_durable_after_worker_cleanup_and_staging_is_not_result(tmp_path, setup):
    outcome, query, processor = execute(tmp_path, setup, "meta.sam2_worker.v1", params={"seed_bbox": [2, 3, 12, 10]})
    assert outcome.status.value == "completed", outcome.issues
    rows = query.query_run_observations(outcome.run_id)
    assert [r.output_kind for r in rows] == ["sequence_frame_staged"] * 3 + ["track_mask_observation"] * 3
    preview = query.query_track_mask_preview(outcome.run_id, track_id="track_1")
    assert preview.thumbnail_bytes.startswith(b"\x89PNG")
    assert not preview.issue_codes
    assert query.get_run(outcome.run_id).coverage.succeeded_count == 3
    assert query.get_run(outcome.run_id).coverage.empty_count == 0
    assert not list(tmp_path.glob("mask-*.png"))
    assert processor._spool is None


def test_mask_failure_after_staging_does_not_count_as_partial_result(tmp_path, setup):
    setup[2].fail_masks = True
    outcome, query, _processor = execute(tmp_path, setup, "meta.sam2_worker.v1", params={"seed_bbox": [2, 3, 12, 10]})
    assert outcome.status.value == "failed"
    coverage = query.get_run(outcome.run_id).coverage
    assert coverage.succeeded_count == coverage.empty_count == 0
    assert setup[2].closed


def test_lazy_mask_flush_stops_at_budget_and_closes_worker(tmp_path, setup):
    outcome, _query, _processor = execute(tmp_path, setup, "meta.sam2_worker.v1",
        params={"seed_bbox": [2, 3, 12, 10]}, budget=TemporalRangeBudget(max_mask_bytes=1))
    assert outcome.status.value == "failed"
    assert setup[2].emitted == 1
    assert setup[2].closed
    assert any(item.code == "temporal_mask_byte_budget_exceeded" for item in outcome.issues)
    assert not list((tmp_path / "runs").rglob("artifacts/*.png"))


def test_stop_interrupts_model_loading_before_reader_is_opened(tmp_path, setup):
    registry, snapshot, session = setup
    session.block_open = True
    spec = TemporalRunSpec("cancel", "torchvision.raft_small.v1", snapshot)
    processor = registry.create(spec.processor_id)
    processor.prepare_execution(spec)
    token, reader = TemporalCancellationToken(), Reader(snapshot)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(SequentialTemporalRunner().run, run_spec=spec, reader=reader,
            read_spec=TemporalReadSpec(snapshot, "test"), processor=processor, cancellation=token)
        assert session.opening.wait(2)
        token.cancel()
        outcome = future.result(timeout=3)
    assert outcome.status.value == "cancelled"
    assert session.closed
    assert not reader.opened


def test_disabled_tracker_package_blocks_before_python_resolution(tmp_path):
    from runtime.dependencies.manifest import default_runtime_dependency_manifest
    calls = []
    runtime = SimpleNamespace(manifest=default_runtime_dependency_manifest(),
        load_policy=lambda: {"ml.runtime": {"package_overrides": {"lap": {"enabled": False}}}},
        python_command_for_component=lambda component: calls.append(component))
    environment = SequenceModelEnvironment(runtime_service=runtime, torch_home=tmp_path)
    with pytest.raises(RuntimeError, match="package_disabled:lap"):
        environment.resolve_python("ultralytics.bytetrack")
    assert calls == []


def test_model_contract_rejects_silent_roi_and_foreign_weights(setup):
    processor = setup[0].create("torchvision.raft_small.v1")
    with pytest.raises(ValueError, match="full_frame"):
        processor.normalize_params({"analysis_roi": [0, 0, 10, 10]})
    with pytest.raises(ValueError, match="incompatible_asset"):
        processor.normalize_params({"model_id": "yolo11n"})


def test_sam_in_graph_keeps_pending_semantics_on_predictor_failure(tmp_path, setup):
    from screen_selector.cv.temporal.graph import (TemporalGraphSpec, TemporalGraphNode,
        TemporalGraphEdge, TemporalGraphProcessor, TemporalPortKind)
    registry, snapshot, session = setup
    session.fail_masks = True
    graph = TemporalGraphSpec("mask-graph", (
        TemporalGraphNode("source", "frame_stream_input", output_kind=TemporalPortKind.FRAME_STREAM),
        TemporalGraphNode("sam", "temporal_processor", "meta.sam2_worker.v1",
                          {"seed_bbox": [2, 3, 12, 10]}, input_kind=TemporalPortKind.FRAME_STREAM),
    ), (TemporalGraphEdge("source", "sam", TemporalPortKind.FRAME_STREAM),))
    processor = TemporalGraphProcessor(graph, registry)
    spec = TemporalRunSpec("mask-graph-run", processor.processor_id, snapshot, gap_policy="fail")
    store = TemporalRunStoreService(tmp_path / "graph-store")
    outcome = TemporalRunService(store).execute(run_spec=spec, reader=Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test"), processor=processor)
    assert outcome.status.value == "failed"
    assert store.query_service().get_run(spec.run_id).coverage.empty_count == 0
    assert store.query_service().get_run_runtime_receipt(spec.run_id) == {"sam": {"ready": True}}


def test_runner_retries_partial_open_cleanup(setup):
    _registry, snapshot, _session = setup
    from screen_selector.cv.temporal.contracts import TemporalExecutionCapability

    class Processor:
        processor_id = "partial-open"
        temporal_capability = TemporalExecutionCapability.STATEFUL_SEQUENCE
        closed = 0

        def open(self, _context):
            try:
                raise RuntimeError("model loading failed")
            finally:
                self.close("open_failed")

        def close(self, _reason):
            self.closed += 1
            if self.closed == 1:
                raise RuntimeError("first cleanup attempt failed")

    processor = Processor()
    outcome = SequentialTemporalRunner().run(run_spec=TemporalRunSpec("partial-open", processor.processor_id, snapshot),
        reader=Reader(snapshot), read_spec=TemporalReadSpec(snapshot, "test"), processor=processor)
    assert outcome.status.value == "failed"
    assert processor.closed == 2


def test_baseline_and_model_outputs_share_graph_contracts():
    from screen_selector.cv.providers.registry import build_default_temporal_provider_registry
    registry = build_default_temporal_provider_registry()
    assert registry.descriptor("torchvision.raft_small.v1").output_schemas == registry.descriptor(
        "screph.opencv.optical_flow_farneback.v1").output_schemas
    assert registry.descriptor("ultralytics.yolo_bytetrack.v1").output_schemas == registry.descriptor(
        "screph.opencv.tracker_mil.v1").output_schemas
