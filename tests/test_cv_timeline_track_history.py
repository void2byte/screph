from dataclasses import replace

import pytest

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from screen_selector.cv.timeline.metrics_history import TimelineMetricsHistory
from screen_selector.cv.timeline.tracks import TimelineTrackContext
from screen_selector.cv.timeline.tracks.builtin.action_sequence_track import (
    ActionSequenceTrack,
)
from screen_selector.cv.timeline.tracks.builtin.classification_track import (
    ClassificationTrack,
)
from screen_selector.cv.timeline.tracks.builtin.confidence_track import ConfidenceTrack
from screen_selector.cv.timeline.tracks.builtin.detection_track import DetectionTrack
from screen_selector.cv.timeline.tracks.builtin.filmstrip_track import FilmstripTrack


_APP = QApplication.instance() or QApplication([])


class _TrackSource:
    def __init__(self) -> None:
        self.timeline_metrics_history = TimelineMetricsHistory()
        self.timeline_metrics_source = None


class _FilmstripSource:
    def __init__(self) -> None:
        self.prefetch_calls: list[dict[str, int]] = []
        self.peek_calls: list[int] = []

    def has_timeline_thumbnail_source(self) -> bool:
        return True

    def peek_timeline_thumbnail(
        self,
        frame_index: int,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
    ) -> QImage:
        self.peek_calls.append(int(frame_index))
        image = QImage(
            max(1, int(thumbnail_width)),
            max(1, int(thumbnail_height)),
            QImage.Format.Format_RGB32,
        )
        image.fill(QColor(40 + frame_index, 80, 120))
        return image

    def get_timeline_thumbnail(
        self,
        frame_index: int,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
    ) -> QImage:
        raise AssertionError("FilmstripTrack must use cache-only peek_timeline_thumbnail")

    def prepare_timeline_thumbnails(
        self,
        start_frame: int,
        end_frame: int,
        step: int = 1,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
    ) -> None:
        self.prefetch_calls.append(
            {
                "start_frame": int(start_frame),
                "end_frame": int(end_frame),
                "step": int(step),
                "thumbnail_width": int(thumbnail_width),
                "thumbnail_height": int(thumbnail_height),
            }
        )


class _ActionFrameSource:
    def __init__(
        self,
        records: list[dict],
        action_cv_statuses: dict[str, dict] | None = None,
    ) -> None:
        self._records = records
        self._action_cv_statuses = action_cv_statuses or {}

    def get_action_frame_records(self, frame_index: int | None = None):
        if frame_index is None:
            return tuple(self._records)
        return tuple(
            record
            for record in self._records
            if int(record.get("frame_index", -1)) == int(frame_index)
        )

    def get_action_cv_timeline_statuses(self):
        return dict(self._action_cv_statuses)


def _build_context() -> TimelineTrackContext:
    return TimelineTrackContext(
        frame_count=20,
        frame_rate=5.0,
        current_frame=4,
        current_timestamp_ms=800,
        visible_start_frame=0,
        visible_end_frame=9,
        zoom_level=1.0,
        viewport_width=640,
    )


def test_confidence_track_prefers_history_data_over_fallback_values():
    source = _TrackSource()
    source.timeline_metrics_history.record_payload(
        {"metrics": {"confidence": 0.2}},
        frame_index=1,
        timestamp_ms=200,
    )
    source.timeline_metrics_history.record_payload(
        {"metrics": {"confidence": 0.9}},
        frame_index=4,
        timestamp_ms=800,
    )
    source.timeline_metrics_history.record_payload(
        {"metrics": {"confidence": 0.6}},
        frame_index=8,
        timestamp_ms=1600,
    )

    slice_data = ConfidenceTrack(source).build_slice(_build_context())

    assert slice_data.items
    assert slice_data.summary == "Среднее: 0.57"
    assert any(item.label == "20%" for item in slice_data.items)
    assert any(item.label == "90%" for item in slice_data.items)
    assert any(item.label == "60%" for item in slice_data.items)
    assert all(item.anchor_frame is not None for item in slice_data.items)
    assert all(item.item_id.startswith("timeline-result-") for item in slice_data.items)
    assert all(item.metadata["kind"] == "cv_timeline_result" for item in slice_data.items)
    assert all(item.metadata["record_id"] in item.metadata["record_ids"] for item in slice_data.items)
    assert all(item.metadata["start_frame"] <= item.metadata["end_frame"] for item in slice_data.items)


