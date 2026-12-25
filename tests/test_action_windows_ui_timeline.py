from __future__ import annotations

from screen_selector.capture.domain.action_frame_index import (
    ActionFrameIndex,
    ActionFrameRecord,
)
from screen_selector.cv.timeline.tracks.builtin.action_sequence_track import (
    ActionSequenceTrack,
)
from screen_selector.cv.timeline.tracks.models import TimelineTrackContext


def _record(*, frame_index: int, event_id: str = "evt-1") -> ActionFrameRecord:
    return ActionFrameRecord(
        frame_index=frame_index,
        frame_id=f"frame-{frame_index}",
        action_id="act-1",
        event_id=event_id,
        phase="action",
        event_type="mouse_click",
        time_ms=frame_index * 10,
        capture_elapsed_ms=frame_index * 10,
        capture_latency_ms=0,
    )


def test_action_frame_record_uia_roundtrip_deep_copies_payload():
    evidence = {
        "schema": "screph.windows-ui-observation.v1",
        "source_event_id": "evt-1",
        "status": "ok",
        "target": {"name": "Submit", "bounds": {"x": 1, "y": 2}},
    }
    record = _record(frame_index=2)
    record = record.__class__(**{**record.__dict__, "uia": evidence})
    payload = record.to_dict()
    payload["uia"]["target"]["bounds"]["x"] = 99
    restored = ActionFrameRecord.from_dict(record.to_dict())

    assert restored.uia == evidence
    assert restored.uia is not evidence
    assert restored.uia["target"] is not evidence["target"]


def test_update_windows_ui_replaces_matching_records_and_emits_once():
    index = ActionFrameIndex()
    first = index.append(_record(frame_index=0))
    second = index.append(_record(frame_index=1))
    other = index.append(_record(frame_index=2, event_id="evt-2"))
    changed = []
    index.records_changed.connect(lambda: changed.append(True))
    changed.clear()

    evidence = {
        "schema": "screph.windows-ui-observation.v1",
        "source_event_id": "evt-1",
        "status": "pending",
    }
    assert index.update_windows_ui("evt-1", evidence) == 2
    records = index.records()

    assert len(changed) == 1
    assert records[0].frame_id == first.frame_id
    assert records[1].frame_id == second.frame_id
    assert records[2].frame_id == other.frame_id
    assert records[0].uia == evidence
    assert records[1].uia == evidence
    assert records[2].uia is None
    assert index.first_for_frame(1) is records[1]


class _TimelineSource:
    def __init__(self, records):
        self._records = tuple(records)

    def get_action_frame_records(self):
        return self._records


def test_action_sequence_timeline_projects_uia_status_and_phase_metadata():
    evidence = {
        "schema": "screph.windows-ui-observation.v1",
        "source_event_id": "evt-1",
        "status": "ok",
        "target": {
            "control_type": "Button",
            "automation_id": "submitButton",
            "name": "<Submit>",
            "bounds": [10, 20, 80, 30],
        },
    }
    source = _TimelineSource([_record(frame_index=1)])
    source._records = (ActionFrameRecord(**{**source._records[0].__dict__, "uia": evidence}),)
    track = ActionSequenceTrack(source)
    context = TimelineTrackContext(
        frame_count=3,
        frame_rate=30.0,
        current_frame=1,
        current_timestamp_ms=33,
        visible_start_frame=0,
        visible_end_frame=2,
        zoom_level=1.0,
    )

    result = track.build_slice(context)
    phase_item = next(item for item in result.items if item.metadata["phase"] == "action")

    assert "UIA: ok" in phase_item.tooltip
    assert "control_type=Button" in phase_item.tooltip
    assert "automation_id=submitButton" in phase_item.tooltip
    assert "&lt;Submit&gt;" in phase_item.tooltip
    assert phase_item.metadata["uia"] == evidence
    assert phase_item.metadata["uia"] is not evidence
