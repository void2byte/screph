from __future__ import annotations

import hashlib
import json
import time

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import (
    FrameQueryStatus,
    RunFreshnessStatus,
    StoredRunStatus,
    TemporalRunIndexUnavailableError,
    TemporalRunStoreError,
    TemporalRunStoreService,
)
from screen_selector.cv.result_store.temporal_retention import (
    acquire_temporal_run_reader_lease,
    preview_temporal_run_prune,
    temporal_protected_run_ids,
)
from screen_selector.cv.temporal import TemporalObservation, TemporalRunIssue


def _writer(store, run_id="run_test", requested_count=3):
    return store.create_writer(
        run_id=run_id,
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=requested_count,
    )


def _observation(sequence, *, empty=False):
    return TemporalObservation(
        sequence,
        SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
        "diagnostic",
        {"value": sequence},
        empty=empty,
    )


def test_writer_commits_chunk_before_coverage_and_query_roundtrips(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store)
    writer.start()

    writer.append_observations(
        (_observation(0), _observation(1, empty=True)), visited_count=2
    )
    writer.finish(StoredRunStatus.PARTIAL, (TemporalRunIssue("gap", "missing", 2),))
    writer.close()

    record = store.query_service().get_run("run_test")
    assert record.status is StoredRunStatus.PARTIAL
    assert record.coverage.visited_count == 2
    assert record.coverage.succeeded_count == 1
    assert record.coverage.empty_count == 1
    assert record.next_chunk_sequence == 1
    assert (tmp_path / "runs/run_test/commit.json").is_file()
    assert (tmp_path / "runs/run_test/input_snapshot.json").is_file()
    assert (tmp_path / "runs/run_test/config_snapshot.json").is_file()
    assert (tmp_path / "runs/run_test/provenance.json").is_file()
    result = store.query_service().query_frame(
        "run_test", SourceFrameRef("asset", "revision", source_frame_ordinal=1)
    )
    assert len(result) == 1 and result[0].empty is True
    assert (
        store.query_service()
        .query_frame_state(
            "run_test", SourceFrameRef("asset", "revision", source_frame_ordinal=1)
        )
        .status
        is FrameQueryStatus.VALID_EMPTY
    )
    assert (
        store.query_service().evaluate_freshness("run_test", {"asset": "revision"})
        is RunFreshnessStatus.CURRENT
    )
    assert (
        store.query_service().evaluate_freshness("run_test", {"asset": "changed"})
        is RunFreshnessStatus.STALE
    )
    assert (
        store.query_service().evaluate_freshness("run_test", {})
        is RunFreshnessStatus.ORPHANED
    )


def test_reader_lease_protects_review_run_until_close(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    for run_id in ("run_a", "run_b"):
        writer = _writer(store, run_id=run_id, requested_count=1)
        writer.start()
        writer.append_observations((_observation(0),), visited_count=1)
        writer.finish(StoredRunStatus.COMPLETED)
        writer.close()

    lease = acquire_temporal_run_reader_lease(tmp_path, "run_a")
    assert temporal_protected_run_ids(tmp_path) == ("run_a",)
    protected_plan = preview_temporal_run_prune(
        tmp_path,
        max_runs=0,
        minimum_retained=0,
        grace_period_hours=0,
        now=time.time() + 10,
    )
    assert "run_a" not in {item.run_id for item in protected_plan.candidates}
    assert ("active_reader", ("run_a",)) in protected_plan.protected

    lease.close()
    assert temporal_protected_run_ids(tmp_path) == ()
    released_plan = preview_temporal_run_prune(
        tmp_path,
        max_runs=0,
        minimum_retained=0,
        grace_period_hours=0,
        now=time.time() + 10,
    )
    assert "run_a" in {item.run_id for item in released_plan.candidates}


def test_mask_preview_reads_one_hashed_artifact_under_fixed_budget(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="mask-run", requested_count=1)
    thumbnail = b"bounded-mask-thumbnail"
    thumbnail_hash = "sha256:" + hashlib.sha256(thumbnail).hexdigest()
    artifact_hash = "sha256:" + hashlib.sha256(b"full-mask").hexdigest()
    artifact_dir = tmp_path / "runs" / "mask-run" / "artifacts"
    artifact_dir.mkdir()
    (artifact_dir / "mask-1.thumb").write_bytes(thumbnail)
    observation = TemporalObservation(
        0,
        SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        "track_mask_observation",
        {
            "track_id": "mask-1",
            "state": "tracked",
            "artifact_hash": artifact_hash,
            "coverage_ratio": 0.25,
            "width": 64,
            "height": 32,
            "mask_byte_count": 128,
            "thumbnail_artifact_ref": "artifacts/mask-1.thumb",
            "thumbnail_artifact_hash": thumbnail_hash,
            "thumbnail_media_type": "image/png",
            "thumbnail_width": 32,
            "thumbnail_height": 16,
        },
    )
    writer.start()
    writer.append_observations((observation,), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    preview = store.query_service().query_track_mask_preview(
        "mask-run",
        "mask-1",
    )

    assert preview.artifact_hash == artifact_hash
    assert preview.coverage_ratio == 0.25
    assert preview.thumbnail_bytes == thumbnail
    assert preview.issue_codes == ()

    over_budget = store.query_service().query_track_mask_preview(
        "mask-run",
        "mask-1",
        max_preview_bytes=4,
    )
    assert over_budget.thumbnail_bytes == b""
    assert over_budget.issue_codes == (
        "mask_thumbnail_byte_budget_exceeded",
    )


def test_query_frame_uses_location_index_without_scanning_other_chunks(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="indexed-run", requested_count=2)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.append_observations((_observation(1),), visited_count=2)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    second_chunk = (
        tmp_path / "runs" / "indexed-run" / "chunks" / "observations_000001.jsonl"
    )
    second_chunk.unlink()

    result = store.query_service().query_frame(
        "indexed-run",
        SourceFrameRef("asset", "revision", source_frame_ordinal=0),
    )

    assert [item.sequence_number for item in result] == [0]
    assert (
        tmp_path
        / "runs"
        / "indexed-run"
        / "indexes"
        / "frame_index.json"
    ).is_file()


def test_current_run_missing_frame_index_fails_closed(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="indexed-run", requested_count=1)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "indexed-run"
        / "indexes"
        / "frame_index.json"
    ).unlink()

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="Frame location index is unavailable",
    ):
        store.query_service().query_frame(
            "indexed-run",
            SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        )


