from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
from types import SimpleNamespace

from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.cv.panel.apply_handler import _build_result_ready_payload
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
)


_APP = QApplication.instance() or QApplication([])


class _ResultSource(QObject):
    result_ready = Signal(object)


class _SourceRef:
    def __init__(self, asset_id: str, revision: str, ordinal: int) -> None:
        self.asset_id = asset_id
        self.asset_revision_id = revision
        self.source_frame_ordinal = ordinal

    def to_dict(self) -> dict[str, object]:
        return {
            "asset_id": self.asset_id,
            "asset_revision_id": self.asset_revision_id,
            "source_frame_ordinal": self.source_frame_ordinal,
        }


class _Placement:
    def __init__(
        self,
        frame_index: int,
        asset_id: str,
        revision: str,
        *,
        timeline_revision: int = 3,
        source_frame_ordinal: int | None = None,
        clip_id: str = "clip-test",
        timeline_id: str = "timeline-test",
    ) -> None:
        self.timeline_id = timeline_id
        self.timeline_revision = timeline_revision
        self.clip_id = clip_id
        self.timeline_frame_index = frame_index
        self.source_frame_ref = _SourceRef(
            asset_id,
            revision,
            frame_index if source_frame_ordinal is None else source_frame_ordinal,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "timeline_id": self.timeline_id,
            "timeline_revision": self.timeline_revision,
            "clip_id": self.clip_id,
            "timeline_frame_index": self.timeline_frame_index,
            "source_frame_ref": self.source_frame_ref.to_dict(),
        }


class _TimelineMapping:
    def __init__(self, asset_id: str, revision: str) -> None:
        self._asset_id = asset_id
        self._revision = revision

    def resolve_placement(self, frame_index: int) -> _Placement:
        return _Placement(frame_index, self._asset_id, self._revision)


class _CaptureFrameManager:
    def __init__(self, asset_id: str = "asset-a", revision: str = "rev-a") -> None:
        self._asset_id = asset_id
        self._revision = revision

    def timeline_mapping_service(self) -> _TimelineMapping:
        return _TimelineMapping(self._asset_id, self._revision)

    def has_external_source(self) -> bool:
        return True

    def get_timeline_media_clips(self) -> list[dict[str, str]]:
        return [
            {
                "asset_id": self._asset_id,
                "asset_revision_id": self._revision,
            }
        ]


class _RemappedTimelineMapping:
    def resolve_placement(self, frame_index: int) -> _Placement:
        return _Placement(
            frame_index,
            "asset-a",
            "rev-a",
            timeline_revision=4,
            source_frame_ordinal=frame_index + 3,
        )

    def project_source_ref(self, source_ref: _SourceRef) -> tuple[_Placement, ...]:
        if (
            source_ref.asset_id == "asset-a"
            and source_ref.asset_revision_id == "rev-a"
            and source_ref.source_frame_ordinal == 8
        ):
            return (
                _Placement(
                    5,
                    "asset-a",
                    "rev-a",
                    timeline_revision=4,
                    source_frame_ordinal=8,
                ),
            )
        return ()


class _RemappedCaptureFrameManager:
    def timeline_mapping_service(self) -> _RemappedTimelineMapping:
        return _RemappedTimelineMapping()


class _PartialReplacementCaptureFrameManager(_CaptureFrameManager):
    def get_timeline_media_clips(self) -> list[dict[str, str]]:
        return [
            {"asset_id": "asset-a", "asset_revision_id": "rev-a"},
            {"asset_id": "asset-c", "asset_revision_id": "rev-c"},
        ]


class _ReorderTimelineMapping:
    def __init__(self, placements: tuple[_Placement, ...]) -> None:
        self._placements = placements

    def resolve_placement(self, frame_index: int) -> _Placement:
        return next(
            item
            for item in self._placements
            if item.timeline_frame_index == frame_index
        )

    def project_source_ref(self, source_ref: _SourceRef) -> tuple[_Placement, ...]:
        return tuple(
            item
            for item in self._placements
            if item.source_frame_ref.asset_id == source_ref.asset_id
            and item.source_frame_ref.asset_revision_id == source_ref.asset_revision_id
            and item.source_frame_ref.source_frame_ordinal
            == source_ref.source_frame_ordinal
        )


