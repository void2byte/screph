from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    CapturedFrameTemporalReader, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.temporal import SequentialTemporalRunner, TemporalRunSpec, TemporalRunStatus
from screen_selector.cv.temporal.processors.tracker_mil import TrackerMilProcessor
from screen_selector.cv.temporal.processors import tracker_opencv


def _run(processor, seed, scale):
    snapshot = TemporalInputSnapshot("seed-probe", (
        TemporalInputEntry(0, SourceFrameRef("asset", "revision", source_frame_ordinal=0)),
    ))
    image = np.random.default_rng(7).integers(0, 256, (240, 320, 3), dtype=np.uint8)
    reader = CapturedFrameTemporalReader(lambda ordinal, color: image.copy())
    spec = TemporalRunSpec("seed-probe", processor.processor_id, snapshot,
                           {"seed_bbox": seed}, processing_scale=scale)
    outcome = SequentialTemporalRunner().run(
        run_spec=spec, reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id), processor=processor,
    )
    assert tuple(spec.params["seed_bbox"]) == tuple(seed)
    return outcome


@pytest.mark.parametrize("algorithm", ["MIL", "CSRT", "KCF"])
def test_seed_tracks_the_same_source_box_at_reduced_processing_scale(monkeypatch, algorithm):
    received = []

    class NativeTrackerProbe:
        def init(self, image, bbox):
            received.append((image.shape[:2], bbox))
            return None

    if algorithm == "MIL":
        if not hasattr(cv2, "TrackerMIL_create"):
            pytest.skip("OpenCV MIL unavailable in this environment")
        factory = TrackerMilProcessor
    else:
        monkeypatch.setattr(tracker_opencv, "opencv_tracker_factory", lambda name: NativeTrackerProbe)
        factory = getattr(tracker_opencv, "Tracker" + algorithm.title() + "Processor")

    for scale in (1.0, 0.5):
        outcome = _run(factory(), [40, 30, 20, 20], scale)
        assert outcome.status is TemporalRunStatus.COMPLETED
        assert outcome.observations[0].payload["bbox"] == [40.0, 30.0, 20.0, 20.0]
    if algorithm != "MIL":
        assert received == [((240, 320), (40, 30, 20, 20)), ((120, 160), (20, 15, 10, 10))]


@pytest.mark.parametrize("seed", [[40, 30, 2, 2], [310, 20, 20, 20]])
def test_seed_invalid_at_processing_resolution_fails_explicitly(seed):
    outcome = _run(TrackerMilProcessor(), seed, 0.5)
    assert outcome.status is TemporalRunStatus.FAILED
    assert not outcome.observations
    assert any("seed_bbox" in issue.message for issue in outcome.issues)