def test_current_run_missing_frame_location_sidecar_fails_closed(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="indexed-run", requested_count=2)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.append_observations((_observation(1),), visited_count=2)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "indexed-run"
        / "indexes"
        / "frame_locations_000001.jsonl"
    ).unlink()

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="Frame location chunk is unavailable",
    ):
        store.query_service().query_frame(
            "indexed-run",
            SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        )


def test_current_run_truncated_frame_location_sidecar_fails_closed(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="indexed-run", requested_count=2)
    writer.start()
    writer.append_observations(
        (_observation(0), _observation(1)),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    sidecar = (
        tmp_path
        / "runs"
        / "indexed-run"
        / "indexes"
        / "frame_locations_000000.jsonl"
    )
    sidecar.write_text(
        sidecar.read_text(encoding="utf-8").splitlines()[0] + "\n",
        encoding="utf-8",
    )

    with pytest.raises(
        TemporalRunStoreError,
        match="Invalid frame location chunk",
    ):
        store.query_service().query_frame(
            "indexed-run",
            SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        )


def test_empty_observation_chunk_is_represented_in_frame_index(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="empty-chunk", requested_count=1)
    writer.start()
    writer.append_observations((), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    payload = json.loads(
        (
            tmp_path
            / "runs"
            / "empty-chunk"
            / "indexes"
            / "frame_index.json"
        ).read_text(encoding="utf-8")
    )
    assert payload["chunks"][0]["chunk_sequence"] == 0
    assert payload["chunks"][0]["entry_count"] == 0
    assert payload["chunks"][0]["min_sequence"] is None
    assert payload["chunks"][0]["max_sequence"] is None


def test_frame_location_commit_rejects_chunk_count_mismatch(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="mismatched-commit", requested_count=1)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    commit_path = (
        tmp_path
        / "runs"
        / "mismatched-commit"
        / "commit.json"
    )
    commit = json.loads(commit_path.read_text(encoding="utf-8"))
    commit["chunk_count"] = 99
    commit_path.write_text(json.dumps(commit), encoding="utf-8")

    with pytest.raises(
        TemporalRunStoreError,
        match="chunk count mismatch",
    ):
        store.query_service().query_frame(
            "mismatched-commit",
            SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        )


def test_writer_builds_compact_track_inventory_at_commit(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="tracking-run", requested_count=3)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                ref,
                "track_observation",
                {
                    "track_id": "track-1",
                    "state": "tracked",
                    "confidence": 0.9,
                    "keyframe": True,
                },
            ),
            TemporalObservation(
                1,
                ref,
                "track_observation",
                {
                    "track_id": "track-1",
                    "state": "lost",
                    "confidence": 0.0,
                },
                empty=True,
            ),
            TemporalObservation(
                2,
                ref,
                "track_observation",
                {
                    "track_id": "track-2",
                    "state": "tracked",
                    "confidence": 0.75,
                },
            ),
        ),
        visited_count=3,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    inventory = store.query_service().query_track_inventory("tracking-run")

    assert [item.track_id for item in inventory] == ["track-1", "track-2"]
    first = inventory[0]
    assert first.first_sequence == 0
    assert first.last_sequence == 1
    assert first.observation_count == 2
    assert first.tracked_count == 1
    assert first.lost_count == 1
    assert first.empty_count == 1
    assert first.keyframe_count == 1
    assert first.confidence_count == 2
    assert first.last_state == "lost"
    assert first.mean_confidence == pytest.approx(0.45)
    assert [
        (
            span.state,
            span.first_sequence,
            span.last_sequence,
            span.observation_count,
        )
        for span in first.state_spans
    ] == [
        ("tracked", 0, 0, 1),
        ("lost", 1, 1, 1),
    ]
    assert first.lifecycle_truncated is False
    assert (
        tmp_path
        / "runs"
        / "tracking-run"
        / "indexes"
        / "track_inventory.json"
    ).is_file()


