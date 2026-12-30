from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelineMappingService,
    TimelinePlacement,
)
from screen_selector.cv.result_store import temporal_store
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreError,
    TemporalRunStoreService,
    TemporalTrackBox,
)
from screen_selector.cv.temporal import TemporalObservation, TemporalProjectBinding
from screen_selector.cv.temporal.overlay_projection import (
    TemporalOverlayProjectionService,
)
from screen_selector.cv.temporal.project_query import (
    ProjectBoundTemporalRunQueryService,
    TemporalProjectScopeError,
)


def _frame_query(query_frame):
    return SimpleNamespace(query_frame=query_frame, query_track_boxes=lambda _run: ())


def test_motion_overlay_projects_query_regions_for_playhead():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=4)
    placement = TimelinePlacement("timeline", 2, "clip", 7, ref)
    mapping = SimpleNamespace(resolve_placement=lambda frame: placement)
    query = _frame_query(
        query_frame=lambda run_id, source_ref: (
            TemporalObservation(
                0,
                ref,
                "motion_regions",
                {
                    "regions": [
                        {"bbox": [10, 20, 30, 40], "confidence": 0.8},
                        {"bbox": [0, 0, 0, 5], "confidence": 1.0},
                    ]
                },
            ),
        )
    )
    service = TemporalOverlayProjectionService(query, lambda: mapping)

    overlay = service.motion_overlay("run", 7)

    assert overlay["timeline_frame_index"] == 7
    assert overlay["regions"] == [
        {
            "x": 10.0, "y": 20.0, "width": 30.0, "height": 40.0,
            "confidence": 0.8, "track_id": "", "kind": "motion",
            "state": "", "keyframe": False, "label": "motion",
            "temporal_node_id": "", "outline": [],
        }
    ]


def test_track_overlay_keeps_stable_track_id_for_canvas_selection():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=1)
    placement = TimelinePlacement("timeline", 1, "clip", 2, ref)
    query = _frame_query(query_frame=lambda *_args: (
        TemporalObservation(
            0, ref, "track_observation",
            {"track_id": "track_7", "state": "tracked", "bbox": [1, 2, 3, 4], "confidence": 0.9},
        ),
    ))
    service = TemporalOverlayProjectionService(
        query, lambda: SimpleNamespace(resolve_placement=lambda _frame: placement)
    )

    overlay = service.motion_overlay("run", 2)

    assert overlay["regions"][0]["track_id"] == "track_7"


def test_track_overlay_projects_trajectory_and_neighbor_ghosts():
    refs = [SourceFrameRef("asset", "revision", source_frame_ordinal=index) for index in range(3)]
    placements = {
        ref: (TimelinePlacement("timeline", 1, "clip", index, ref),)
        for index, ref in enumerate(refs)
    }
    observations = tuple(
        TemporalObservation(
            index, ref, "track_observation",
            {"track_id": "track", "state": "tracked", "bbox": [index, 2, 4, 6]},
        )
        for index, ref in enumerate(refs)
    )
    query = SimpleNamespace(
        query_frame=lambda _run, ref: tuple(item for item in observations if item.source_frame_ref == ref),
        query_track_boxes=lambda _run: tuple(
            TemporalTrackBox("track", ref, (index, 2, 4, 6))
            for index, ref in enumerate(refs)
        ),
    )
    mapping = SimpleNamespace(
        resolve_placement=lambda frame: placements[refs[frame]][0],
        project_source_ref=lambda ref: placements[ref],
    )

    overlay = TemporalOverlayProjectionService(query, lambda: mapping).motion_overlay(
        "run", 1, trail_length=5
    )

    assert overlay["trajectories"][0]["points"] == [[2.0, 5.0], [3.0, 5.0]]
    assert {item["relation"] for item in overlay["ghosts"]} == {"previous", "next"}


def test_overlay_projects_detection_flow_and_event_layers():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    placement = TimelinePlacement("timeline", 1, "clip", 0, ref)
    query = _frame_query(
        query_frame=lambda *_args: (
            TemporalObservation(
                0, ref, "detections",
                {"detections": [{"detection_id": "d1", "bbox": [1, 2, 3, 4], "confidence": 0.7}]},
            ),
            TemporalObservation(
                0, ref, "optical_flow_metric",
                {"vectors": [{"x": 4, "y": 5, "dx": 2, "dy": 1}], "temporal_node_id": "flow"},
            ),
            TemporalObservation(
                0, ref, "temporal_event", {"event_id": "activity", "state": "active"},
            ),
        )
    )
    service = TemporalOverlayProjectionService(
        query, lambda: SimpleNamespace(resolve_placement=lambda _frame: placement)
    )

    overlay = service.motion_overlay("run", 0)

    assert overlay["regions"][0]["kind"] == "detection"
    assert overlay["regions"][0]["track_id"] == "d1"
    assert overlay["vectors"][0]["temporal_node_id"] == "flow"
    assert overlay["badges"] == [{"kind": "event", "label": "activity", "state": "active"}]


