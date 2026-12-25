from __future__ import annotations

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    FrameGap,
    FrameGapReason,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
    TimestampQuality,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.temporal import (
    SequentialTemporalRunner,
    TemporalCancellationToken,
    TemporalExecutionCapability,
    TemporalObservation,
    TemporalBudgetCode,
    TemporalRangeBudget,
    TemporalRunBudgetExceeded,
    TemporalRunSpec,
    TemporalRunStatus,
)
from screen_selector.cv.temporal.processors.motion import (
    MOG2_MOTION_METRIC_SCHEMA_VERSION,
    MOG2_MOTION_REGIONS_SCHEMA_VERSION,
    MotionMog2Processor,
)


def _snapshot(count: int = 3) -> TemporalInputSnapshot:
    entries = tuple(
        TemporalInputEntry(
            index,
            SourceFrameRef("asset", "revision", source_frame_ordinal=index),
        )
        for index in range(count)
    )
    return TemporalInputSnapshot("snapshot", entries)


class _Reader:
    def __init__(
        self,
        snapshot,
        *,
        gap_at=None,
        fail_at=None,
        end_at=None,
        timestamps=None,
    ):
        self.snapshot = snapshot
        self.gap_at = gap_at
        self.fail_at = fail_at
        self.end_at = end_at
        self.timestamps = timestamps
        self.index = 0
        self.close_reasons = []

    def open(self, read_spec):
        self.read_spec = read_spec

    def read_next(self):
        if self.fail_at == self.index:
            raise RuntimeError("decode exploded")
        if self.end_at == self.index:
            return None
        if self.index >= len(self.snapshot.entries):
            return None
        entry = self.snapshot.entries[self.index]
        self.index += 1
        gap = None
        image = np.zeros((2, 2, 3), np.uint8)
        if entry.sequence_number == self.gap_at:
            gap = FrameGap(FrameGapReason.DECODE_FAILED, "broken frame")
            image = None
        timestamp = (
            self.timestamps[entry.sequence_number]
            if self.timestamps is not None
            else None
        )
        return DecodedFramePacket(
            entry.sequence_number,
            entry.source_frame_ref,
            entry.timeline_placement,
            image,
            "BGR",
            timestamp_ns=timestamp,
            timestamp_quality=(
                TimestampQuality.EXACT_PTS
                if timestamp is not None
                else TimestampQuality.UNAVAILABLE
            ),
            gap=gap,
        )

    def close(self, reason):
        self.close_reasons.append(reason)

class _Processor:
    processor_id = "test.processor"
    temporal_capability = TemporalExecutionCapability.STATELESS_FRAME

    def __init__(self, *, fail_at=None, token=None):
        self.fail_at = fail_at
        self.token = token
        self.close_reasons = []
        self.reset_reasons = []
        self.context = None

    def open(self, context):
        self.context = context

    def process(self, packet):
        if packet.sequence_number == self.fail_at:
            raise RuntimeError("method exploded")
        if self.token is not None and packet.sequence_number == 0:
            self.token.cancel()
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            "diagnostic",
            {"mean": float(packet.image.mean())},
        )

    def reset(self, reason):
        self.reset_reasons.append(reason)

    def close(self, reason):
        self.close_reasons.append(reason)

    def flush(self):
        return ()


def _run(
    snapshot,
    reader,
    processor,
    *,
    gap_policy="explicit_gap",
    direction="forward",
    token=None,
):
    read_spec = TemporalReadSpec(snapshot, "test.reader")
    return SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "run",
            processor.processor_id,
            snapshot,
            {"threshold": 3},
            gap_policy=gap_policy,
            direction=direction,
        ),
        reader=reader,
        read_spec=read_spec,
        processor=processor,
        cancellation=token,
    )


def test_runner_progress_is_per_visited_frame_not_per_output():
    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _Processor()
    progress = []

    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("run_progress", processor.processor_id, snapshot),
        reader=reader,
        read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
        progress_callback=lambda visited, total: progress.append((visited, total)),
    )

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert progress == [(1, 3), (2, 3), (3, 3)]


def test_temporal_run_spec_rejects_range_above_frame_budget():
    snapshot = _snapshot(2)

    with pytest.raises(TemporalRunBudgetExceeded) as error:
        TemporalRunSpec(
            "bounded",
            _Processor.processor_id,
            snapshot,
            budget=TemporalRangeBudget(max_frame_count=1),
        )

    assert error.value.code is TemporalBudgetCode.FRAME_COUNT


def test_runner_stops_before_processing_decoded_bytes_above_budget():
    snapshot = _snapshot(1)
    processor = _Processor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "decoded-budget",
            processor.processor_id,
            snapshot,
            budget=TemporalRangeBudget(max_decoded_bytes=11),
        ),
        reader=_Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
    )

    assert outcome.status is TemporalRunStatus.FAILED
    assert outcome.decoded_bytes == 12
    assert outcome.observations == ()
    assert outcome.issues[-1].code == (
        TemporalBudgetCode.DECODED_BYTES.value
    )