def test_repeated_confidence_keeps_all_committed_inventories_readable(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="confidence-rounding", requested_count=3)
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                sequence,
                SourceFrameRef("asset", "revision", source_frame_ordinal=sequence),
                "track_observation",
                {"track_id": "track-1", "state": "tracked", "confidence": 0.8},
            )
            for sequence in range(3)
        ),
        visited_count=3,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    query = store.query_service()
    summaries = (
        *query.query_track_inventory("confidence-rounding"),
        *query.query_output_channel_page("confidence-rounding").items,
        *query.query_entity_inventory_page("confidence-rounding").items,
    )
    assert len(summaries) == 3
    for summary in summaries:
        assert summary.confidence_count == 3
        assert summary.minimum_confidence == summary.mean_confidence == summary.maximum_confidence == 0.8


def test_track_inventory_query_rejects_corrupted_index_values(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="tracking-run", requested_count=1)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                "track_observation",
                {"track_id": "track-1", "state": "tracked"},
            ),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    index_path = (
        tmp_path
        / "runs"
        / "tracking-run"
        / "indexes"
        / "track_inventory.json"
    )
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    payload["tracks"][0]["observation_count"] = -1
    index_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(TemporalRunStoreError, match="Invalid track inventory"):
        store.query_service().query_track_inventory("tracking-run")


def test_track_inventory_v1_remains_readable_without_lifecycle(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="legacy-inventory", requested_count=1)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                "track_observation",
                {"track_id": "track-1", "state": "tracked"},
            ),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    index_path = (
        tmp_path
        / "runs"
        / "legacy-inventory"
        / "indexes"
        / "track_inventory.json"
    )
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    payload["schema_version"] = 1
    payload["tracks"][0].pop("state_spans")
    payload["tracks"][0].pop("lifecycle_truncated")
    index_path.write_text(json.dumps(payload), encoding="utf-8")
    commit_path = (
        tmp_path
        / "runs"
        / "legacy-inventory"
        / "commit.json"
    )
    commit = json.loads(commit_path.read_text(encoding="utf-8"))
    commit["indexes"]["track_inventory"] = 1
    commit_path.write_text(json.dumps(commit), encoding="utf-8")

    inventory = store.query_service().query_track_inventory(
        "legacy-inventory"
    )

    assert inventory[0].state_spans == ()
    assert inventory[0].lifecycle_truncated is True


def test_track_inventory_rejects_overlapping_lifecycle_spans(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="bad-lifecycle", requested_count=2)
    writer.start()
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer.append_observations(
        (
            TemporalObservation(
                0,
                ref,
                "track_observation",
                {"track_id": "track-1", "state": "tracked"},
            ),
            TemporalObservation(
                1,
                ref,
                "track_observation",
                {"track_id": "track-1", "state": "lost"},
            ),
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    index_path = (
        tmp_path
        / "runs"
        / "bad-lifecycle"
        / "indexes"
        / "track_inventory.json"
    )
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    payload["tracks"][0]["state_spans"][1]["first_sequence"] = 0
    index_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(
        TemporalRunStoreError,
        match="Invalid track inventory lifecycle",
    ):
        store.query_service().query_track_inventory("bad-lifecycle")


def test_track_inventory_query_never_falls_back_to_observation_scan(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="legacy-run", requested_count=1)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                "track_observation",
                {"track_id": "track-1", "state": "tracked"},
            ),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "legacy-run"
        / "indexes"
        / "track_inventory.json"
    ).unlink()

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="index is unavailable",
    ):
        store.query_service().query_track_inventory("legacy-run")


def test_track_inventory_is_visible_only_after_terminal_commit(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="running-run", requested_count=1)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                "track_observation",
                {"track_id": "track-1", "state": "tracked"},
            ),
        ),
        visited_count=1,
    )

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="not committed",
    ):
        store.query_service().query_track_inventory("running-run")

    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    assert len(store.query_service().query_track_inventory("running-run")) == 1


