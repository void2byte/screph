from __future__ import annotations

from types import SimpleNamespace

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal import TemporalObservation
from screen_selector.cv.timeline.tracks.builtin.temporal_run_tracks import (
    AcceptedTemporalMarkupTrack,
    MotionMetricTrack,
    ObjectTrackTimelineTrack,
    TemporalEventTrack,
    TemporalCoverageTrack,
    SceneBoundaryTrack,
)
from screen_selector.selector.application.temporal_markup_service import TemporalMarkupService
from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
from screen_selector.cv.timeline.tracks.models import TimelineTrackContext


def _context():
    return TimelineTrackContext(10, 30.0, 3, 100, 0, 9, 1.0)


def test_temporal_tracks_render_query_backed_coverage_and_motion(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=3)
    writer = store.create_writer(
        run_id="run",
        processor_id="motion",
        input_snapshot_id="snapshot",
        input_snapshot_hash="hash",
        config_hash="config",
        requested_count=1,
        input_snapshot={
            "timeline_id": "timeline",
            "timeline_revision": 2,
            "entries": [
                {
                    "sequence_number": 0,
                    "source_frame_ref": ref.to_dict(),
                    "timeline_placement": {"timeline_frame_index": 3},
                }
            ],
        },
    )
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                ref,
                "motion_regions",
                {"motion_ratio": 0.25, "regions": [{"bbox": [1, 2, 3, 4]}]},
            ),
        ),
        visited_count=1,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    panel = SimpleNamespace(
        temporal_run_query_service=store.query_service(),
        active_temporal_run_id="run",
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(
                timeline_mapping_service=lambda: SimpleNamespace(
                    project_source_ref=lambda candidate: (
                        TimelinePlacement("timeline", 2, "clip", 3, candidate),
                    )
                )
            )
        ),
    )
    source = SimpleNamespace(timeline_metrics_source=panel)

    coverage = TemporalCoverageTrack(source).build_slice(_context())
    motion = MotionMetricTrack(source).build_slice(_context())

    assert coverage.items[0].start_frame == 3
    assert coverage.items[0].metadata["run_id"] == "run"
    assert motion.items[0].label == "25%"
    assert "25.0%" in motion.items[0].tooltip
    assert motion.items[0].anchor_frame == 3


def test_temporal_tracks_show_not_analyzed_without_active_run():
    source = SimpleNamespace(timeline_metrics_source=SimpleNamespace())

    coverage = TemporalCoverageTrack(source).build_slice(_context())
    motion = MotionMetricTrack(source).build_slice(_context())

    assert coverage.items == ()
    assert "анализ" in coverage.summary.lower()
    assert motion.items == ()


def test_event_track_consumes_temporal_owner_typed_projection(tmp_path):
    owner = next(
        item
        for item in build_temporal_provider_registry(AppMode.GENERAL).descriptors()
        if item.method_id == "detect_activity_events"
    )
    store = TemporalRunStoreService(tmp_path)
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(4)
    )
    writer = store.create_writer(
        run_id="events",
        processor_id="activity",
        input_snapshot_id="snapshot",
        input_snapshot_hash="hash",
        config_hash="config",
        requested_count=4,
        input_snapshot={
            "timeline_id": "timeline",
            "timeline_revision": 2,
            "entries": [
                {
                    "sequence_number": index,
                    "source_frame_ref": ref.to_dict(),
                    "timeline_placement": {
                        "timeline_frame_index": index,
                    },
                }
                for index, ref in enumerate(refs)
            ],
        },
        provenance={"output_schemas": [owner.output_schemas[0].to_dict()]},
    )
    writer.start()
    writer.append_observations(
        tuple(
            TemporalObservation(
                index,
                ref,
                "temporal_event",
                {
                    "event_id": "activity_1",
                    "event_type": "activity",
                    "state": state,
                    "activity_ratio": 0.5,
                },
                empty=state == "inactive",
            )
            for index, (ref, state) in enumerate(
                zip(refs, ("inactive", "begin", "active", "end"))
            )
        ),
        visited_count=4,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    mapping = SimpleNamespace(
        project_source_ref=lambda ref: (
            TimelinePlacement(
                "timeline",
                2,
                "clip",
                int(ref.source_frame_ordinal),
                ref,
            ),
        )
    )
    panel = SimpleNamespace(
        temporal_run_query_service=store.query_service(),
        active_temporal_run_id="events",
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(
                timeline_mapping_service=lambda: mapping
            )
        ),
    )

    event_slice = TemporalEventTrack(
        SimpleNamespace(timeline_metrics_source=panel)
    ).build_slice(_context())

    assert len(event_slice.items) == 1
    item = event_slice.items[0]
    assert (item.start_frame, item.end_frame, item.label) == (
        1,
        3,
        "activity",
    )
    assert item.anchor_frame == 1
    assert item.metadata == {
        "event_id": "activity_1",
        "event_type": "activity",
        "terminal_state": "end",
        "observation_count": 3,
        "clipped_before": False,
        "clipped_after": False,
    }
    assert event_slice.summary == "Событий: 1"


