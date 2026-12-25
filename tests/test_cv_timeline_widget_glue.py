from types import SimpleNamespace

import pytest

from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.state import TimelineBackendSnapshot
from screen_selector.cv.timeline.tracks.models import TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService


@pytest.fixture
def timeline(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    widget = CVAdvancedTimelineWidget(settings=TimelineModuleSettings())
    qtbot.addWidget(widget)
    yield widget
    widget.cleanup()


def test_presentation_projects_before_cache_and_markers_span_source(timeline, monkeypatch):
    timeline.set_frame_count(300)
    timeline._state.visible_start_frame = 20
    timeline._state.visible_end_frame = 40
    tracks = [TimelineTrackSlice(TimelineTrackDescriptor(key, key), (
        TimelineTrackItem(frame, frame, "#123456", anchor_frame=frame),
    )) for key, frame in (("actions", 250), ("results", 3))]
    calls = []

    def build(context, provider_filter=None):
        calls.append(context)
        return [track for track in tracks if provider_filter is None or provider_filter(track.descriptor.track_id)]

    monkeypatch.setattr(timeline._plugin_host, "build_slices", build)
    settings = TimelineModuleSettings(track_order=["results", "actions"], hidden_tracks=["actions"])
    timeline.apply_settings_snapshot(settings)
    slices, clips, _ = timeline._build_track_slices()
    assert not clips
    assert [track.descriptor.track_id for track in slices] == ["results"]
    assert {track.track_id for track in timeline.presentation_controller.track_descriptors()} == {"actions", "results"}
    assert timeline.timeline_marker_frames("actions") == (250,)
    assert (calls[-1].visible_start_frame, calls[-1].visible_end_frame) == (0, 299)
    assert timeline.timeline_marker_frames("results") == (3,)


def test_source_pts_survives_direct_seek_and_both_refresh_paths(timeline):
    spec = MediaSourceSpec(kind="video_file", path="fixture.mkv", frame_count=3, fps=10,
        frame_timing=MediaTimeMap((1_000_000_000, 1_120_000_000, 1_400_000_000),
                                  (120_000_000, 280_000_000, 100_000_000)))
    clock = TimelineTimeMap([dict(clip_id=spec.clip_id, asset_id=spec.asset_id,
        asset_revision_id=spec.asset_revision_id, start_frame=0, end_frame=2)], [spec])
    timeline.apply_backend_snapshot(TimelineBackendSnapshot(
        frame_count=3, current_frame=0, frame_rate=0, time_map=clock, time_map_updated=True,
    ))
    timeline.set_current_frame(2)
    assert timeline.track_layer._time_map is clock
    assert timeline._state.current_timestamp_ms == 400
    assert timeline.frame_badge.timestamp_label.text() == "00:00:00.400"
    assert "1400000000" in timeline.frame_badge.timestamp_label.toolTip()
    timeline.set_frame_rate(50)
    timeline._refresh_ui()
    assert timeline.track_layer._time_map is clock
    assert timeline.frame_badge.timestamp_label.text() == "00:00:00.400"
    assert "00:00.400" in timeline.timeline_canvas._format_ruler_label(2)
    timeline.apply_backend_snapshot(TimelineBackendSnapshot(time_map=None, time_map_updated=True, frame_rate=10))
    timeline.set_current_frame(1)
    assert timeline.track_layer._time_map is None
    assert timeline._state.current_timestamp_ms == 100
    assert timeline.frame_badge.timestamp_label.text().startswith("≈")


def test_timeline_history_restores_metrics_selection_and_series_without_new_command(timeline):
    timeline.set_frame_count(20)
    series = {"value": [1, 2]}
    source = SimpleNamespace(
        capture_project_state=lambda: dict(series),
        restore_project_state=lambda state: series.update(state),
        remap_reordered_frames=lambda segments: None,
    )
    timeline.set_frame_bound_series_source(source)
    selection = TimelineIntervalSelection(interval=TimelineInterval(2, 5), is_draft=False,
        source="timeline", selection_id="selected")
    timeline.apply_interval_selection_snapshot(TimelineSelectionSnapshot(selections=(selection,), active=selection))
    assert timeline.timeline_metrics_history.record_payload({"metrics": {"confidence": 0.8}}, frame_index=3)
    snapshot = timeline.capture_timeline_edit_state()
    timeline.set_timeline_edit_replaying(True)
    timeline.timeline_metrics_history.clear()
    timeline.clear_interval_selection()
    series["value"] = [9]
    timeline.restore_timeline_edit_state(snapshot)
    assert timeline.get_active_interval_selection().interval == TimelineInterval(2, 5)
    assert timeline.timeline_metrics_history.records()[0].frame_index == 3
    assert series["value"] == [1, 2]
    history = ProjectUndoService(parent=timeline)
    timeline.set_timeline_history_service(history)
    timeline.restore_timeline_edit_state(snapshot)
    assert not history.can_undo
    timeline.set_timeline_history_service(None)
    history.state_changed.emit()


def test_history_rejects_series_owner_without_restoration_contract(timeline):
    timeline.set_frame_bound_series_source(SimpleNamespace(capture_project_state=lambda: {}))
    with pytest.raises(TypeError, match="paired capture/restore"):
        timeline.capture_timeline_edit_state()