class _RevisionCaptureFrameManager(QObject):
    timeline_revision_changed = Signal(object)

    def __init__(self, placements: tuple[_Placement, ...]) -> None:
        super().__init__()
        self.placements = placements

    def get_frame_count(self) -> int:
        return max((item.timeline_frame_index for item in self.placements), default=-1) + 1

    def timeline_mapping_service(self) -> _ReorderTimelineMapping:
        placements = self.placements
        if placements and not any(item.timeline_frame_index == 0 for item in placements):
            # The thumbnail-origin query needs a real frame zero, independent
            # of the source references whose metric remapping this fixture tests.
            placements = (_Placement(0, "asset-origin", "rev-origin"), *placements)
        return _ReorderTimelineMapping(placements)


def test_advanced_timeline_records_metrics_history_from_result_ready_signal():
    source = _ResultSource()
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    widget.set_current_frame(5)

    source.result_ready.emit(
        {
            "metrics": {
                "confidence": 0.73,
                "labels": ["dialog"],
            },
            "detections": {
                "objects": 1,
                "class_names": ["dialog"],
            },
        }
    )

    records = widget.timeline_metrics_history.get_records_in_range(5, 5)

    assert len(records) == 1
    assert records[0].frame_index == 5
    assert records[0].metrics["confidence"] == 0.73
    assert records[0].metrics["labels"] == ["dialog"]
    assert records[0].metrics["detections"]["objects"] == 1


def test_timeline_uses_explicit_result_frame_after_playhead_moves():
    source = _ResultSource()
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    widget.set_current_frame(7)

    source.result_ready.emit(
        {
            "frame_index": 2,
            "timestamp_ms": 80,
            "metrics": {"confidence": 0.73},
        }
    )

    records = widget.timeline_metrics_history.get_records_in_range(0, 11)

    assert [(record.frame_index, record.timestamp_ms) for record in records] == [(2, 80)]


def test_timeline_discards_result_with_stale_explicit_source_scope():
    source = _ResultSource()
    source._capture_model = type("CaptureModel", (), {"frame_manager": _CaptureFrameManager()})()
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)

    source.result_ready.emit(
        {
            "frame_index": 2,
            "timeline_id": "timeline-test",
            "timeline_revision": 2,
            "source_frame_ref": {
                "asset_id": "asset-a",
                "asset_revision_id": "rev-a",
                "source_frame_ordinal": 2,
            },
            "metrics": {"confidence": 0.73},
        }
    )

    assert widget.timeline_metrics_history.records() == ()


def test_timeline_discards_metrics_after_same_type_capture_source_replacement():
    source = _ResultSource()
    frame_manager = _CaptureFrameManager()
    source._capture_model = type("CaptureModel", (), {"frame_manager": frame_manager})()
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    source.result_ready.emit(
        {
            "timeline_placement": _Placement(2, "asset-a", "rev-a").to_dict(),
            "metrics": {"confidence": 0.73},
        }
    )

    frame_manager._asset_id = "asset-b"
    frame_manager._revision = "rev-b"
    widget.set_frame_count(11)

    assert widget.timeline_metrics_history.records() == ()


def test_reordered_clips_drop_metrics_that_would_display_on_other_frame(qtbot):
    manager = _RevisionCaptureFrameManager(
        (
            _Placement(0, "asset-a", "rev-a", source_frame_ordinal=0, clip_id="clip-a"),
            _Placement(1, "asset-b", "rev-b", source_frame_ordinal=0, clip_id="clip-b"),
        )
    )
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=manager)
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(2)
    for frame_index, asset_id, revision, clip_id in (
        (0, "asset-a", "rev-a", "clip-a"),
        (1, "asset-b", "rev-b", "clip-b"),
    ):
        widget.timeline_metrics_history.record_payload(
            {"metrics": {"asset": asset_id}},
            frame_index=frame_index,
            clip_id=clip_id,
            source_frame_ref={
                "asset_id": asset_id,
                "asset_revision_id": revision,
                "source_frame_ordinal": 0,
            },
        )

    manager.placements = (
        _Placement(0, "asset-b", "rev-b", source_frame_ordinal=0, clip_id="clip-b"),
        _Placement(1, "asset-a", "rev-a", source_frame_ordinal=0, clip_id="clip-a"),
    )
    manager.timeline_revision_changed.emit({"timeline_revision": 4})
    qtbot.wait(20)

    assert widget.timeline_metrics_history.records() == ()


def test_post_revision_validation_keeps_records_after_controller_delete_remap(qtbot):
    manager = _RevisionCaptureFrameManager(
        (
            _Placement(2, "asset-a", "rev-a", source_frame_ordinal=4, clip_id="clip-a"),
        )
    )
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=manager)
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(5)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"asset": "asset-a"}},
        frame_index=4,
        clip_id="clip-a",
        source_frame_ref={
            "asset_id": "asset-a",
            "asset_revision_id": "rev-a",
            "source_frame_ordinal": 4,
        },
    )

    manager.timeline_revision_changed.emit({"timeline_revision": 4})
    widget.remap_frame_bound_data_after_delete([(1, 2)])
    qtbot.wait(20)

    assert [(record.frame_index, record.clip_id) for record in widget.timeline_metrics_history.records()] == [
        (2, "clip-a")
    ]