def test_event_track_does_not_fallback_to_raw_projection():
    calls = {"raw": 0}

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("typed event schema unavailable")

    def raw_projection(*_args, **_kwargs):
        calls["raw"] += 1
        return ()

    query = SimpleNamespace(
        project_event_intervals=unavailable,
        reproject_to_timeline=raw_projection,
    )
    panel = SimpleNamespace(
        temporal_run_query_service=query,
        active_temporal_run_id="events",
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(
                timeline_mapping_service=lambda: SimpleNamespace()
            )
        ),
    )

    event_slice = TemporalEventTrack(
        SimpleNamespace(timeline_metrics_source=panel)
    ).build_slice(_context())

    assert event_slice.items == ()
    assert event_slice.summary == "typed event schema unavailable"
    assert calls["raw"] == 0


def test_temporal_timeline_projection_requires_indexed_read_path():
    calls = {}
    query = SimpleNamespace(
        reproject_to_timeline=lambda *args, **kwargs: (
            calls.update(kwargs) or ()
        ),
    )
    panel = SimpleNamespace(
        temporal_run_query_service=query,
        active_temporal_run_id="run",
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(
                timeline_mapping_service=lambda: SimpleNamespace()
            )
        ),
    )

    MotionMetricTrack(
        SimpleNamespace(timeline_metrics_source=panel)
    ).build_slice(_context())

    assert calls["require_indexed"] is True


def test_accepted_temporal_markup_has_clickable_source_bound_items(tmp_path):
    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=4)
    TemporalMarkupService(project).apply_track(
        TemporalTrack(
            "vehicle", "Vehicle",
            (TemporalTrackObservation(ref, (1, 2, 3, 4), keyframe=True, source="manual", protected=True),),
        ),
        expected_revision=0,
    )
    mapping = SimpleNamespace(
        project_source_ref=lambda candidate: (
            TimelinePlacement("timeline", 2, "clip", 6, candidate),
        )
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            canvas_controller=SimpleNamespace(current_project_file_path=str(project)),
            temporal_markup_service_provider=lambda: TemporalMarkupService(project),
        ),
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(timeline_mapping_service=lambda: mapping)
        ),
    )

    track_slice = AcceptedTemporalMarkupTrack(
        SimpleNamespace(timeline_metrics_source=panel)
    ).build_slice(_context())

    assert track_slice.items[0].anchor_frame == 6
    assert track_slice.items[0].metadata["track_id"] == "vehicle"
    assert "merge" in track_slice.items[0].edit_capabilities


def test_object_track_provider_builds_filterable_virtualized_identity_rows(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    refs = tuple(
        SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        for index in range(2)
    )
    writer = store.create_writer(
        run_id="mot", processor_id="association", input_snapshot_id="snapshot",
        input_snapshot_hash="hash", config_hash="config", requested_count=2,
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
                index, ref, "track_observation",
                {"track_id": track_id, "state": "tracked", "bbox": [1, 2, 3, 4]},
            )
            for index, (ref, track_id) in enumerate(zip(refs, ("car", "person")))
        ),
        visited_count=2,
    )
    writer.finish(StoredRunStatus.COMPLETED)
    writer.close()
    mapping = SimpleNamespace(
        project_source_ref=lambda ref: (
            TimelinePlacement("timeline", 1, "clip", int(ref.source_frame_ordinal), ref),
        )
    )
    panel = SimpleNamespace(
        temporal_run_query_service=store.query_service(), active_temporal_run_id="mot",
        temporal_track_filter_text="car", selected_temporal_track_id="car",
        _capture_model=SimpleNamespace(
            frame_manager=SimpleNamespace(timeline_mapping_service=lambda: mapping)
        ),
    )

    rows = ObjectTrackTimelineTrack(
        SimpleNamespace(timeline_metrics_source=panel)
    ).build_slices(_context())

    assert [row.descriptor.track_id for row in rows] == ["builtin.temporal_objects:car"]
    assert rows[0].items[0].anchor_frame == 0
