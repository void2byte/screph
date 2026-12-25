from screen_selector.cv.timeline.tracks import TimelineTrackContext
from screen_selector.cv.timeline.tracks.builtin.frame_bound_series_track import (
    FrameBoundSeriesTrack,
)


class _Source:
    def get_active_frame_bound_series_area_id(self) -> str:
        return "area-2"

    def get_frame_bound_series_captures(self, area_id: str):
        assert area_id == "area-2"
        return (
            {"frame_index": 2, "entry_id": "entry-2"},
            {"frame_index": 7, "entry_id": "entry-7"},
            {"frame_index": 15, "entry_id": "outside-visible-range"},
        )


def test_frame_bound_series_track_builds_markers_for_active_area():
    context = TimelineTrackContext(
        frame_count=20,
        frame_rate=5.0,
        current_frame=7,
        current_timestamp_ms=1400,
        visible_start_frame=0,
        visible_end_frame=9,
        zoom_level=1.0,
    )

    slice_data = FrameBoundSeriesTrack(_Source()).build_slice(context)

    assert slice_data.descriptor.track_id == "builtin.frame_bound_series"
    assert [item.start_frame for item in slice_data.items] == [2, 7]
    assert slice_data.items[1].emphasis is True
    assert slice_data.items[1].metadata == {
        "frame_index": 7,
        "entry_id": "entry-7",
        "kind": "frame_bound_series_capture",
        "area_id": "area-2",
    }
    assert slice_data.summary == "Захватов: 2"
