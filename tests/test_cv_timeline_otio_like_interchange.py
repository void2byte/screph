from screen_selector.cv.timeline.interchange import (
    otio_like_dict_to_selection_manifest,
    selection_manifest_to_otio_like_dict,
    selection_snapshot_to_otio_like_dict,
)
from screen_selector.cv.timeline.selection import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
    selection_manifest_to_dict,
    snapshot_to_dict,
)


def _snapshot() -> TimelineSelectionSnapshot:
    selection_a = TimelineIntervalSelection(
        interval=TimelineInterval(10, 15),
        is_draft=False,
        source="timeline",
        selection_id="sel_a",
        label="Cat",
        tags=("train", "animal"),
        note="first interval",
    )
    selection_b = TimelineIntervalSelection(
        interval=TimelineInterval(21, 24),
        is_draft=False,
        source="timeline",
        selection_id="sel_b",
        label="Dog",
        tags=("val",),
        note="second interval",
    )
    return TimelineSelectionSnapshot(
        selections=(selection_a, selection_b),
        active=selection_b,
    )


def test_selection_manifest_to_otio_like_dict_contains_expected_timeline_and_tracks():
    manifest = selection_manifest_to_dict(
        _snapshot(),
        context={
            "implementation": "advanced",
            "frame_count": 120,
            "frame_rate": 25.0,
            "current_frame": 23,
            "source_type": "screen",
            "source_artifact_ref": "captures/session_1",
        },
    )

    payload = selection_manifest_to_otio_like_dict(manifest)

    assert manifest["json_role"] == "timeline_selection_manifest"
    assert manifest["schema_version_semver"] == "0.1.0"
    assert manifest["producer"] == "Screph"
    assert manifest["coordinate_contract"]["space"] == "capture_timeline_frame_index"
    assert manifest["coordinate_contract"]["fps"] == 25.0
    assert manifest["assets"][0]["ref"] == "captures/session_1"
    assert payload["json_role"] == "timeline_selection_otio_like_export"
    assert payload["otio_like_type"] == "timeline_otio_like"
    assert payload["schema_version_semver"] == "0.1.0"
    assert payload["coordinate_contract"]["frame_count"] == 120
    assert payload["frame_count"] == 120
    assert payload["frame_rate"] == 25.0
    assert payload["metadata"]["implementation"] == "advanced"
    assert payload["metadata"]["source_type"] == "screen"
    assert payload["metadata"]["dataset_summary"]["selection_count"] == 2
    assert payload["tracks"][0]["kind"] == "selection_intervals"
    assert len(payload["tracks"][0]["clips"]) == 2
    assert payload["tracks"][0]["clips"][0]["source_range"]["start_frame"] == 10
    assert payload["tracks"][0]["clips"][0]["source_range"]["duration_frames"] == 6
    assert payload["tracks"][1]["kind"] == "selection_markers"
    assert payload["tracks"][1]["markers"][0]["metadata"]["selection_id"] == "sel_b"


def test_otio_like_round_trip_preserves_intervals_and_active_selection():
    manifest = selection_manifest_to_dict(
        _snapshot(),
        context={
            "implementation": "advanced",
            "frame_count": 120,
            "frame_rate": 25.0,
            "current_frame": 23,
            "source_type": "screen",
        },
    )

    payload = selection_manifest_to_otio_like_dict(manifest)
    restored_manifest = otio_like_dict_to_selection_manifest(payload)
    restored_timeline = restored_manifest["timeline_selection"]

    assert restored_timeline["active_selection_id"] == "sel_b"
    assert restored_manifest["json_role"] == "timeline_selection_manifest"
    assert restored_manifest["schema_version_semver"] == "0.1.0"
    assert restored_manifest["coordinate_contract"]["fps"] == 25.0
    assert restored_timeline["selections"][0]["selection_id"] == "sel_a"
    assert restored_timeline["selections"][0]["start_frame"] == 10
    assert restored_timeline["selections"][0]["end_frame"] == 15
    assert (
        restored_timeline["selections"][0]["coordinate_contract"]["space"]
        == "capture_timeline_frame_index"
    )
    assert restored_timeline["selections"][0]["label"] == "Cat"
    assert restored_timeline["selections"][0]["tags"] == ["train", "animal"]
    assert restored_timeline["selections"][1]["selection_id"] == "sel_b"
    assert restored_timeline["selections"][1]["start_frame"] == 21
    assert restored_timeline["selections"][1]["end_frame"] == 24
    assert restored_manifest["context"]["frame_rate"] == 25.0
    assert restored_manifest["context"]["frame_count"] == 120


def test_selection_snapshot_to_otio_like_dict_handles_empty_snapshot():
    payload = selection_snapshot_to_otio_like_dict(TimelineSelectionSnapshot())

    assert payload["json_role"] == "timeline_selection_otio_like_export"
    assert payload["tracks"][0]["kind"] == "selection_intervals"
    assert payload["tracks"][0]["clips"] == []
    assert payload["frame_rate"] == 0.0
    assert payload["frame_count"] == 0


def test_otio_like_import_tolerates_unknown_metadata_keys():
    payload = selection_snapshot_to_otio_like_dict(_snapshot())
    payload["metadata"]["custom_block"] = {"hello": "world"}
    payload["tracks"][0]["clips"][0]["metadata"]["custom_tag"] = "kept"

    restored_manifest = otio_like_dict_to_selection_manifest(payload)
    first = restored_manifest["timeline_selection"]["selections"][0]

    assert first["selection_id"] == "sel_a"
    assert first["label"] == "Cat"
    assert restored_manifest["context"]["otio_like_metadata"]["custom_block"] == {
        "hello": "world"
    }
    assert first["otio_like_metadata"]["custom_tag"] == "kept"
    assert restored_manifest["dataset_entries"][0]["otio_like_metadata"] == {
        "custom_tag": "kept"
    }
    assert restored_manifest["manifest_type"] == "timeline_selection_manifest"


def test_otio_like_import_ignores_stale_active_marker_selection_id():
    payload = selection_snapshot_to_otio_like_dict(_snapshot())
    payload["tracks"][1]["markers"][0]["metadata"]["selection_id"] = "missing"

    restored_manifest = otio_like_dict_to_selection_manifest(payload)

    assert restored_manifest["timeline_selection"]["active_selection_id"] == "sel_b"


def test_snapshot_to_dict_writes_role_and_selection_coordinate_contract():
    payload = snapshot_to_dict(_snapshot())

    assert payload["json_role"] == "timeline_selection_snapshot"
    assert payload["schema_version_semver"] == "0.1.0"
    assert payload["producer"] == "Screph"
    assert payload["coordinate_contract"]["origin"] == "zero_based"
    assert (
        payload["selections"][0]["coordinate_contract"]["space"]
        == "capture_timeline_frame_index"
    )
