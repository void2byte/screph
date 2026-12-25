"""Terminal outputs obey the same budgets and Stop boundary as frame outputs."""

import pytest

from screen_selector.capture.application.temporal_reader import TemporalReadSpec
from screen_selector.cv.temporal import (
    SequentialTemporalRunner, TemporalCancellationToken, TemporalObservation,
    TemporalRangeBudget, TemporalRunSpec, TemporalRunStatus,
)
from tests.test_cv_temporal_runner import _Processor, _Reader, _snapshot


@pytest.mark.parametrize("retain", [False, True])
@pytest.mark.parametrize("limit,expected", [(4, TemporalRunStatus.PARTIAL), (5, TemporalRunStatus.COMPLETED)])
def test_flush_mask_uses_cumulative_budget_before_streaming(retain, limit, expected):
    snapshot = _snapshot(1)

    class Processor(_Processor):
        def process(self, packet):
            return TemporalObservation(0, packet.source_frame_ref, "track_mask_observation", {"mask_byte_count": 3})

        def flush(self):
            return (TemporalObservation(0, snapshot.entries[0].source_frame_ref,
                                        "track_mask_observation", {"mask_byte_count": 2}),)

    reader, processor, streamed = _Reader(snapshot), Processor(), []
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("flush-budget", processor.processor_id, snapshot,
                                budget=TemporalRangeBudget(max_mask_bytes=limit)),
        reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor, observation_sink=streamed.append, retain_observations=retain,
    )
    assert outcome.status is expected
    assert outcome.mask_bytes == 5
    assert [item.payload["mask_byte_count"] for item in streamed] == ([3] if limit == 4 else [3, 2])
    assert outcome.observations == (tuple(streamed) if retain else ())
    if limit == 4:
        assert outcome.issues[-1].code == "temporal_mask_byte_budget_exceeded"
    reason = "mask_byte_budget_exceeded" if limit == 4 else "completed"
    assert reader.close_reasons == processor.close_reasons == [reason]


@pytest.mark.parametrize("mask_bytes", [None, True, -1, "4"])
def test_invalid_flush_mask_is_rejected_before_publication(mask_bytes):
    snapshot = _snapshot(1)

    class Processor(_Processor):
        def flush(self):
            return (TemporalObservation(0, snapshot.entries[0].source_frame_ref,
                                        "track_mask_observation", {"mask_byte_count": mask_bytes}),)

    reader, processor, streamed = _Reader(snapshot), Processor(), []
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("invalid-flush", processor.processor_id, snapshot),
        reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor, observation_sink=streamed.append,
    )
    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.issues[-1].code == "flush_contract_failed"
    assert [item.output_kind for item in streamed] == ["diagnostic"]
    assert outcome.observations == tuple(streamed)
    assert reader.close_reasons == processor.close_reasons == ["run_failed"]


@pytest.mark.parametrize("retain", [False, True])
@pytest.mark.parametrize("boundary", ["process", "flush"])
def test_stop_from_sink_prevents_remaining_outputs_and_progress(boundary, retain):
    snapshot, token, streamed, progress = _snapshot(1), TemporalCancellationToken(), [], []

    def rows():
        return tuple(TemporalObservation(0, snapshot.entries[0].source_frame_ref,
                                         "diagnostic", {"row": index}) for index in range(3))

    class Processor(_Processor):
        def process(self, packet):
            return rows() if boundary == "process" else super().process(packet)

        def flush(self):
            return rows() if boundary == "flush" else ()

    def publish(observation):
        streamed.append(observation)
        if "row" in observation.payload:
            token.cancel()

    reader, processor = _Reader(snapshot), Processor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("stop-publication", processor.processor_id, snapshot),
        reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor, cancellation=token, observation_sink=publish,
        retain_observations=retain, progress_callback=lambda *value: progress.append(value),
    )
    assert outcome.status is TemporalRunStatus.CANCELLED
    assert [item.payload["row"] for item in streamed if "row" in item.payload] == [0]
    assert outcome.observations == (tuple(streamed) if retain else ())
    assert progress == ([] if boundary == "process" else [(1, 1)])
    assert reader.close_reasons == processor.close_reasons == ["cancelled"]


@pytest.mark.parametrize("boundary", ["decode", "process", "flush"])
def test_interrupted_operation_error_remains_cancelled(boundary):
    snapshot, token = _snapshot(1), TemporalCancellationToken()

    def interrupt():
        token.cancel()
        raise RuntimeError("operation was interrupted by Stop")

    class Reader(_Reader):
        def read_next(self):
            if boundary == "decode":
                interrupt()
            return super().read_next()

    class Processor(_Processor):
        def process(self, packet):
            if boundary == "process":
                interrupt()
            return super().process(packet)

        def flush(self):
            if boundary == "flush":
                interrupt()
            return ()

    reader, processor = Reader(snapshot), Processor()
    outcome = SequentialTemporalRunner().run(
        run_spec=TemporalRunSpec("stop-error", processor.processor_id, snapshot),
        reader=reader, read_spec=TemporalReadSpec(snapshot, "test.reader"),
        processor=processor, cancellation=token,
    )
    assert outcome.status is TemporalRunStatus.CANCELLED
    assert not outcome.issues
    assert reader.close_reasons == processor.close_reasons == ["cancelled"]
    assert len(outcome.observations) == (1 if boundary == "flush" else 0)
