from __future__ import annotations

from types import SimpleNamespace

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.timeline.tracks import TimelineTrackContext, TimelineTrackRegistry
from screen_selector.selector.domain.dataset_annotations import (
    DATASET_ANNOTATION_FORMAT,
    DATASET_ANNOTATION_KEY,
)
from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_FORMAT,
    DATASET_BINDING_KEY,
)
from screen_selector.selector.ui.shell.dataset_timeline import DatasetTimelinePlugin


def _element(
    element_id: str,
    frame_ref: str,
    *,
    annotated: bool = True,
    class_id: str = "class_a",
    class_name: str = "Cat",
) -> SimpleNamespace:
    properties = {
        DATASET_BINDING_KEY: {
            "format": DATASET_BINDING_FORMAT,
            "dataset_id": "dataset_1",
            "task_ref": "detection.axis_aligned_boxes.v1",
            "name": "Animals",
        },
        "geometry_source_frame_ref": frame_ref,
    }
    if annotated:
        properties[DATASET_ANNOTATION_KEY] = {
            "format": DATASET_ANNOTATION_FORMAT,
            "dataset_id": "dataset_1",
            "class_id": class_id,
            "class_name": class_name,
        }
    return SimpleNamespace(id=element_id, properties=properties)


def _mapping() -> TimelineMappingService:
    return TimelineMappingService(
        timeline_id="timeline_1",
        timeline_revision=3,
        clips=(
            {
                "clip_id": "first",
                "asset_id": "asset_1",
                "asset_revision_id": "rev_1",
                "start_frame": 4,
                "end_frame": 6,
                "source_start_frame": 10,
                "frame_count": 3,
            },
            {
                "clip_id": "repeat",
                "asset_id": "asset_1",
                "asset_revision_id": "rev_1",
                "start_frame": 14,
                "end_frame": 16,
                "source_start_frame": 10,
                "frame_count": 3,
            },
            {
                "clip_id": "new_revision",
                "asset_id": "asset_1",
                "asset_revision_id": "rev_2",
                "start_frame": 25,
                "end_frame": 27,
                "source_start_frame": 10,
                "frame_count": 3,
            },
        ),
    )


def _context(*, first: int = 0, last: int = 29, current: int = 8) -> TimelineTrackContext:
    return TimelineTrackContext(
        frame_count=30,
        frame_rate=30.0,
        current_frame=current,
        current_timestamp_ms=267,
        visible_start_frame=first,
        visible_end_frame=last,
        zoom_level=1.0,
    )


def test_dataset_markers_require_annotated_element_and_exact_revision() -> None:
    elements = [
        _element("annotated", "asset_1@rev_1:11"),
        _element("pending", "asset_1@rev_1:12", annotated=False),
        _element("stale", "asset_1@rev_old:11"),
        _element("other", "asset_other@rev_1:11"),
        _element("no_source", ""),
        _element("no_ordinal", "asset_1@rev_1:"),
    ]
    plugin = DatasetTimelinePlugin(lambda: elements, _mapping)
    registry = TimelineTrackRegistry()
    plugin.register(registry)

    assert plugin.plugin_id == "selector.dataset_timeline"
    [track] = registry.build_slices(_context())
    assert track.descriptor.track_id == "selector.dataset_elements"
    assert track.descriptor.render_mode == "markers"
    assert [item.start_frame for item in track.items] == [5, 15]
    assert all(item.metadata["element_ids"] == ("annotated",) for item in track.items)
    assert all("Animals" in item.tooltip and "Cat" in item.tooltip for item in track.items)
    assert all(
        item.metadata["annotations"][0]["geometry_source_frame_ref"]
        == "asset_1@rev_1:11"
        for item in track.items
    )
    plugin.unregister(registry)
    assert registry.build_slices(_context()) == []


def test_dataset_markers_group_annotations_per_visible_frame() -> None:
    elements = [
        _element("b", "asset_1@rev_1:11", class_id="class_b", class_name="Dog"),
        _element("a", "asset_1@rev_1:11"),
        _element("outside", "asset_1@rev_1:12"),
    ]
    track = DatasetTimelinePlugin(lambda: elements, _mapping).provider.build_slice(
        _context(first=5, last=5)
    )

    assert len(track.items) == 1
    marker = track.items[0]
    assert (marker.start_frame, marker.end_frame, marker.anchor_frame) == (5, 5, 5)
    assert marker.metadata["element_ids"] == ("a", "b")
    assert [entry["class_id"] for entry in marker.metadata["annotations"]] == [
        "class_a", "class_b"
    ]
    assert "Cat" in marker.tooltip and "Dog" in marker.tooltip


def test_dataset_marker_refresh_reads_current_elements_without_navigation() -> None:
    state = SimpleNamespace(elements=[], mapping=_mapping())
    state.mapping.current_frame = 8
    plugin = DatasetTimelinePlugin(lambda: state.elements, lambda: state.mapping)

    assert plugin.provider.build_slice(_context()).items == ()
    state.elements.append(_element("new", "asset_1@rev_1:10"))
    assert [item.start_frame for item in plugin.provider.build_slice(_context()).items] == [
        4, 14
    ]
    assert state.mapping.current_frame == 8
    state.elements.clear()
    assert plugin.provider.build_slice(_context()).items == ()
    assert state.mapping.current_frame == 8