def test_overlay_projects_stabilization_crop_tracks_and_invalid_badge():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    placement = TimelinePlacement("timeline", 1, "clip", 0, ref)
    valid = TemporalObservation(
        0, ref, "uav_stabilization_transform",
        {
            "state": "valid",
            "valid_rect": {"x": 3, "y": 4, "width": 80, "height": 50},
            "tracks": {
                "sample": [
                    {
                        "track_id": 7, "target": [20, 30],
                        "lk_accepted": True, "ransac_inlier": True,
                    }
                ]
            },
        },
    )
    query = _frame_query(query_frame=lambda *_args: (valid,))
    service = TemporalOverlayProjectionService(
        query, lambda: SimpleNamespace(resolve_placement=lambda _frame: placement)
    )

    overlay = service.motion_overlay("run", 0)

    assert {item["kind"] for item in overlay["regions"]} == {
        "stabilization_crop", "stabilization_track"
    }
    assert next(
        item for item in overlay["regions"] if item["kind"] == "stabilization_crop"
    )["label"] == "stabilization valid crop"

    invalid = TemporalObservation(
        0, ref, "uav_stabilization_transform",
        {
            "state": "invalid", "valid_rect": None, "tracks": {"sample": []},
            "issue": {"code": "insufficient_tracks"},
        },
        empty=True,
    )
    query.query_frame = lambda *_args: (invalid,)
    rejected = service.motion_overlay("run", 0)
    assert rejected["badges"] == [
        {
            "kind": "stabilization",
            "label": "Not stabilized: insufficient_tracks",
            "state": "invalid",
        }
    ]


def _start_run(store, refs, run_id="run"):
    writer = store.create_writer(
        run_id=run_id, processor_id="processor", input_snapshot_id="input",
        input_snapshot_hash="hash", config_hash="configuration",
        requested_count=len(refs),
        input_snapshot={
            "project_ref": "project", "project_generation": 1,
            "entries": [
                {"sequence_number": i, "source_frame_ref": ref.to_dict()}
                for i, ref in enumerate(refs)
            ],
        },
    )
    writer.start()
    return writer


def _mapping(revision=1, copies=1):
    return TimelineMappingService(
        timeline_id="timeline", timeline_revision=revision,
        clips=[
            dict(
                clip_id=str(i), asset_id="asset", asset_revision_id="revision",
                start_frame=i * 3, end_frame=i * 3 + 2, frame_count=3,
                source_start_frame=0,
            )
            for i in range(copies)
        ],
    )


def _anonymous_track(i, ref):
    return TemporalObservation(
        i, ref, "track_observation",
        {"track_id": "", "state": "tracked", "bbox": [i, 2, 4, 6]},
    )


def test_identical_timeline_and_snapshot_ids_do_not_share_geometry_between_runs(tmp_path):
    store = TemporalRunStoreService(tmp_path)
    refs = [SourceFrameRef("asset", "revision", i) for i in range(3)]
    service = TemporalOverlayProjectionService(store.query_service(), _mapping)
    for run_id, i in (("a", 0), ("b", 2)):
        writer = _start_run(store, refs, run_id)
        try:
            writer.append_observations((_anonymous_track(i, refs[i]),), visited_count=3)
            writer.finish(StoredRunStatus.COMPLETED)
        finally:
            writer.close()
    assert [
        service.motion_overlay(run, 1)["ghosts"][0]["relation"]
        for run in ("a", "b", "a")
    ] == ["previous", "next", "previous"]