def test_non_tracking_run_commits_an_empty_inventory_without_scanning(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="flow-run", requested_count=1)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                SourceFrameRef("asset", "revision", source_frame_ordinal=0),
                "optical_flow",
                {"mean_magnitude": 1.0},
            ),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    assert store.query_service().query_track_inventory("flow-run") == ()


def test_result_catalog_pages_outputs_entities_and_quality_issues_without_chunks(
    tmp_path,
):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="catalog-run", requested_count=4)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                ref,
                "metric",
                {"confidence": 0.5},
            ),
            TemporalObservation(
                1,
                ref,
                "track_observation",
                {
                    "track_id": "track-b",
                    "state": "tracked",
                    "confidence": 0.9,
                },
            ),
            TemporalObservation(
                2,
                ref,
                "track_observation",
                {
                    "track_id": "track-a",
                    "state": "lost",
                    "confidence": 0.1,
                },
                empty=True,
            ),
            TemporalObservation(
                3,
                ref,
                "vector",
                {"entity_id": "pose-1"},
            ),
        ),
        visited_count=4,
    )
    writer.finish(
        StoredRunStatus.PARTIAL,
        (
            TemporalRunIssue(
                "low_confidence",
                "below threshold",
                2,
                severity="warning",
                evidence_ref="evidence:low-confidence",
            ),
            TemporalRunIssue(
                "low_confidence",
                "below threshold",
                3,
                severity="warning",
                evidence_ref="evidence:low-confidence",
            ),
            TemporalRunIssue(
                "run_partial",
                "run did not complete",
                severity="error",
            ),
        ),
    )
    writer.close()
    for chunk in (tmp_path / "runs" / "catalog-run" / "chunks").glob(
        "observations_*.jsonl"
    ):
        chunk.unlink()

    query = store.query_service()
    first_outputs = query.query_output_channel_page(
        "catalog-run",
        limit=1,
    )
    assert first_outputs.total_count == 3
    assert [item.output_kind for item in first_outputs.items] == ["metric"]
    assert first_outputs.next_cursor
    second_outputs = query.query_output_channel_page(
        "catalog-run",
        cursor=first_outputs.next_cursor,
        limit=2,
    )
    assert [item.output_kind for item in second_outputs.items] == [
        "track_observation",
        "vector",
    ]
    assert second_outputs.next_cursor == ""
    track_output = second_outputs.items[0]
    assert track_output.observation_count == 2
    assert track_output.empty_count == 1
    assert track_output.entity_count == 2
    assert track_output.mean_confidence == pytest.approx(0.5)

    entity_page = query.query_entity_inventory_page(
        "catalog-run",
        limit=10,
    )
    assert [item.entity_id for item in entity_page.items] == [
        "track-a",
        "track-b",
        "pose-1",
    ]
    assert entity_page.items[0].last_state == "lost"

    issue_page = query.query_issue_inventory_page(
        "catalog-run",
        limit=10,
    )
    assert [item.code for item in issue_page.items] == [
        "run_partial",
        "low_confidence",
    ]
    assert issue_page.items[0].severity == "error"
    assert issue_page.items[0].unscoped_count == 1
    assert issue_page.items[1].severity == "warning"
    assert issue_page.items[1].occurrence_count == 2
    assert issue_page.items[1].first_sequence == 2
    assert issue_page.items[1].last_sequence == 3
    assert issue_page.items[1].evidence_ref == "evidence:low-confidence"

    warning_page = query.query_issue_inventory_page(
        "catalog-run",
        severity="warning",
        limit=10,
    )
    assert [item.code for item in warning_page.items] == ["low_confidence"]
    assert warning_page.total_count == 1

    with pytest.raises(
        TemporalRunStoreError,
        match="Invalid result catalog cursor",
    ):
        query.query_issue_inventory_page(
            "catalog-run",
            cursor=first_outputs.next_cursor,
            limit=1,
        )


def test_result_catalog_preserves_event_type_in_existing_entity_section(
    tmp_path,
):
    store = TemporalRunStoreService(tmp_path)
    owner = next(
        item
        for item in build_temporal_provider_registry(AppMode.GENERAL).descriptors()
        if item.method_id == "detect_activity_events"
    )
    writer = store.create_writer(
        run_id="event-catalog",
        processor_id="activity",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=2,
        provenance={"output_schemas": [owner.output_schemas[0].to_dict()]},
    )
    ref = SourceFrameRef(
        "asset",
        "revision",
        source_frame_ordinal=0,
    )
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                ref,
                "temporal_event",
                {
                    "event_id": "activity_1",
                    "event_type": "activity",
                    "state": "begin",
                },
            ),
            TemporalObservation(
                1,
                ref,
                "temporal_event",
                {
                    "event_id": "activity_1",
                    "event_type": "activity",
                    "state": "end",
                },
            ),
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    page = store.query_service().query_entity_inventory_page(
        "event-catalog",
        limit=10,
    )

    assert page.total_count == 1
    assert page.items[0].entity_id == "activity_1"
    assert page.items[0].entity_type == "activity"
    assert (page.items[0].first_sequence, page.items[0].last_sequence) == (
        0,
        1,
    )