def test_external_delete_retains_uniquely_projected_metric_after_controller_remap(
    tmp_path,
    qtbot,
):
    frame_paths = []
    for index in range(3):
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 30, 10, 20))
        frame_path = tmp_path / f"frame_{index:04d}.png"
        assert image.save(str(frame_path))
        frame_paths.append(str(frame_path))
    manager = FrameManager()
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=tuple(frame_paths),
    )
    assert manager.set_external_media_sources([spec], 32, True, 0.8)
    original = manager.timeline_mapping_service().resolve_placement(2)
    widget = CVAdvancedTimelineWidget(frame_source=manager)
    widget.set_frame_count(manager.get_frame_count())
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"asset": "asset-a"}},
        frame_index=2,
        timeline_id=original.timeline_id,
        timeline_revision=original.timeline_revision,
        clip_id=original.clip_id,
        source_frame_ref=original.source_frame_ref.to_dict(),
    )

    assert manager.delete_frame_ranges([(1, 1)]) == 1
    widget.set_frame_count(manager.get_frame_count())
    widget.remap_frame_bound_data_after_delete([(1, 1)])
    qtbot.wait(20)

    [record] = widget.timeline_metrics_history.records()
    current = manager.timeline_mapping_service().resolve_placement(1)
    assert record.frame_index == current.timeline_frame_index == 1
    assert record.clip_id == original.clip_id
    assert current.clip_id != record.clip_id
    assert record.source_frame_ref == current.source_frame_ref.to_dict()


def test_ambiguous_current_source_projection_drops_metric_record(qtbot):
    manager = _RevisionCaptureFrameManager(
        (
            _Placement(1, "asset-a", "rev-a", source_frame_ordinal=0, clip_id="clip-a"),
            _Placement(2, "asset-a", "rev-a", source_frame_ordinal=0, clip_id="clip-a"),
        )
    )
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=manager)
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(3)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"asset": "asset-a"}},
        frame_index=1,
        clip_id="clip-a",
        source_frame_ref={
            "asset_id": "asset-a",
            "asset_revision_id": "rev-a",
            "source_frame_ordinal": 0,
        },
    )

    manager.timeline_revision_changed.emit({"timeline_revision": 4})
    qtbot.wait(20)

    assert widget.timeline_metrics_history.records() == ()


def test_current_projection_from_another_timeline_drops_metric_record(qtbot):
    manager = _RevisionCaptureFrameManager(
        (
            _Placement(
                1,
                "asset-a",
                "rev-a",
                source_frame_ordinal=0,
                clip_id="clip-a",
                timeline_id="other-timeline",
            ),
        )
    )
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=manager)
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(2)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"asset": "asset-a"}},
        frame_index=1,
        timeline_id="timeline-test",
        clip_id="clip-a",
        source_frame_ref={
            "asset_id": "asset-a",
            "asset_revision_id": "rev-a",
            "source_frame_ordinal": 0,
        },
    )

    manager.timeline_revision_changed.emit({"timeline_revision": 4})
    qtbot.wait(20)

    assert widget.timeline_metrics_history.records() == ()


def test_timeline_discards_only_records_from_removed_capture_asset():
    source = _ResultSource()
    source._capture_model = SimpleNamespace(
        frame_manager=_PartialReplacementCaptureFrameManager()
    )
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "kept"}},
        frame_index=2,
        source_frame_ref={"asset_id": "asset-a", "asset_revision_id": "rev-a"},
    )
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "removed"}},
        frame_index=5,
        source_frame_ref={"asset_id": "asset-b", "asset_revision_id": "rev-b"},
    )

    widget.set_frame_count(11)

    assert [record.metrics["label"] for record in widget.timeline_metrics_history.records()] == [
        "kept"
    ]


def test_result_ready_producer_places_late_capture_result_at_frozen_frame():
    source = _ResultSource()
    frame_manager = _CaptureFrameManager()
    source._capture_model = SimpleNamespace(frame_manager=frame_manager)
    source.last_mask = None
    source.last_contours = None
    source.last_detections = None
    source.last_elements = None
    source.last_text = None
    source.last_metrics = {"confidence": 0.73}
    source._last_execution_recipe_graph = {}
    source._last_execution_recipe_hash = ""
    source._last_roi_input_token = {
        "capture_timeline_placement": _Placement(2, "asset-a", "rev-a").to_dict()
    }
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    widget.set_current_frame(7)

    source.result_ready.emit(_build_result_ready_payload(source))

    records = widget.timeline_metrics_history.get_records_in_range(0, 11)
    assert [(record.frame_index, record.metrics["confidence"]) for record in records] == [
        (2, 0.73)
    ]


