from __future__ import annotations

from dataclasses import replace
from threading import Thread

import numpy as np
import pytest

from screen_selector.capture.application.live_temporal_reader import (
    LiveTemporalFrameReader,
)
from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal import (
    TemporalCancellationToken,
    TemporalExecutionCapability,
    TemporalObservation,
    TemporalRangeBudget,
    TemporalRunSpec,
    TemporalRunStatus,
)
from screen_selector.cv.temporal.service import TemporalRunService


class _LiveProcessor:
    processor_id = "test.live.processor"
    temporal_capability = TemporalExecutionCapability.STATELESS_FRAME

    def open(self, context):
        self.opened = True
        self.reset_reasons = []

    def process(self, packet):
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            "live_metric",
            {"mean": float(packet.image.mean())},
        )

    def reset(self, reason):
        self.reset_reasons.append(reason)

    def close(self, reason):
        self.closed_reason = reason

    def flush(self):
        return ()


def _packet(
    sequence,
    value,
    *,
    asset_id="live_asset",
    asset_revision_id="live_revision",
    source_generation=None,
):
    return DecodedFramePacket(
        sequence,
        SourceFrameRef(
            asset_id,
            asset_revision_id,
            source_frame_ordinal=sequence,
        ),
        None,
        np.full((2, 2, 3), value, np.uint8),
        "BGR",
        source_generation=source_generation,
    )


def _spec(reader, run_id="live_run", *, gap_policy="reset"):
    snapshot = TemporalInputSnapshot("live_snapshot", ())
    return (
        TemporalRunSpec(
            run_id,
            _LiveProcessor.processor_id,
            snapshot,
            {},
            gap_policy,
            "live",
        ),
        TemporalReadSpec(snapshot, reader.implementation_id),
    )


def test_live_run_streams_bounded_packets_into_transactional_store(tmp_path):
    reader = LiveTemporalFrameReader(capacity=3)
    run_spec, read_spec = _spec(reader)

    def produce():
        assert reader.wait_until_open(2.0)
        reader.push(_packet(0, 10))
        reader.push(_packet(1, 20))
        reader.finish()

    producer = Thread(target=produce)
    producer.start()
    store = TemporalRunStoreService(tmp_path)
    outcome = TemporalRunService(store).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=_LiveProcessor(),
    )
    producer.join(2.0)

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert outcome.requested_count == 2
    record = store.query_service().get_run("live_run")
    assert record.status is StoredRunStatus.COMPLETED
    assert record.coverage.requested_count == 2
    assert record.coverage.succeeded_count == 2


def test_live_run_enforces_frame_count_budget(tmp_path):
    reader = LiveTemporalFrameReader(capacity=3)
    run_spec, read_spec = _spec(reader, "bounded-live")
    run_spec = replace(
        run_spec,
        budget=TemporalRangeBudget(
            max_frame_count=1,
            max_decoded_bytes=1024,
            max_mask_bytes=1024,
            cancellation_latency_ms=1_000,
        ),
    )

    def produce():
        assert reader.wait_until_open(2.0)
        reader.push(_packet(0, 10))
        reader.push(_packet(1, 20))
        reader.finish()

    producer = Thread(target=produce)
    producer.start()
    outcome = TemporalRunService(TemporalRunStoreService(tmp_path)).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=_LiveProcessor(),
    )
    producer.join(2.0)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.visited_count == 2
    assert outcome.issues[-1].code == "temporal_frame_count_budget_exceeded"


def test_live_run_cancellation_interrupts_blocked_reader(tmp_path):
    reader = LiveTemporalFrameReader(capacity=1)
    run_spec, read_spec = _spec(reader, "cancelled_live")
    token = TemporalCancellationToken()

    def cancel():
        assert reader.wait_until_open(2.0)
        token.cancel()

    canceller = Thread(target=cancel)
    canceller.start()
    outcome = TemporalRunService(TemporalRunStoreService(tmp_path)).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=_LiveProcessor(),
        cancellation=token,
    )
    canceller.join(2.0)

    assert outcome.status is TemporalRunStatus.CANCELLED
    assert outcome.visited_count == 0


def test_live_source_identity_change_resets_before_processing_new_source(tmp_path):
    reader = LiveTemporalFrameReader(capacity=3)
    run_spec, read_spec = _spec(reader, "live-source-reset")
    processor = _LiveProcessor()

    def produce():
        assert reader.wait_until_open(2.0)
        reader.push(_packet(0, 10))
        reader.push(
            _packet(
                1,
                20,
                asset_id="replacement_asset",
                asset_revision_id="replacement_revision",
            )
        )
        reader.finish()

    producer = Thread(target=produce)
    producer.start()
    store = TemporalRunStoreService(tmp_path)
    outcome = TemporalRunService(store).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=processor,
    )
    producer.join(2.0)

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert [item.code for item in outcome.issues] == ["source_identity_changed"]
    assert processor.reset_reasons == ["source_identity_changed"]
    coverage = store.query_service().get_run(run_spec.run_id).coverage
    assert coverage.succeeded_count == 2
    assert coverage.gap_count == 1


def test_live_source_generation_change_resets_with_stable_frame_identity(tmp_path):
    reader = LiveTemporalFrameReader(capacity=3)
    run_spec, read_spec = _spec(reader, "live-generation-reset")
    processor = _LiveProcessor()

    def produce():
        assert reader.wait_until_open(2.0)
        reader.push(_packet(0, 10, source_generation=7))
        reader.push(_packet(1, 20, source_generation=8))
        reader.finish()

    producer = Thread(target=produce)
    producer.start()
    outcome = TemporalRunService(TemporalRunStoreService(tmp_path)).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=processor,
    )
    producer.join(2.0)

    assert outcome.status is TemporalRunStatus.COMPLETED
    assert outcome.issues[-1].code == "source_identity_changed"
    assert "Previous generation=7, current generation=8" in (
        outcome.issues[-1].message
    )
    assert processor.reset_reasons == ["source_identity_changed"]


@pytest.mark.parametrize("gap_policy", ("explicit_gap", "fail"))
def test_live_source_identity_change_fails_closed_without_reset_policy(
    tmp_path,
    gap_policy,
):
    reader = LiveTemporalFrameReader(capacity=3)
    run_spec, read_spec = _spec(
        reader,
        f"live-source-{gap_policy}",
        gap_policy=gap_policy,
    )
    processor = _LiveProcessor()

    def produce():
        assert reader.wait_until_open(2.0)
        reader.push(_packet(0, 10))
        reader.push(
            _packet(
                1,
                20,
                asset_revision_id="replacement_revision",
            )
        )
        reader.finish()

    producer = Thread(target=produce)
    producer.start()
    outcome = TemporalRunService(TemporalRunStoreService(tmp_path)).execute(
        run_spec=run_spec,
        reader=reader,
        read_spec=read_spec,
        processor=processor,
    )
    producer.join(2.0)

    assert outcome.status is TemporalRunStatus.PARTIAL
    assert outcome.visited_count == 2
    assert outcome.issues[-1].code == "source_identity_changed"
    assert processor.reset_reasons == []
    assert processor.closed_reason == "gap_failed"