def test_runner_stops_before_publishing_mask_above_budget():
    class _MaskProcessor(_Processor):
        def process(self, packet):
            return TemporalObservation(
                packet.sequence_number,
                packet.source_frame_ref,
                "track_mask_observation",
                {"track_id": "mask-1", "mask_byte_count": 5},
            )

    snapshot = _snapshot(1)
    processor = _MaskProcessor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "mask-budget",
            processor.processor_id,
            snapshot,
            budget=TemporalRangeBudget(max_mask_bytes=4),
        ),
        reader=_Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
    )

    assert outcome.status is TemporalRunStatus.FAILED
    assert outcome.mask_bytes == 5
    assert outcome.observations == ()
    assert outcome.issues[-1].code == TemporalBudgetCode.MASK_BYTES.value


def test_runner_reports_cancellation_latency_budget_overrun():
    class _SlowCloseProcessor(_Processor):
        def close(self, reason):
            time.sleep(0.01)
            super().close(reason)

    snapshot = _snapshot(1)
    token = TemporalCancellationToken()
    processor = _SlowCloseProcessor(token=token)
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "cancel-budget",
            processor.processor_id,
            snapshot,
            budget=TemporalRangeBudget(cancellation_latency_ms=1),
        ),
        reader=_Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
        cancellation=token,
    )

    assert outcome.status is TemporalRunStatus.CANCELLED
    assert outcome.issues[-1].code == (
        TemporalBudgetCode.CANCELLATION_LATENCY.value
    )


def test_processing_scale_normalizes_bbox_back_to_source_coordinates():
    class _ScaledProcessor(_Processor):
        def process(self, packet):
            height, width = packet.image.shape[:2]
            return TemporalObservation(
                packet.sequence_number, packet.source_frame_ref, "track_observation",
                {
                    "bbox": [0, 0, width, height],
                    "regions": [{"bbox": [1, 2, 3, 4]}],
                    "vectors": [{"x": 1, "y": 2, "dx": 3, "dy": 4}],
                },
            )

    snapshot = _snapshot(1)
    reader = _Reader(snapshot)
    processor = _ScaledProcessor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "scaled", processor.processor_id, snapshot, processing_scale=0.5
        ),
        reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
    )

    payload = outcome.observations[0].payload
    assert payload["bbox"] == [0.0, 0.0, 2.0, 2.0]
    assert payload["regions"][0]["bbox"] == [2.0, 4.0, 6.0, 8.0]
    assert payload["vectors"][0] == {"x": 2.0, "y": 4.0, "dx": 6.0, "dy": 8.0}
    assert payload["processing_scale"] == 0.5
    assert payload["bbox_coordinate_contract"] == {
        "space": "source_image_px",
        "units": "px",
        "origin": "top_left",
        "image_size_px": {"width": 2, "height": 2},
    }
    assert (
        payload["spatial_coordinate_contract"]
        == payload["bbox_coordinate_contract"]
    )


def test_mog2_runner_persists_metric_and_source_bound_regions():
    class _MotionReader(_Reader):
        def read_next(self):
            packet = super().read_next()
            if packet is not None and packet.sequence_number == 2:
                return replace(
                    packet,
                    image=np.full_like(packet.image, 255),
                )
            return packet

    snapshot = _snapshot(3)
    processor = MotionMog2Processor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec(
            "motion_dual_output",
            processor.processor_id,
            snapshot,
            {
                "minimum_area": 1,
                "morphology_kernel": 1,
                "reference_frames": 1,
            },
        ),
        reader=_MotionReader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor,
    )

    assert outcome.status is TemporalRunStatus.COMPLETED
    by_kind = {}
    for observation in outcome.observations:
        by_kind.setdefault(observation.output_kind, []).append(observation)
    assert set(by_kind) == {"motion_metric", "motion_regions"}
    assert len(by_kind["motion_metric"]) == 3
    assert len(by_kind["motion_regions"]) == 3
    metric = by_kind["motion_metric"][-1]
    regions = by_kind["motion_regions"][-1]
    assert metric.payload["schema_version"] == (
        MOG2_MOTION_METRIC_SCHEMA_VERSION
    )
    assert regions.payload["schema_version"] == (
        MOG2_MOTION_REGIONS_SCHEMA_VERSION
    )
    assert metric.empty is False
    assert metric.payload["motion_ratio"] > 0
    assert regions.empty is False
    assert regions.payload["regions"]
    assert regions.payload["spatial_coordinate_contract"] == {
        "space": "source_image_px",
        "units": "px",
        "origin": "top_left",
        "image_size_px": {"width": 2, "height": 2},
    }


