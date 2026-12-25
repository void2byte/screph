from __future__ import annotations

import numpy as np
import pytest

from screen_selector.capture.application.live_temporal_reader import (
    LiveBackpressureError,
    LiveTemporalFrameReader,
)
from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef


def _packet(sequence):
    return DecodedFramePacket(
        sequence,
        SourceFrameRef("live_asset", "live_revision", source_frame_ordinal=sequence),
        None,
        np.zeros((2, 2, 3), np.uint8),
        "BGR",
        source_generation=sequence,
    )


def _open(reader):
    reader.open(
        TemporalReadSpec(
            TemporalInputSnapshot("live_snapshot", ()),
            reader.implementation_id,
        )
    )


def test_live_reader_preserves_order_and_finishes_explicitly():
    reader = LiveTemporalFrameReader(capacity=2)
    _open(reader)
    reader.push(_packet(0))
    reader.push(_packet(1))
    reader.finish()

    assert reader.read_next().sequence_number == 0
    assert reader.read_next().sequence_number == 1
    assert reader.read_next() is None
    reader.close("completed")


def test_live_reader_rejects_backpressure_without_silent_drop():
    reader = LiveTemporalFrameReader(capacity=1)
    _open(reader)
    reader.push(_packet(0))

    with pytest.raises(LiveBackpressureError, match="not accepted"):
        reader.push(_packet(1))


def test_live_reader_rejects_non_monotonic_sequence():
    reader = LiveTemporalFrameReader(capacity=2)
    _open(reader)
    reader.push(_packet(2))

    with pytest.raises(ValueError, match="increase"):
        reader.push(_packet(2))


@pytest.mark.parametrize(
    ("policy", "expected"),
    (("drop_oldest", [(0, True), (1, False)]), ("drop_newest", [(0, False), (1, True)])),
)
def test_live_reader_reports_explicit_gap_for_drop_policy(policy, expected):
    reader = LiveTemporalFrameReader(capacity=1, backpressure_policy=policy)
    _open(reader)
    reader.push(_packet(0))
    reader.push(_packet(1))
    reader.finish()

    packets = [reader.read_next(), reader.read_next()]

    assert [(item.sequence_number, item.gap is not None) for item in packets] == expected
    gap_packet = next(item for item in packets if item.gap is not None)
    assert gap_packet.gap.reason.value == "live_backpressure_drop"
    assert gap_packet.source_generation == gap_packet.sequence_number
    assert reader.dropped_count == 1


def test_live_reader_rejects_unknown_backpressure_policy():
    with pytest.raises(ValueError, match="Unsupported"):
        LiveTemporalFrameReader(backpressure_policy="automatic")