def test_result_catalog_v1_entity_cursor_remains_readable(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    owner = next(
        item
        for item in build_temporal_provider_registry(AppMode.GENERAL).descriptors()
        if item.method_id == "detect_activity_events"
    )
    writer = store.create_writer(
        run_id="catalog-v1",
        processor_id="activity",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=2,
        provenance={"output_schemas": [owner.output_schemas[0].to_dict()]},
    )
    ref = SourceFrameRef(
        "asset",
        "revision",
        source_frame_ordinal=0,
    )
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                sequence,
                ref,
                "temporal_event",
                {
                    "event_id": event_id,
                    "event_type": "activity",
                    "state": "begin",
                },
            )
            for sequence, event_id in enumerate(("activity_1", "activity_2"))
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    run_dir = tmp_path / "runs" / "catalog-v1"
    catalog_path = run_dir / "indexes" / "result_catalog.jsonl"
    records = [
        json.loads(line)
        for line in catalog_path.read_text(encoding="utf-8").splitlines()
    ]
    for record in records:
        if record["record_type"] == "entity":
            record.pop("entity_type", None)
    lines = [
        json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
        for record in records
    ]
    sections = {}
    byte_offset = 0
    encoded = []
    for section, record_type in (
        ("outputs", "output"),
        ("entities", "entity"),
        ("issues", "issue"),
    ):
        section_start = byte_offset
        section_lines = [
            line
            for line, record in zip(lines, records)
            if record["record_type"] == record_type
        ]
        encoded.extend(section_lines)
        byte_offset += sum(
            len(line.encode("utf-8")) for line in section_lines
        )
        sections[section] = {
            "byte_offset": section_start,
            "end_offset": byte_offset,
            "count": len(section_lines),
        }
    catalog_path.write_bytes("".join(encoded).encode("utf-8"))
    manifest_path = run_dir / "indexes" / "result_catalog.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(
        {
            "schema_version": 1,
            "byte_size": byte_offset,
            "sections": sections,
            "issue_partitions": {},
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False),
        encoding="utf-8",
    )
    commit_path = run_dir / "commit.json"
    commit = json.loads(commit_path.read_text(encoding="utf-8"))
    commit["indexes"]["result_catalog"] = 1
    commit_path.write_text(
        json.dumps(commit, ensure_ascii=False),
        encoding="utf-8",
    )

    query = store.query_service()
    first = query.query_entity_inventory_page("catalog-v1", limit=1)
    second = query.query_entity_inventory_page(
        "catalog-v1",
        cursor=first.next_cursor,
        limit=1,
    )

    assert first.items[0].entity_type == ""
    assert second.items[0].entity_type == ""
    assert first.next_cursor
    assert second.next_cursor == ""


def test_result_catalog_is_terminal_gated_and_rejects_truncated_data(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, run_id="catalog-gate", requested_count=1)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="not committed",
    ):
        store.query_service().query_output_channel_page("catalog-gate")

    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    catalog_path = (
        tmp_path
        / "runs"
        / "catalog-gate"
        / "indexes"
        / "result_catalog.jsonl"
    )
    catalog_path.write_bytes(catalog_path.read_bytes()[:-1])

    with pytest.raises(
        TemporalRunStoreError,
        match="data is incomplete",
    ):
        store.query_service().query_output_channel_page("catalog-gate")


def test_writer_rejects_invalid_transition_and_second_writer(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store)
    with pytest.raises(TemporalRunStoreError, match="not writable"):
        writer.append_observations((), visited_count=0)
    with pytest.raises(TemporalRunStoreError, match="conflict"):
        store.create_writer(
            run_id="run_test",
            processor_id="processor",
            input_snapshot_id="snapshot",
            input_snapshot_hash="input_hash",
            config_hash="config_hash",
            requested_count=1,
        )
    writer.close()


def test_snapshot_creation_fails_and_cleans_up_on_strict_readback_mismatch(
    tmp_path, monkeypatch
):
    import screen_selector.cv.result_store.temporal_store as module

    original = module._read_json

    def corrupt_config(path):
        payload = original(path)
        if path.name == "config_snapshot.json":
            payload["params"] = {"tampered": True}
        return payload

    monkeypatch.setattr(module, "_read_json", corrupt_config)
    store = TemporalRunStoreService(tmp_path)
    with pytest.raises(TemporalRunStoreError, match="read-back mismatch"):
        store.create_writer(
            run_id="readback", processor_id="processor",
            input_snapshot_id="snapshot", input_snapshot_hash="input",
            config_hash="config", requested_count=1,
            config_snapshot={"params": {"threshold": 2}},
        )
    assert not (tmp_path / "runs" / "readback").exists()