def test_completed_overlay_reuses_input_and_skips_tracks_with_project_guard(tmp_path, monkeypatch):
    refs = [SourceFrameRef("asset", "revision", i) for i in range(3)]
    store = TemporalRunStoreService(tmp_path)
    writer = _start_run(store, refs + [refs[0]])
    try:
        for i, ref in enumerate(refs + [refs[0]]):
            row = TemporalObservation(i, ref, "motion_regions", {"regions": [{"bbox": [i, 1, 2, 3]}]})
            writer.append_observations((row,), visited_count=i + 1)
        writer.finish(StoredRunStatus.COMPLETED)
    finally:
        writer.close()
    raw = store.query_service()
    binding = TemporalProjectBinding("project", 1)
    scoped = ProjectBoundTemporalRunQueryService(raw, lambda: binding)
    service = TemporalOverlayProjectionService(scoped, _mapping)
    reads = []
    read_json = temporal_store._read_json

    def count_reads(path):
        if path.name == "input_snapshot.json":
            reads.append(path)
        return read_json(path)

    def reject_scan(*args):
        pytest.fail("Non-tracking run scanned the observation stream")

    monkeypatch.setattr(temporal_store, "_read_json", count_reads)
    monkeypatch.setattr(raw, "query_run_observations", reject_scan)
    monkeypatch.setattr(raw, "_iter_observations", reject_scan)
    for i in range(101):
        overlay = service.motion_overlay("run", i % 3)
        assert [region["x"] for region in overlay["regions"]] == ([0, 3] if i % 3 == 0 else [i % 3])
        assert not overlay["trajectories"] and not overlay["ghosts"]
    assert len(reads) == 1
    for binding in (TemporalProjectBinding("foreign", 1), TemporalProjectBinding("project", 2)):
        with pytest.raises(TemporalProjectScopeError):
            service.motion_overlay("run", 0)
        with pytest.raises(TemporalProjectScopeError):
            scoped.query_track_boxes("run")
    binding = TemporalProjectBinding("project", 1)
    snapshot_path = reads[0]
    snapshot = read_json(snapshot_path)
    snapshot["project_generation"] = 3
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    with pytest.raises(TemporalProjectScopeError):
        service.motion_overlay("run", 0)
    binding = TemporalProjectBinding("project", 3)
    assert service.motion_overlay("run", 0)["regions"]
    catalog = snapshot_path.parent / "indexes" / "result_catalog.jsonl"
    original = catalog.read_bytes()
    catalog.write_bytes(b"")
    with pytest.raises(TemporalRunStoreError):
        service.motion_overlay("run", 0)
    catalog.write_bytes(original)
    assert service.motion_overlay("run", 0)["regions"]
    (snapshot_path.parent / "indexes" / "frame_locations_000000.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(TemporalRunStoreError):
        service.motion_overlay("run", 0)


def test_track_boxes_follow_live_chunks_then_reproject_only_on_edit(tmp_path, monkeypatch):
    refs = [SourceFrameRef("asset", "revision", i) for i in range(3)]
    store = TemporalRunStoreService(tmp_path)
    raw = store.query_service()
    mapping = _mapping()
    service = TemporalOverlayProjectionService(raw, lambda: mapping)
    writer = _start_run(store, refs)
    try:
        writer.append_observations((_anonymous_track(0, refs[0]),), visited_count=1)
        assert not service.motion_overlay("run", 0)["ghosts"]
        writer.append_observations((_anonymous_track(2, refs[2]),), visited_count=3)
        assert service.motion_overlay("run", 0)["ghosts"][0]["frame"] == 2
        writer.finish(StoredRunStatus.COMPLETED)
    finally:
        writer.close()
    assert raw.query_track_inventory("run") == ()
    first = service.motion_overlay("run", 1)
    assert first["trajectories"] == [{"track_id": "track", "points": [[2, 5]]}]
    assert [(g["relation"], g["frame"]) for g in first["ghosts"]] == [("previous", 0), ("next", 2)]
    first["ghosts"][0]["bbox"][0] = 900
    monkeypatch.setattr(raw, "_iter_observations", lambda *_: pytest.fail("Repeated observation scan"))
    monkeypatch.setattr(mapping, "project_source_ref", lambda *_: pytest.fail("Repeated projection"))
    assert service.motion_overlay("run", 1)["ghosts"][0]["bbox"] == [0, 2, 4, 6]
    mapping = _mapping(2, copies=2)
    repeated = service.motion_overlay("run", 3, trail_length=1)
    assert repeated["trajectories"][0]["points"] == [[4, 5], [2, 5]]
    assert [g["frame"] for g in repeated["ghosts"]] == [2, 5]
    mapping = _mapping(3, copies=2)
    project = mapping.project_source_ref

    def edit_during_projection(ref):
        nonlocal mapping
        mapping = _mapping(4)
        return project(ref)

    monkeypatch.setattr(mapping, "project_source_ref", edit_during_projection)
    with pytest.raises(LookupError, match="Timeline changed"):
        service.motion_overlay("run", 2)
    assert [g["frame"] for g in service.motion_overlay("run", 2)["ghosts"]] == [0]