def test_capture_timeline_discards_result_without_exact_provenance():
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=_CaptureFrameManager())
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)

    source.result_ready.emit({"frame_index": 2, "metrics": {"confidence": 0.73}})

    assert widget.timeline_metrics_history.records() == ()


def test_capture_timeline_discards_result_without_source_ordinal_provenance():
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=_CaptureFrameManager())
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)

    source.result_ready.emit(
        {
            "timeline_placement": {
                "timeline_id": "timeline-test",
                "timeline_revision": 3,
                "clip_id": "clip-test",
                "timeline_frame_index": 2,
                "source_frame_ref": {
                    "asset_id": "asset-a",
                    "asset_revision_id": "rev-a",
                },
            },
            "metrics": {"confidence": 0.73},
        }
    )

    assert widget.timeline_metrics_history.records() == ()


def test_late_result_projects_frozen_source_ref_after_timeline_edit():
    source = _ResultSource()
    source._capture_model = SimpleNamespace(frame_manager=_RemappedCaptureFrameManager())
    widget = CVAdvancedTimelineWidget(track_metrics_source=source)
    widget.set_frame_count(12)
    late_placement = _Placement(
        8,
        "asset-a",
        "rev-a",
        timeline_revision=3,
        source_frame_ordinal=8,
    ).to_dict()

    source.result_ready.emit(
        {"timeline_placement": late_placement, "metrics": {"confidence": 0.73}}
    )

    records = widget.timeline_metrics_history.get_records_in_range(0, 11)
    assert [(record.frame_index, record.timeline_revision) for record in records] == [
        (5, 4)
    ]


def test_timeline_metrics_history_remaps_records_after_frame_delete():
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(8)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "before"}},
        frame_index=1,
        timestamp_ms=100,
    )
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "deleted"}},
        frame_index=3,
        timestamp_ms=300,
    )
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "after"}},
        frame_index=6,
        timestamp_ms=600,
    )

    widget.set_frame_count(5)
    widget.remap_frame_bound_data_after_delete([(2, 4)])

    records = widget.timeline_metrics_history.get_records_in_range(0, 7)
    assert [(record.frame_index, record.metrics["label"]) for record in records] == [
        (1, "before"),
        (3, "after"),
    ]


def test_timeline_metrics_history_can_detach_deleted_frame_records():
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(5)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "deleted"}},
        frame_index=2,
        timestamp_ms=200,
    )
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "after"}},
        frame_index=4,
        timestamp_ms=400,
    )

    assert widget.count_frame_bound_data_in_ranges([(2, 2)]) == {
        "cv_metrics_records": 1,
        "frame_bound_series_captures": 0,
    }
    widget.set_frame_count(4)
    widget.remap_frame_bound_data_after_delete(
        [(2, 2)],
        bound_data_policy=FRAME_BOUND_DELETE_POLICY_DETACH,
    )

    records = widget.timeline_metrics_history.get_records_in_range(0, 4)
    detached = widget.timeline_metrics_history.detached_records()
    assert [(record.frame_index, record.metrics["label"]) for record in records] == [
        (3, "after"),
    ]
    assert [(record.frame_index, record.metrics["label"]) for record in detached] == [
        (-1, "deleted"),
    ]


def test_timeline_metrics_history_can_keep_invalid_deleted_frame_records():
    widget = CVAdvancedTimelineWidget()
    widget.set_frame_count(5)
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "deleted"}},
        frame_index=2,
        timestamp_ms=200,
    )
    widget.timeline_metrics_history.record_payload(
        {"metrics": {"label": "after"}},
        frame_index=4,
        timestamp_ms=400,
    )

    widget.set_frame_count(4)
    widget.remap_frame_bound_data_after_delete(
        [(2, 2)],
        bound_data_policy=FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
    )

    records = widget.timeline_metrics_history.get_records_in_range(0, 4)
    invalid = widget.timeline_metrics_history.invalid_records()
    assert [(record.frame_index, record.metrics["label"]) for record in records] == [
        (3, "after"),
    ]
    assert [(record.frame_index, record.metrics["label"]) for record in invalid] == [
        (2, "deleted"),
    ]