def test_runner_completes_ordered_snapshot_without_ui_context():
    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _Processor()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.sequence_number for item in outcome.observations] == [0, 1, 2]
    assert processor.context.params["threshold"] == 3
    assert not hasattr(processor.context, "panel")
    assert reader.close_reasons == ["completed"]
    assert processor.close_reasons == ["completed"]


def test_runner_cancellation_closes_reader_and_processor():
    snapshot = _snapshot()
    token = TemporalCancellationToken()
    reader = _Reader(snapshot)
    processor = _Processor(token=token)

    outcome = _run(snapshot, reader, processor, token=token)

    assert outcome.status is TemporalRunStatus.CANCELLED
    assert outcome.visited_count == 1
    assert reader.close_reasons == ["cancelled"]
    assert processor.close_reasons == ["cancelled"]


@pytest.mark.parametrize("boundary", ["decode", "processor", "flush", "lazy_flush"])
def test_stop_discards_late_decoder_processor_and_flush_outputs(boundary):
    snapshot = _snapshot(1)
    entered, release = Event(), Event()
    token = TemporalCancellationToken()
    processed, streamed, progress = [], [], []

    def barrier():
        entered.set()
        assert release.wait(5), "gated CV operation did not drain"

    class Reader(_Reader):
        def read_next(self):
            packet = super().read_next()
            if boundary == "decode" and packet is not None:
                barrier()
            return packet

    class Processor(_Processor):
        def process(self, packet):
            processed.append(packet.sequence_number)
            if boundary == "processor":
                barrier()
            return super().process(packet)

        def flush(self):
            if boundary == "lazy_flush":
                def produce():
                    barrier()
                    yield TemporalObservation(0, snapshot.entries[0].source_frame_ref, "diagnostic", {"late": True})
                return produce()
            if boundary != "flush":
                return ()
            barrier()
            return (TemporalObservation(0, snapshot.entries[0].source_frame_ref, "diagnostic", {"late": True}),)

    reader, processor = Reader(snapshot), Processor()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(SequentialTemporalRunner().run,
            run_spec=TemporalRunSpec("stop-gated", processor.processor_id, snapshot),
            reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"), processor=processor,
            cancellation=token, observation_sink=streamed.append,
            progress_callback=lambda visited, total: progress.append((visited, total)))
        try:
            assert entered.wait(5)
            token.cancel()
        finally:
            release.set()
        outcome = future.result(timeout=5)
    assert outcome.status is TemporalRunStatus.CANCELLED
    assert reader.close_reasons == processor.close_reasons == ["cancelled"]
    if boundary in {"flush", "lazy_flush"}:
        assert len(streamed) == len(outcome.observations) == 1 and not streamed[0].payload.get("late")
    else:
        assert streamed == progress == [] and outcome.observations == ()
        assert processed == ([] if boundary == "decode" else [0])
        assert outcome.visited_count == (0 if boundary == "decode" else 1)


def test_runner_decode_error_is_explicit_and_cleanup_is_guaranteed():
    snapshot = _snapshot()
    reader = _Reader(snapshot, fail_at=1)
    processor = _Processor()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.issues[-1].code == "run_execution_failed"
    assert reader.close_reasons == ["failed"]
    assert processor.close_reasons == ["failed"]


def test_runner_method_error_is_partial_after_committed_observation():
    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _Processor(fail_at=1)

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.issues[-1].code == "method_execution_failed"
    assert reader.close_reasons == ["method_failed"]


def test_runner_gap_reset_policy_resets_state_and_preserves_sequence():
    snapshot = _snapshot()
    reader = _Reader(snapshot, gap_at=1)
    processor = _Processor()

    outcome = _run(snapshot, reader, processor, gap_policy="reset")

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.sequence_number for item in outcome.observations] == [0, 2]
    assert processor.reset_reasons == [FrameGapReason.DECODE_FAILED.value]
    assert outcome.issues[0].sequence_number == 1


def test_runner_rejects_early_eof_from_offline_reader():
    snapshot = _snapshot()
    reader = _Reader(snapshot, end_at=1)
    processor = _Processor()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.visited_count == 1
    assert outcome.issues[-1].code == "input_ended_early"
    assert outcome.issues[-1].sequence_number == 1
    assert reader.close_reasons == ["input_incomplete"]
    assert processor.close_reasons == ["input_incomplete"]