def test_coverage_does_not_advance_when_chunk_commit_fails(tmp_path, monkeypatch):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store)
    writer.start()
    import screen_selector.cv.result_store.temporal_store as module

    original = module._write_text_atomic

    def fail_chunk(path, text):
        if "observations_" in path.name:
            raise OSError("disk full")
        return original(path, text)

    monkeypatch.setattr(module, "_write_text_atomic", fail_chunk)
    with pytest.raises(OSError, match="disk full"):
        writer.append_observations((_observation(0),), visited_count=1)

    assert writer.record.coverage.visited_count == 0
    assert writer.record.next_chunk_sequence == 0
    writer.close()


def test_startup_recovery_marks_committed_run_partial(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store)
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.close()

    recovered = TemporalRunStoreService(tmp_path).recover_interrupted_runs()

    assert recovered == ("run_test",)
    record = store.query_service().get_run("run_test")
    assert record.status is StoredRunStatus.PARTIAL
    assert record.issues[-1]["code"] == "run_recovered_after_crash"


def test_manifest_indexes_run_once_and_is_not_rewritten_per_chunk(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store)
    manifest = tmp_path / "temporal_run_manifest.json"
    before = manifest.read_text(encoding="utf-8")
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    assert manifest.read_text(encoding="utf-8") == before
    assert json.loads(before)["run_refs"] == [
        {"run_id": "run_test", "record": "runs/run_test/run_record.json"}
    ]