@pytest.mark.parametrize("track_type", [ConfidenceTrack, ClassificationTrack, DetectionTrack])
@pytest.mark.parametrize("frame_count", [1, 2])
def test_history_tracks_render_each_frame_once_in_short_viewports(track_type, frame_count):
    source = _TrackSource()
    for frame_index in range(frame_count):
        source.timeline_metrics_history.record_payload(
            {
                "metrics": {
                    "confidence": 0.2 if frame_index == 0 else 0.8,
                    "labels": [f"class-{frame_index}"],
                    "detections": {"objects": 1, "class_names": [f"class-{frame_index}"]},
                }
            },
            frame_index=frame_index,
            timestamp_ms=frame_index * 200,
        )
    context = replace(
        _build_context(),
        current_frame=0,
        visible_end_frame=frame_count - 1,
    )

    slice_data = track_type(source).build_slice(context)

    assert [(item.start_frame, item.end_frame) for item in slice_data.items] == [
        (frame, frame) for frame in range(frame_count)
    ]
    assert len({item.item_id for item in slice_data.items}) == frame_count
    if track_type is ConfidenceTrack:
        expected_average = 0.2 if frame_count == 1 else 0.5
        assert slice_data.summary.endswith(f"{expected_average:.2f}")


def test_classification_track_uses_history_labels_in_summary():
    source = _TrackSource()
    source.timeline_metrics_history.record_payload(
        {"metrics": {"labels": ["button", "button"]}},
        frame_index=2,
        timestamp_ms=400,
    )
    source.timeline_metrics_history.record_payload(
        {"metrics": {"labels": ["dialog"]}},
        frame_index=5,
        timestamp_ms=1000,
    )

    slice_data = ClassificationTrack(source).build_slice(_build_context())

    assert slice_data.items
    assert "button" in slice_data.summary
    assert "dialog" in slice_data.summary
    assert all(item.label not in {"foreground", "object"} for item in slice_data.items)
    assert all(item.metadata["result_kind"] == "classification" for item in slice_data.items)


def test_detection_track_uses_history_payloads_in_summary():
    source = _TrackSource()
    source.timeline_metrics_history.record_payload(
        {
            "metrics": {
                "detections": {
                    "objects": 3,
                    "class_names": ["button", "icon", "button"],
                }
            }
        },
        frame_index=3,
        timestamp_ms=600,
    )
    source.timeline_metrics_history.record_payload(
        {
            "metrics": {
                "detections": {
                    "objects": 1,
                    "class_names": ["dialog"],
                }
            }
        },
        frame_index=7,
        timestamp_ms=1400,
    )

    slice_data = DetectionTrack(source).build_slice(_build_context())

    assert slice_data.items
    assert slice_data.summary.startswith("Объекты: 3")
    assert "button" in slice_data.summary
    assert all(item.metadata["result_kind"] == "detections" for item in slice_data.items)


def test_tracks_do_not_render_synthetic_fallback_when_history_source_is_empty():
    source = _TrackSource()
    context = _build_context()

    confidence_slice = ConfidenceTrack(source).build_slice(context)
    class_slice = ClassificationTrack(source).build_slice(context)
    detection_slice = DetectionTrack(source).build_slice(context)

    assert confidence_slice.items == ()
    assert class_slice.items == ()
    assert detection_slice.items == ()


def test_track_descriptors_use_localized_titles():
    source = _TrackSource()

    assert ActionSequenceTrack(source).descriptor.title == "Действия"
    assert ConfidenceTrack(source).descriptor.title == "Уверенность"
    assert ClassificationTrack(source).descriptor.title == "Классы"
    assert DetectionTrack(source).descriptor.title == "Детекции"


def test_action_sequence_track_builds_action_groups_and_phase_markers():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 0,
                "phase": "session_start",
                "event_type": "session_start",
            },
            {
                "frame_index": 1,
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "action",
                "event_type": "key_down",
            },
            {
                "frame_index": 2,
                "action_id": "act_000001",
                "event_id": "evt_000001",
                "phase": "after",
                "event_type": "key_down",
            },
            {
                "frame_index": 2,
                "action_id": "act_000002",
                "event_id": "evt_000002",
                "phase": "before",
                "event_type": "key_down",
                "physical_capture": False,
                "derived_from_action_id": "act_000001",
                "derived_from_phase": "after",
            },
            {
                "frame_index": 3,
                "action_id": "act_000002",
                "event_id": "evt_000002",
                "phase": "action",
                "event_type": "key_down",
            },
        ]
    )

    slice_data = ActionSequenceTrack(source).build_slice(_build_context())

    assert slice_data.descriptor.track_id == "builtin.action_sequence"
    assert slice_data.descriptor.height == 54
    assert slice_data.summary == "Действий: 2 | кадров: 3"
    assert any(item.label == "A1" for item in slice_data.items)
    assert any(item.label == "A2" for item in slice_data.items)
    assert any(item.label == "before" for item in slice_data.items)
    assert any(item.icon_name == "session_start" for item in slice_data.items)
    assert any(item.icon_name == "keyboard" for item in slice_data.items)
    assert any(
        "переиспользован предыдущий after" in item.tooltip
        for item in slice_data.items
    )


