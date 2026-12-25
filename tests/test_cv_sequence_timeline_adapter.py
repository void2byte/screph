from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QObject, Signal

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.timeline import (
    SequenceTimelineAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceObservationProjection,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceSampleProjection,
    SequenceScope,
    SequenceSelection,
    SequenceTimelinePoint,
    SequenceTrackRow,
    SequenceTrackStateSpan,
    SequenceWorkspaceSnapshot,
)
from screen_selector.cv.timeline.tracks import (
    TimelineTrackContext,
    TimelineTrackRegistry,
)
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
)


class _TimelineHost(QObject):
    track_item_clicked = Signal(str, object)
    go_to_frame_requested = Signal(int)
    viewport_changed = Signal(int, int)
    interval_selection_committed = Signal(object)
    interval_selection_cleared = Signal()

    def __init__(self):
        super().__init__()
        self.registry = TimelineTrackRegistry()
        self.plugin = None
        self.calls = []
        self.refresh_count = 0

    def register_timeline_plugin(self, plugin):
        self.plugin = plugin
        plugin.register(self.registry)

    def unregister_timeline_plugin(self, plugin_id):
        assert self.plugin is not None
        assert plugin_id == self.plugin.plugin_id
        self.plugin.unregister(self.registry)
        self.plugin = None

    def refresh_timeline_tracks(self):
        self.refresh_count += 1

    def set_source_type(self, value):
        self.calls.append(("source_type", value))

    def set_frame_count(self, value):
        self.calls.append(("frame_count", value))

    def set_visible_range(self, start, end):
        self.calls.append(("visible_range", start, end))

    def set_current_frame(self, value):
        self.calls.append(("current_frame", value))

    def set_status_message(self, value):
        self.calls.append(("status", value))

    def set_ready(self, value):
        self.calls.append(("ready", value))


class _CommandPort:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.calls = []

    def _selection(self, **changes):
        selection = replace(
            self.snapshot.selection,
            revision=self.snapshot.selection.revision + 1,
            **changes,
        )
        self.snapshot = replace(self.snapshot, selection=selection)
        return self.snapshot

    def select_timeline_frame(self, frame_index):
        self.calls.append(("frame", frame_index))
        return self._selection(
            timeline_frame_index=frame_index,
            sequence_number=-1,
            observation_ref="",
            output_kind="",
            entity_ref="",
            issue_code="",
        )

    def select_timeline_range(self, start_frame, end_frame, anchor_frame):
        self.calls.append(("range", start_frame, end_frame, anchor_frame))
        context = replace(
            self.snapshot.context,
            scope=SequenceScope(start_frame, end_frame, anchor_frame),
        )
        self.snapshot = replace(self.snapshot, context=context)
        return self.snapshot

    def clear_timeline_range(self):
        self.calls.append(("range_clear",))
        context = replace(
            self.snapshot.context,
            scope=SequenceScope(0, self.snapshot.context.source_frame_count - 1, 2),
        )
        self.snapshot = replace(self.snapshot, context=context)
        return self.snapshot

    def select_observation(self, observation_ref):
        self.calls.append(("observation", observation_ref))
        return self._selection(
            timeline_frame_index=2,
            sequence_number=2,
            observation_ref=observation_ref,
            output_kind="track_observation",
            entity_ref="track-1",
            issue_code="",
        )

    def select_track(self, track_id):
        self.calls.append(("track", track_id))
        return self.select_entity(
            track_id,
            output_kind="track_observation",
        )

    def select_entity(self, entity_ref, *, output_kind=""):
        self.calls.append(("entity", entity_ref, output_kind))
        return self._selection(
            timeline_frame_index=2,
            sequence_number=-1,
            observation_ref="",
            output_kind=output_kind,
            entity_ref=entity_ref,
            issue_code="",
        )

    def select_issue(
        self,
        issue_code,
        *,
        timeline_frame_index,
        sequence_number,
    ):
        self.calls.append(
            (
                "issue",
                issue_code,
                timeline_frame_index,
                sequence_number,
            )
        )
        return self._selection(
            timeline_frame_index=timeline_frame_index,
            sequence_number=sequence_number,
            observation_ref="",
            output_kind="",
            entity_ref="",
            issue_code=issue_code,
        )