def test_query_projects_observations_to_frozen_timeline_revision(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="run_projection",
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=1,
        input_snapshot={
            "snapshot_id": "snapshot",
            "timeline_id": "timeline_a",
            "timeline_revision": 4,
            "entries": [
                {
                    "sequence_number": 0,
                    "source_frame_ref": SourceFrameRef(
                        "asset", "revision", source_frame_ordinal=2
                    ).to_dict(),
                    "timeline_placement": {
                        "timeline_id": "timeline_a",
                        "timeline_revision": 4,
                        "clip_id": "clip",
                        "timeline_frame_index": 7,
                    },
                }
            ],
        },
    )
    writer.start()
    writer.append_observations((_observation(0),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    projection = store.query_service().project_to_timeline(
        "run_projection",
        timeline_id="timeline_a",
        timeline_revision=4,
        start_frame=0,
        end_frame=10,
    )

    assert len(projection) == 1
    assert projection[0].timeline_frame_index == 7
    assert projection[0].observations[0].payload["value"] == 0
    with pytest.raises(TemporalRunStoreError, match="revision"):
        store.query_service().project_to_timeline(
            "run_projection",
            timeline_id="timeline_a",
            timeline_revision=5,
            start_frame=0,
            end_frame=10,
        )


def test_frozen_timeline_projection_reads_only_indexed_visible_chunks(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    refs = (
        SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        SourceFrameRef("asset", "revision", source_frame_ordinal=1),
    )
    writer = store.create_writer(
        run_id="bounded-projection",
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=2,
        input_snapshot={
            "snapshot_id": "snapshot",
            "timeline_id": "timeline",
            "timeline_revision": 2,
            "entries": [
                {
                    "sequence_number": sequence,
                    "source_frame_ref": ref.to_dict(),
                    "timeline_placement": {
                        "timeline_id": "timeline",
                        "timeline_revision": 2,
                        "clip_id": "clip",
                        "timeline_frame_index": frame,
                    },
                }
                for sequence, ref, frame in (
                    (0, refs[0], 5),
                    (1, refs[1], 500),
                )
            ],
        },
    )
    writer.start()
    writer.append_observations(
        (TemporalObservation(0, refs[0], "metric", {"value": 0}),),
        visited_count=1,
    )
    writer.append_observations(
        (TemporalObservation(1, refs[1], "metric", {"value": 1}),),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "bounded-projection"
        / "chunks"
        / "observations_000001.jsonl"
    ).unlink()

    projection = store.query_service().project_to_timeline(
        "bounded-projection",
        timeline_id="timeline",
        timeline_revision=2,
        start_frame=0,
        end_frame=10,
    )

    assert [item.sequence_number for item in projection] == [0]
    assert projection[0].observations[0].payload["value"] == 0


def test_frozen_timeline_projection_fails_closed_without_current_index(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer = store.create_writer(
        run_id="missing-projection-index",
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=1,
        input_snapshot={
            "timeline_id": "timeline",
            "timeline_revision": 1,
            "entries": [
                {
                    "sequence_number": 0,
                    "source_frame_ref": ref.to_dict(),
                    "timeline_placement": {
                        "timeline_id": "timeline",
                        "timeline_revision": 1,
                        "clip_id": "clip",
                        "timeline_frame_index": 0,
                    },
                }
            ],
        },
    )
    writer.start()
    writer.append_observations(
        (TemporalObservation(0, ref, "metric", {"value": 0}),),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "missing-projection-index"
        / "indexes"
        / "frame_index.json"
    ).unlink()

    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="Frame location index is unavailable",
    ):
        store.query_service().project_to_timeline(
            "missing-projection-index",
            timeline_id="timeline",
            timeline_revision=1,
            start_frame=0,
            end_frame=0,
        )


def test_interactive_projection_rejects_legacy_full_scan_fallback(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer = store.create_writer(
        run_id="legacy-projection",
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=1,
        input_snapshot={
            "timeline_id": "timeline",
            "timeline_revision": 1,
            "entries": [
                {
                    "sequence_number": 0,
                    "source_frame_ref": ref.to_dict(),
                    "timeline_placement": {
                        "timeline_id": "timeline",
                        "timeline_revision": 1,
                        "clip_id": "clip",
                        "timeline_frame_index": 0,
                    },
                }
            ],
        },
    )
    writer.start()
    writer.append_observations(
        (TemporalObservation(0, ref, "metric", {"value": 1}),),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    commit_path = tmp_path / "runs" / "legacy-projection" / "commit.json"
    commit = json.loads(commit_path.read_text(encoding="utf-8"))
    commit.pop("indexes")
    commit_path.write_text(
        json.dumps(commit),
        encoding="utf-8",
    )

    fallback = store.query_service().project_to_timeline(
        "legacy-projection",
        timeline_id="timeline",
        timeline_revision=1,
        start_frame=0,
        end_frame=0,
    )
    assert fallback[0].observations[0].payload["value"] == 1
    with pytest.raises(
        TemporalRunIndexUnavailableError,
        match="Indexed Timeline projection is unavailable",
    ):
        store.query_service().project_to_timeline(
            "legacy-projection",
            timeline_id="timeline",
            timeline_revision=1,
            start_frame=0,
            end_frame=0,
            require_indexed=True,
        )


def test_parameter_revision_stale_lifecycle_and_config_restore(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="run_params",
        processor_id="motion",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input_hash",
        config_hash="config_hash",
        requested_count=1,
        parameter_revision=3,
        config_snapshot={
            "processor_id": "motion",
            "params": {"threshold": 12},
            "parameter_revision": 3,
        },
        provenance={"implementation_id": "native"},
    )
    writer.start()
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    stale = store.mark_stale("run_params", "parameters_changed")
    query = store.query_service()

    assert stale.stale is True
    assert stale.stale_reason == "parameters_changed"
    assert query.get_run("run_params").parameter_revision == 3
    assert query.get_run_config("run_params")["params"] == {"threshold": 12}
    assert query.get_run_provenance("run_params")["implementation_id"] == "native"
    assert query.get_run_input_snapshot("run_params") == {}
    assert [item.run_id for item in query.list_runs()] == ["run_params"]


@pytest.mark.parametrize(
    ("issue_code", "expected"),
    (
        ("decode_failed", FrameQueryStatus.GAP),
        ("input_ended_early", FrameQueryStatus.GAP),
        ("input_snapshot_mismatch", FrameQueryStatus.ERROR),
        ("method_execution_failed", FrameQueryStatus.ERROR),
    ),
)
def test_query_distinguishes_gap_error_and_unvisited_by_snapshot_sequence(tmp_path, issue_code, expected):
    ref0 = SourceFrameRef("asset", "revision", source_frame_ordinal=100)
    ref1 = SourceFrameRef("asset", "revision", source_frame_ordinal=200)
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="states", processor_id="processor", input_snapshot_id="snapshot",
        input_snapshot_hash="input", config_hash="config", requested_count=2,
        input_snapshot={
            "entries": [
                {"sequence_number": 0, "source_frame_ref": ref0.to_dict()},
                {"sequence_number": 1, "source_frame_ref": ref1.to_dict()},
            ]
        },
    )
    writer.start()
    writer.checkpoint_counts(visited_count=1, gap_count=1, failed_count=int(expected is FrameQueryStatus.ERROR))
    writer.finish(StoredRunStatus.PARTIAL, (TemporalRunIssue(issue_code, "problem", 0),))
    writer.close()

    query = store.query_service()
    problem = query.query_frame_state("states", ref0)
    unvisited = query.query_frame_state("states", ref1)

    assert problem.status is expected
    assert problem.issue_codes == (issue_code,)
    assert unvisited.status is FrameQueryStatus.UNVISITED


def test_coverage_counts_frames_not_dense_observation_payloads(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    writer = _writer(store, requested_count=1)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(0, ref, "metric", {"value": 1}),
            TemporalObservation(0, ref, "regions", {"items": [1]}),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()

    coverage = store.query_service().get_run("run_test").coverage
    assert coverage.succeeded_count == 1
    assert coverage.empty_count == 0


def test_source_bound_evidence_reprojects_after_reorder_and_becomes_unplaced_after_trim(tmp_path):
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=2)
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="reproject", processor_id="processor", input_snapshot_id="snapshot",
        input_snapshot_hash="input", config_hash="config", requested_count=1,
        input_snapshot={"entries": [{"sequence_number": 0, "source_frame_ref": ref.to_dict()}]},
    )
    writer.start()
    writer.append_observations((TemporalObservation(0, ref, "metric", {"value": 1}),), visited_count=1)
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    moved = TimelineMappingService(
        timeline_id="timeline", timeline_revision=7,
        clips=({
            "clip_id": "clip", "asset_id": "asset", "asset_revision_id": "revision",
            "start_frame": 10, "end_frame": 14, "source_start_frame": 0, "frame_count": 5,
        },),
    )
    trimmed = TimelineMappingService(timeline_id="timeline", timeline_revision=8, clips=())

    projection = store.query_service().reproject_to_timeline(
        "reproject", mapping_service=moved, start_frame=0, end_frame=20
    )
    unplaced = store.query_service().reproject_to_timeline(
        "reproject", mapping_service=trimmed, start_frame=0, end_frame=20
    )

    assert projection[0].timeline_frame_index == 12
    assert projection[0].observations[0].source_frame_ref == ref
    assert unplaced == ()


def test_reprojection_reads_only_indexed_sequences_visible_after_edit(tmp_path):
    refs = (
        SourceFrameRef("asset", "revision", source_frame_ordinal=0),
        SourceFrameRef("asset", "revision", source_frame_ordinal=1),
    )
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="bounded-reprojection",
        processor_id="processor",
        input_snapshot_id="snapshot",
        input_snapshot_hash="input",
        config_hash="config",
        requested_count=2,
        input_snapshot={
            "entries": [
                {
                    "sequence_number": sequence,
                    "source_frame_ref": ref.to_dict(),
                }
                for sequence, ref in enumerate(refs)
            ]
        },
    )
    writer.start()
    writer.append_observations(
        (TemporalObservation(0, refs[0], "metric", {"value": 0}),),
        visited_count=1,
    )
    writer.append_observations(
        (TemporalObservation(1, refs[1], "metric", {"value": 1}),),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    (
        tmp_path
        / "runs"
        / "bounded-reprojection"
        / "chunks"
        / "observations_000001.jsonl"
    ).unlink()
    mapping = TimelineMappingService(
        timeline_id="timeline",
        timeline_revision=3,
        clips=(
            {
                "clip_id": "clip",
                "asset_id": "asset",
                "asset_revision_id": "revision",
                "start_frame": 10,
                "end_frame": 11,
                "source_start_frame": 0,
                "frame_count": 2,
            },
        ),
    )

    projection = store.query_service().reproject_to_timeline(
        "bounded-reprojection",
        mapping_service=mapping,
        start_frame=10,
        end_frame=10,
    )

    assert [item.timeline_frame_index for item in projection] == [10]
    assert projection[0].observations[0].payload["value"] == 0


def test_visible_range_summary_downsamples_and_preserves_metric_spike(tmp_path):
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(100)
    )
    store = TemporalRunStoreService(tmp_path)
    writer = store.create_writer(
        run_id="summary", processor_id="motion", input_snapshot_id="snapshot",
        input_snapshot_hash="input", config_hash="config", requested_count=100,
        input_snapshot={
            "entries": [
                {"sequence_number": index, "source_frame_ref": ref.to_dict()}
                for index, ref in enumerate(refs)
            ]
        },
    )
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                index, ref, "motion_regions",
                {"motion_ratio": 1.0 if index == 55 else index / 1000.0},
            )
            for index, ref in enumerate(refs)
        ),
        visited_count=100,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    mapping = TimelineMappingService(
        timeline_id="timeline", timeline_revision=1,
        clips=({
            "clip_id": "clip", "asset_id": "asset", "asset_revision_id": "revision",
            "start_frame": 0, "end_frame": 99, "source_start_frame": 0,
            "frame_count": 100,
        },),
    )

    summary = store.query_service().reproject_to_timeline(
        "summary", mapping_service=mapping, start_frame=0, end_frame=99,
        max_points=10,
    )

    assert len(summary) == 10
    assert any(item.timeline_frame_index == 55 for item in summary)