def test_action_sequence_track_enriches_items_with_action_cv_status():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 2,
                "action_id": "act_000042",
                "event_id": "evt_000042",
                "phase": "action",
                "event_type": "mouse_click",
            },
        ],
        {
            "act_000042": {
                "status": "needs_review",
                "label": "Нужен review",
                "color_token": "accent",
                "primary_candidate_id": "cand-act_000042-001",
                "candidates_total": 2,
            }
        },
    )

    slice_data = ActionSequenceTrack(source).build_slice(_build_context())
    group_item = next(item for item in slice_data.items if item.label == "A42")

    assert group_item.color == "#a855f7"
    assert group_item.badge_color == "#a855f7"
    assert "CV: Нужен review · candidates=2" in group_item.tooltip
    expected_metadata = {
        "kind": "action_cv",
        "action_id": "act_000042",
        "phase": "group",
        "status": "needs_review",
        "candidate_id": "cand-act_000042-001",
        "candidates_total": 2,
    }
    assert expected_metadata.items() <= group_item.metadata.items()


def test_action_sequence_group_anchors_to_the_recorded_candidate_phase_frame():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 2,
                "action_id": "act_000042",
                "phase": "action",
                "event_type": "mouse_click",
            },
            {
                "frame_index": 5,
                "action_id": "act_000042",
                "phase": "after",
                "event_type": "mouse_click",
            },
        ],
        {
            "act_000042": {
                "status": "needs_review",
                "label": "Нужен review",
                "color_token": "accent",
                "primary_candidate_id": "cand-act_000042-001",
                "candidates_total": 1,
                "metadata": {
                    "primary_candidate_frame_phase": "after",
                    "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                },
            }
        },
    )

    slice_data = ActionSequenceTrack(source).build_slice(_build_context())
    group_item = next(item for item in slice_data.items if item.label == "A42")

    assert group_item.anchor_frame == 5
    assert group_item.metadata["frame_index"] == 5
    assert group_item.metadata["candidate_frame_index"] == 5
    assert group_item.metadata["candidate_on_target_frame"] is True
    assert group_item.metadata["primary_candidate_bbox"]["width"] == 3


def test_action_sequence_metadata_retains_full_group_range_outside_viewport():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 2,
                "action_id": "act_000042",
                "phase": "action",
                "event_type": "mouse_click",
            },
            {
                "frame_index": 5,
                "action_id": "act_000042",
                "phase": "after",
                "event_type": "mouse_click",
            },
            {
                "frame_index": 8,
                "action_id": "act_000042",
                "phase": "release",
                "event_type": "mouse_click",
            },
        ]
    )
    context = replace(
        _build_context(),
        visible_start_frame=4,
        visible_end_frame=6,
    )

    slice_data = ActionSequenceTrack(source).build_slice(context)
    group_item = next(item for item in slice_data.items if item.label == "A42")
    phase_item = next(item for item in slice_data.items if item.label == "after")

    assert (group_item.start_frame, group_item.end_frame) == (4, 6)
    assert group_item.metadata["start_frame"] == 2
    assert group_item.metadata["end_frame"] == 8
    assert (phase_item.metadata["start_frame"], phase_item.metadata["end_frame"]) == (
        5,
        5,
    )


def test_action_sequence_group_omits_candidate_bbox_when_candidate_phase_is_missing():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 2,
                "action_id": "act_000042",
                "phase": "action",
                "event_type": "mouse_click",
            },
        ],
        {
            "act_000042": {
                "status": "needs_review",
                "label": "Нужен review",
                "color_token": "accent",
                "primary_candidate_id": "cand-act_000042-001",
                "candidates_total": 1,
                "metadata": {
                    "primary_candidate_frame_phase": "after",
                    "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                },
            }
        },
    )

    slice_data = ActionSequenceTrack(source).build_slice(_build_context())
    group_item = next(item for item in slice_data.items if item.label == "A42")

    assert group_item.anchor_frame == 2
    assert "candidate_frame_index" not in group_item.metadata
    assert "primary_candidate_bbox" not in group_item.metadata