def _snapshot():
    context = SequenceContext(
        project_ref="project-a",
        project_revision=1,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=6,
        scope=SequenceScope(0, 5, 2),
        context_revision=1,
    )
    observation = SequenceObservationProjection(
        observation_ref="run-a:2:2:0",
        source_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=2,
        ),
        sequence_number=2,
        output_kind="track_observation",
        empty=False,
        payload_preview='{"state":"tracked"}',
        entity_ref="track-1",
        state="tracked",
        confidence=0.8,
    )
    presentation = SequenceResultPresentation(
        context_digest=context.digest,
        run_id="run-a",
        status=SequencePresentationStatus.READY,
        viewport_start=0,
        viewport_end=5,
        anchor_frame=2,
        active_samples=(
            SequenceSampleProjection(
                timeline_frame_index=2,
                sequence_number=2,
                observations=(observation,),
                issue_codes=("low_confidence",),
            ),
        ),
        timeline_points=(
            SequenceTimelinePoint(1, 1, 0),
            SequenceTimelinePoint(
                2,
                2,
                1,
                output_kinds=("track_observation",),
                issue_codes=("low_confidence",),
            ),
            SequenceTimelinePoint(3, 3, 0),
        ),
        run_status="completed",
    )
    return SequenceWorkspaceSnapshot(
        context=context,
        profiles=(),
        methods=(),
        runs=(),
        selected_profile_id="sequences.general",
        selected_run_id="run-a",
        tracks=(
            SequenceTrackRow(
                track_id="track-1",
                output_kind="track_observation",
                first_sequence=0,
                last_sequence=5,
                observation_count=6,
                tracked_count=4,
                lost_count=2,
                keyframe_count=1,
                last_state="tracked",
                state_spans=(
                    SequenceTrackStateSpan(
                        state="tracked",
                        first_sequence=0,
                        last_sequence=2,
                        start_frame=0,
                        end_frame=2,
                        observation_count=3,
                    ),
                    SequenceTrackStateSpan(
                        state="lost",
                        first_sequence=3,
                        last_sequence=4,
                        start_frame=3,
                        end_frame=4,
                        observation_count=2,
                    ),
                    SequenceTrackStateSpan(
                        state="tracked",
                        first_sequence=5,
                        last_sequence=5,
                        start_frame=5,
                        end_frame=5,
                        observation_count=1,
                    ),
                ),
            ),
        ),
        selection=SequenceSelection(
            context_digest=context.digest,
            revision=0,
            run_id="run-a",
            timeline_frame_index=2,
        ),
        presentation=presentation,
    )


def _track_context():
    return TimelineTrackContext(
        frame_count=6,
        frame_rate=30.0,
        current_frame=2,
        current_timestamp_ms=67,
        visible_start_frame=0,
        visible_end_frame=5,
        zoom_level=1.0,
        viewport_width=800,
    )


def test_sequence_timeline_adapter_publishes_bounded_first_party_lanes():
    snapshot = _snapshot()
    host = _TimelineHost()
    adapter = SequenceTimelineAdapter(
        host,
        command_port=_CommandPort(snapshot),
        project_runtime_state=True,
    )

    adapter.bind()
    adapter.apply_snapshot(snapshot)
    slices = host.registry.build_slices(_track_context())

    assert [item.descriptor.track_id for item in slices] == [
        "sequence.range",
        "sequence.samples",
        "sequence.issues",
        "sequence.entity:track-1",
    ]
    sample = slices[1].items[1]
    assert sample.metadata["sequence_selection_kind"] == "sample"
    assert sample.metadata["timeline_frame_index"] == 2
    issue = slices[2].items[0]
    assert issue.metadata["issue_code"] == "low_confidence"
    entity = slices[3].items[0]
    assert entity.metadata["entity_ref"] == "track-1"
    assert entity.metadata["sequence_entity_span"] is True
    assert (entity.start_frame, entity.end_frame) == (0, 2)
    assert slices[3].summary == "3 state spans · 1 observation"
    assert ("frame_count", 6) in host.calls
    assert ("visible_range", 0, 5) in host.calls
    assert host.refresh_count >= 1