def test_runner_rejects_packet_identity_outside_frozen_snapshot():
    class _WrongIdentityReader(_Reader):
        def read_next(self):
            packet = super().read_next()
            if packet is None:
                return None
            return DecodedFramePacket(
                packet.sequence_number,
                SourceFrameRef(
                    "another_asset",
                    "another_revision",
                    source_frame_ordinal=packet.sequence_number,
                ),
                packet.timeline_placement,
                packet.image,
                packet.color_space,
            )

    snapshot = _snapshot(1)
    reader = _WrongIdentityReader(snapshot)
    processor = _Processor()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.FAILED
    assert outcome.visited_count == 0
    assert outcome.observations == ()
    assert outcome.issues[-1].code == "input_snapshot_mismatch"
    assert reader.close_reasons == ["input_contract_failed"]
    assert processor.close_reasons == ["input_contract_failed"]


def test_runner_routes_timestamp_regression_through_reset_gap_policy():
    snapshot = _snapshot()
    reader = _Reader(snapshot, timestamps=(100, 90, 110))
    processor = _Processor()

    outcome = _run(snapshot, reader, processor, gap_policy="reset")

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.sequence_number for item in outcome.observations] == [0, 2]
    assert outcome.issues[-1].code == FrameGapReason.NON_MONOTONIC_TIMESTAMP.value
    assert outcome.issues[-1].sequence_number == 1
    assert processor.reset_reasons == [FrameGapReason.NON_MONOTONIC_TIMESTAMP.value]


def test_runner_stops_on_timestamp_regression_with_fail_policy():
    snapshot = _snapshot(2)
    reader = _Reader(snapshot, timestamps=(100, 90))
    processor = _Processor()

    outcome = _run(snapshot, reader, processor, gap_policy="fail")

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert [item.sequence_number for item in outcome.observations] == [0]
    assert outcome.issues[-1].code == FrameGapReason.NON_MONOTONIC_TIMESTAMP.value
    assert reader.close_reasons == ["gap_failed"]
    assert processor.close_reasons == ["gap_failed"]


def test_runner_accepts_decreasing_timestamps_for_declared_backward_run():
    snapshot = _snapshot()
    reader = _Reader(snapshot, timestamps=(100, 90, 80))
    processor = _Processor()

    outcome = _run(snapshot, reader, processor, direction="backward")

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.sequence_number for item in outcome.observations] == [0, 1, 2]
    assert outcome.issues == ()


def test_runner_allows_equal_timestamp_only_for_repeated_frame_identity():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    snapshot = TemporalInputSnapshot(
        "duplicate",
        (
            TemporalInputEntry(0, ref),
            TemporalInputEntry(1, ref),
        ),
    )
    reader = _Reader(snapshot, timestamps=(100, 100))
    processor = _Processor()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.sequence_number for item in outcome.observations] == [0, 1]
    assert outcome.issues == ()


def test_runner_preflight_rejects_processor_mismatch_before_open():
    snapshot = _snapshot(1)
    reader = _Reader(snapshot)
    processor = _Processor()
    read_spec = TemporalReadSpec(snapshot, "test.reader")

    try:
        SequentialTemporalRunner().run(
            run_spec=TemporalRunSpec("run", "another.processor", snapshot),
            reader=reader,
            read_spec=read_spec,
            processor=processor,
        )
    except ValueError as exc:
        assert "mismatch" in str(exc)
    else:
        raise AssertionError("Temporal preflight accepted another processor.")
    assert not hasattr(reader, "read_spec")


def test_runner_can_stream_observations_without_retaining_payloads():
    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _Processor()
    streamed = []
    read_spec = TemporalReadSpec(snapshot, "test.reader")

    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("run", processor.processor_id, snapshot),
        reader=reader,
        read_spec=read_spec,
        processor=processor,
        observation_sink=streamed.append,
        retain_observations=False,
    )

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert outcome.observations == ()
    assert [item.sequence_number for item in streamed] == [0, 1, 2]


def test_runner_flush_failure_is_partial_and_closes_with_failed_reason():
    class _FlushFailure(_Processor):
        def flush(self):
            raise RuntimeError("flush failed")

    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _FlushFailure()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.issues[-1].code == "run_execution_failed"
    assert reader.close_reasons == ["run_failed"]
    assert processor.close_reasons == ["run_failed"]


def test_runner_rejects_flush_observation_outside_frozen_input_identity():
    class _ForeignFlush(_Processor):
        def flush(self):
            return (
                TemporalObservation(
                    99,
                    SourceFrameRef(
                        "foreign-asset",
                        "foreign-revision",
                        source_frame_ordinal=99,
                    ),
                    "diagnostic",
                    {"flushed": True},
                ),
            )

    snapshot = _snapshot()
    reader = _Reader(snapshot)
    processor = _ForeignFlush()

    outcome = _run(snapshot, reader, processor)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.issues[-1].code == "flush_contract_failed"
    assert "frozen input/source identity" in outcome.issues[-1].message
    assert [item.sequence_number for item in outcome.observations] == [
        0,
        1,
        2,
    ]
    assert reader.close_reasons == ["run_failed"]
    assert processor.close_reasons == ["run_failed"]