def test_action_sequence_track_marks_phase_items_for_visual_grouping():
    source = _ActionFrameSource(
        [
            {
                "frame_index": 2,
                "action_id": "act_000007",
                "event_id": "evt_000007",
                "phase": "before",
                "event_type": "mouse_click",
                "physical_capture": False,
            },
            {
                "frame_index": 4,
                "action_id": "act_000007",
                "event_id": "evt_000007",
                "phase": "action",
                "event_type": "mouse_click",
            },
            {
                "frame_index": 6,
                "action_id": "act_000007",
                "event_id": "evt_000007",
                "phase": "after",
                "event_type": "mouse_click",
            },
        ]
    )

    slice_data = ActionSequenceTrack(source).build_slice(_build_context())
    phase_items = [
        item
        for item in slice_data.items
        if item.metadata.get("action_id") == "act_000007"
        and item.metadata.get("phase") != "group"
    ]

    assert [item.metadata["phase"] for item in phase_items] == [
        "before",
        "action",
        "after",
    ]
    assert [item.metadata for item in phase_items] == [
            {
                "kind": "action_sequence",
                "action_id": "act_000007",
                "phase": "before",
                "start_frame": 2,
                "end_frame": 2,
            },
            {
                "kind": "action_sequence",
                "action_id": "act_000007",
                "phase": "action",
                "start_frame": 4,
                "end_frame": 4,
            },
            {
                "kind": "action_sequence",
                "action_id": "act_000007",
                "phase": "after",
                "start_frame": 6,
                "end_frame": 6,
            },
    ]
    assert [item.visual_metadata["frame_index"] for item in phase_items] == [2, 4, 6]
    assert [item.visual_metadata["event_type"] for item in phase_items] == [
        "mouse_click",
        "mouse_click",
        "mouse_click",
    ]
    assert [item.visual_metadata["physical_capture"] for item in phase_items] == [
        False,
        True,
        True,
    ]


def test_filmstrip_track_builds_thumbnail_tiles_for_visible_range():
    source = _FilmstripSource()
    slice_data = FilmstripTrack(source).build_slice(_build_context())

    assert slice_data.descriptor.title == "Миниатюры"
    assert slice_data.descriptor.render_mode == "filmstrip"
    assert slice_data.items
    assert slice_data.summary == "Диапазон: 1-10 | Миниатюр: 7"
    assert any(item.thumbnail_image is not None for item in slice_data.items)
    assert any(item.emphasis for item in slice_data.items)
    assert all(item.anchor_frame is not None for item in slice_data.items)
    assert source.peek_calls
    assert source.prefetch_calls == []


def test_filmstrip_track_increases_thumbnail_density_on_higher_zoom():
    source = _FilmstripSource()
    low_zoom = FilmstripTrack(source).build_slice(_build_context())
    high_zoom_context = TimelineTrackContext(
        frame_count=20,
        frame_rate=5.0,
        current_frame=4,
        current_timestamp_ms=800,
        visible_start_frame=0,
        visible_end_frame=9,
        zoom_level=3.2,
        viewport_width=1600,
    )
    high_zoom = FilmstripTrack(source).build_slice(high_zoom_context)

    assert len(low_zoom.items) == 7
    assert len(high_zoom.items) == 10


def test_filmstrip_track_limits_density_by_viewport_width():
    source = _FilmstripSource()
    narrow_context = TimelineTrackContext(
        frame_count=20,
        frame_rate=5.0,
        current_frame=4,
        current_timestamp_ms=800,
        visible_start_frame=0,
        visible_end_frame=11,
        zoom_level=3.2,
        viewport_width=320,
    )
    wide_context = TimelineTrackContext(
        frame_count=20,
        frame_rate=5.0,
        current_frame=4,
        current_timestamp_ms=800,
        visible_start_frame=0,
        visible_end_frame=11,
        zoom_level=3.2,
        viewport_width=1280,
    )

    narrow_slice = FilmstripTrack(source).build_slice(narrow_context)
    wide_slice = FilmstripTrack(source).build_slice(wide_context)

    assert len(narrow_slice.items) < len(wide_slice.items)


def test_filmstrip_track_does_not_prefetch_while_building_slice():
    source = _FilmstripSource()

    FilmstripTrack(source).build_slice(_build_context())

    assert source.prefetch_calls == []
    assert source.peek_calls