def test_sequence_timeline_adapter_marks_stale_range_separately():
    snapshot = _snapshot()
    host = _TimelineHost()
    adapter = SequenceTimelineAdapter(
        host,
        command_port=_CommandPort(snapshot),
        project_runtime_state=True,
    )
    adapter.bind()
    adapter.apply_snapshot(
        replace(
            snapshot,
            presentation=replace(
                snapshot.presentation,
                status=SequencePresentationStatus.STALE,
            ),
        )
    )

    slices = host.registry.build_slices(_track_context())

    assert slices[0].items[0].label == "stale"
    assert slices[0].items[0].color == "#a855f7"


def test_sequence_timeline_gestures_use_typed_selection_commands_without_loop():
    snapshot = _snapshot()
    host = _TimelineHost()
    commands = _CommandPort(snapshot)
    adapter = SequenceTimelineAdapter(host, command_port=commands)
    navigation = []
    selections = []
    adapter.navigation_requested.connect(navigation.append)
    adapter.selection_changed.connect(selections.append)
    adapter.bind()
    adapter.apply_snapshot(snapshot)

    # A Sequence adapter attached to Capture's shared Timeline contributes
    # lanes and commands only; Capture keeps ownership of runtime/playhead state.
    assert host.calls == []

    host.go_to_frame_requested.emit(2)
    host.track_item_clicked.emit(
        "sequence.entity:track-1",
        {
            "sequence_selection_kind": "entity",
            "timeline_frame_index": 2,
            "entity_ref": "track-1",
            "output_kind": "track_observation",
        },
    )
    host.track_item_clicked.emit(
        "sequence.issues",
        {
            "sequence_selection_kind": "issue",
            "timeline_frame_index": 2,
            "sequence_number": 2,
            "issue_code": "low_confidence",
        },
    )

    assert navigation == [2]
    assert commands.calls[:3] == [
        ("frame", 2),
        ("entity", "track-1", "track_observation"),
        ("issue", "low_confidence", 2, 2),
    ]
    assert selections[-1].focused_kind == "issue"

    adapter.cleanup()
    assert host.plugin is None
    assert host.registry.build_slices(_track_context()) == []


def test_sequence_timeline_interval_controls_workspace_scope():
    snapshot = _snapshot()
    host = _TimelineHost()
    commands = _CommandPort(snapshot)
    adapter = SequenceTimelineAdapter(host, command_port=commands)
    adapter.bind()
    adapter.apply_snapshot(snapshot)

    host.interval_selection_committed.emit(
        TimelineSelectionSnapshot(
            active=TimelineIntervalSelection(
                interval=TimelineInterval(4, 1),
                selection_id="range-1",
            )
        )
    )

    assert commands.calls[-1] == ("range", 1, 4, 2)
    assert adapter.snapshot.context.scope == SequenceScope(1, 4, 2)

    host.interval_selection_cleared.emit()

    assert commands.calls[-1] == ("range_clear",)
    assert adapter.snapshot.context.scope == SequenceScope(0, 5, 2)


def test_sequence_timeline_bind_rolls_back_plugin_and_signals_on_host_failure():
    class _FailingRefreshHost(_TimelineHost):
        def refresh_timeline_tracks(self):
            raise RuntimeError("timeline refresh failed")

    snapshot = _snapshot()
    host = _FailingRefreshHost()
    commands = _CommandPort(snapshot)
    adapter = SequenceTimelineAdapter(host, command_port=commands)
    adapter.apply_snapshot(snapshot)

    with pytest.raises(RuntimeError, match="timeline refresh failed"):
        adapter.bind()

    assert adapter.bound is False
    assert host.plugin is None
    assert host.registry.build_slices(_track_context()) == []
    host.go_to_frame_requested.emit(3)
    assert commands.calls == []
