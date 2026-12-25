from __future__ import annotations

import cv2
import numpy as np

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
    ImageSequenceTemporalFrameReader,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureSourceFrameResolver,
    RegisteredTemporalSource,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal import TemporalRunSpec
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.cv.temporal.diagnostic_processor import (
    FrameDigestDiagnosticProcessor,
)
from screen_selector.cv.temporal.service import (
    stable_config_hash,
    stable_input_snapshot_hash,
)


def test_diagnostic_range_decode_run_store_reload_and_query(tmp_path, caplog):
    frames = []
    for index, value in enumerate((20, 80, 140)):
        path = tmp_path / f"frame_{index}.png"
        assert cv2.imwrite(str(path), np.full((5, 7, 3), value, np.uint8))
        frames.append(str(path))
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=tuple(frames),
    )
    refs = tuple(
        SourceFrameRef(source.asset_id, source.asset_revision_id, source_frame_ordinal=i)
        for i in range(3)
    )
    snapshot = TemporalInputSnapshot(
        "snapshot_e2e",
        tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs)),
    )
    run_spec = TemporalRunSpec(
        "run_e2e",
        FrameDigestDiagnosticProcessor.processor_id,
        snapshot,
        {"fixture": "fixed"},
        authored_recipe_digest="a" * 64,
        compiled_plan_digest="b" * 64,
        capability_plan={"ready": True},
    )
    reader = ImageSequenceTemporalFrameReader(
        CaptureSourceFrameResolver((RegisteredTemporalSource(source),))
    )
    read_spec = TemporalReadSpec(snapshot, reader.implementation_id)
    store = TemporalRunStoreService(tmp_path / "results")

    with caplog.at_level(
        "INFO",
        logger="screen_selector.cv.sequence_runtime",
    ):
        outcome = TemporalRunService(store).execute(
            run_spec=run_spec,
            reader=reader,
            read_spec=read_spec,
            processor=FrameDigestDiagnosticProcessor(),
        )

    assert outcome.status.value == "completed"
    assert outcome.observations == ()
    record = TemporalRunStoreService(tmp_path / "results").query_service().get_run(
        "run_e2e"
    )
    assert record.status is StoredRunStatus.COMPLETED
    assert record.coverage.succeeded_count == 3
    assert record.input_snapshot_hash == stable_input_snapshot_hash(run_spec)
    assert record.config_hash == stable_config_hash(run_spec)
    config = store.query_service().get_run_config("run_e2e")
    assert config["authored_recipe_digest"] == "a" * 64
    assert config["compiled_plan_digest"] == "b" * 64
    assert config["capability_plan"] == {"ready": True}
    assert (
        config["execution_recipe"]["execution"][
            "authored_recipe_digest"
        ]
        == "a" * 64
    )
    queried = store.query_service().query_frame("run_e2e", refs[1])
    assert queried[0].payload["shape"] == [5, 7, 3]
    assert queried[0].payload["mean_luma"] == 80.0
    assert "Temporal result writer started: run_id=run_e2e" in caplog.text
    assert (
        "Temporal result persisted: run_id=run_e2e status=completed"
        in caplog.text
    )
    assert "observations=3 empty_observations=0" in caplog.text
    assert "output_kinds=(('frame_diagnostic', 3),)" in caplog.text
    assert "fixture" not in caplog.text


def test_deterministic_input_and_config_hashes_change_on_identity_or_params():
    first_ref = SourceFrameRef("asset", "revision_a", source_frame_ordinal=0)
    second_ref = SourceFrameRef("asset", "revision_b", source_frame_ordinal=0)
    first = TemporalRunSpec(
        "run_1",
        "processor",
        TemporalInputSnapshot("snapshot", (TemporalInputEntry(0, first_ref),)),
        {"value": 1},
    )
    equivalent = TemporalRunSpec(
        "run_2",
        "processor",
        first.input_snapshot,
        {"value": 1},
    )
    changed_source = TemporalRunSpec(
        "run_3",
        "processor",
        TemporalInputSnapshot("snapshot", (TemporalInputEntry(0, second_ref),)),
        {"value": 1},
    )
    changed_config = TemporalRunSpec(
        "run_4", "processor", first.input_snapshot, {"value": 2}
    )
    changed_definition = TemporalRunSpec(
        "run_5", "processor", first.input_snapshot, {"value": 1},
        execution_definition={"kind": "temporal_method_flow", "graph": {"version": 2}},
    )

    assert stable_input_snapshot_hash(first) == stable_input_snapshot_hash(equivalent)
    assert stable_config_hash(first) == stable_config_hash(equivalent)
    assert stable_input_snapshot_hash(first) != stable_input_snapshot_hash(changed_source)
    assert stable_config_hash(first) != stable_config_hash(changed_config)
    assert stable_config_hash(first) != stable_config_hash(changed_definition)
    assert stable_config_hash(first, {"implementation_id": "a"}) != stable_config_hash(
        first, {"implementation_id": "b"}
    )


def test_early_reader_eof_is_persisted_as_partial_input_failure(tmp_path):
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(2)
    )
    snapshot = TemporalInputSnapshot(
        "early-eof",
        tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs)),
    )

    class _EarlyReader:
        implementation_id = "test.early-reader"

        def open(self, _read_spec):
            self._read = False

        def read_next(self):
            if self._read:
                return None
            self._read = True
            return DecodedFramePacket(
                0,
                refs[0],
                None,
                np.zeros((2, 2, 3), np.uint8),
                "BGR",
            )

        def close(self, _reason):
            pass

    processor = FrameDigestDiagnosticProcessor()
    run_spec = TemporalRunSpec(
        "early-eof-run",
        processor.processor_id,
        snapshot,
    )
    store = TemporalRunStoreService(tmp_path)

    outcome = TemporalRunService(store).execute(
        run_spec=run_spec,
        reader=_EarlyReader(),
        read_spec=TemporalReadSpec(snapshot, _EarlyReader.implementation_id),
        processor=processor,
    )

    record = store.query_service().get_run(run_spec.run_id)
    assert outcome.status.value == "partial"
    assert outcome.issues[-1].code == "input_ended_early"
    assert record.coverage.visited_count == 1
    assert record.coverage.failed_count == 1
