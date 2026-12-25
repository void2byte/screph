from __future__ import annotations

from types import SimpleNamespace

from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelinePlacement,
)
from screen_selector.cv.temporal import TemporalObservation
from screen_selector.cv.temporal.overlay_projection import (
    TemporalOverlayProjectionService,
)


def test_motion_overlay_projects_query_regions_for_playhead():
    ref = SourceFrameRef("asset", "revision", source_frame_ordinal=4)
    placement = TimelinePlacement("timeline", 2, "clip", 7, ref)
    mapping = SimpleNamespace(resolve_placement=lambda frame: placement)
    query = SimpleNamespace(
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
    query = SimpleNamespace(query_frame=lambda *_args: (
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
        query_run_observations=lambda _run: observations,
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
    query = SimpleNamespace(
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
    query = SimpleNamespace(query_frame=lambda *_args: (valid,))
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
