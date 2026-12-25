"""Persisted Boolean evidence stays typed, exact and separate from scores."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters.output_presentation import build_sequence_output_presentation
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.contracts import (
    SequenceBooleanPoint, SequenceContext, SequenceScope,
    SequenceSelection, SequenceTimelineSampleRef,
)
from screen_selector.cv.sequences.ui.plot_view import SequencePlotView
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment, TemporalOutputField, TemporalOutputSchema,
    TemporalPresentationKind, TemporalValueKind,
)


def _schema():
    return TemporalOutputSchema(
        output_kind="typed_signal", schema_version="synthetic.v1",
        alignment=TemporalOutputAlignment.FRAME,
        presentation_kinds=(TemporalPresentationKind.PLOT,),
        preferred_presentation=TemporalPresentationKind.PLOT,
        coordinate_space="none", clock_domain="timeline",
        fields=(
            TemporalOutputField("score", "Score", TemporalValueKind.FLOAT, plottable=True),
            TemporalOutputField("decision", "Decision", TemporalValueKind.BOOLEAN, required=False),
        ),
    )


_MISSING = object()


def _projection(frame, decision, *, score=0.0, sequence=None, observed=True):
    payload = {"schema_version": "synthetic.v1", "coordinate_space": "none",
               "clock_domain": "timeline", "score": score}
    if decision is not _MISSING:
        payload["decision"] = decision
    observation = SimpleNamespace(output_kind="typed_signal", payload=payload, empty=False,
                                  source_frame_ref=SourceFrameRef("asset", "revision", frame))
    return SimpleNamespace(timeline_frame_index=frame,
                           sequence_number=frame if sequence is None else sequence,
                           observations=(observation,) if observed else (), issue_codes=())


def _presentation(exact, *, sampled=None, anchor=0):
    return build_sequence_output_presentation(
        _schema(), input_ref=SequenceTimelineSampleRef("context", "timeline", 1, anchor),
        viewport_projections=exact if sampled is None else sampled,
        boolean_projections=exact,
        active_projections=tuple(item for item in exact if item.timeline_frame_index == anchor),
        fallback_anchor=anchor,
    )


def test_sparse_boolean_events_survive_numeric_sampling_without_threshold_inference():
    exact = tuple(_projection(frame, frame in {17, 319}, score=0.0 if frame in {17, 319} else 99.0)
                  for frame in range(500))
    output = _presentation(exact, sampled=(exact[0], exact[-1]))
    assert output.alignment == "frame" and output.input_kind == "sample"
    assert [point.timeline_frame_index for point in output.series[0].points] == [0, 499]
    lane = output.boolean_lanes[0]
    assert lane.path == "decision"
    assert len(lane.points) == 500
    assert [point.timeline_frame_index for point in lane.points if point.value is True] == [17, 319]
    assert lane.points[18].value is False  # High numeric score cannot change persisted false.


def test_false_missing_field_missing_observation_and_invalid_value_are_distinct():
    output = _presentation((
        _projection(0, False), _projection(1, _MISSING),
        _projection(2, _MISSING, observed=False), _projection(3, 1),
        _projection(4, True),
    ))
    assert [point.value for point in output.boolean_lanes[0].points] == [False, None, None, None, True]
    assert "sequence_output_value_type_mismatch" in output.issue_codes
    assert output.boolean_lanes[0].points[0].selected
    with pytest.raises(TypeError):
        SequenceBooleanPoint(0, 0, 0)


def test_missing_selected_observation_retains_exact_missing_marker():
    output = _presentation((_projection(0, _MISSING, observed=False), _projection(1, False)))
    assert output.status.value == "empty"
    assert [(point.timeline_frame_index, point.value, point.selected)
            for point in output.boolean_lanes[0].points] == [(0, None, True), (1, False, False)]


@pytest.mark.parametrize("dark", [False, True])
def test_boolean_lane_mouse_and_keyboard_navigate_exact_frames_and_render_palette(qtbot, dark):
    exact = tuple(_projection(frame, True if frame == 17 else False) for frame in range(25))
    output = _presentation(exact, sampled=(exact[0], exact[-1]))
    widget = SequencePlotView()
    qtbot.addWidget(widget)
    widget.resize(620, 260)
    palette = QPalette(widget.palette())
    palette.setColor(QPalette.ColorRole.Base, QColor("#161616" if dark else "#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eeeeee" if dark else "#202020"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#80b8ff" if dark else "#145cb6"))
    widget.setPalette(palette)
    widget.set_series(output.series, boolean_lanes=output.boolean_lanes)
    widget.show()
    qtbot.waitExposed(widget)
    point = widget.point_for_frame(17, band=1).toPoint()
    with qtbot.waitSignal(widget.frame_activated) as activated:
        qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=point)
    assert activated.args == [17]
    assert widget._value_at_frame(17, 1) == (True, "Decision")
    qtbot.mouseMove(widget, point)
    with qtbot.waitSignal(widget.frame_activated) as activated:
        qtbot.keyClick(widget, Qt.Key.Key_Right)
    assert activated.args == [18]
    assert not widget.grab().isNull()  # Exercise painter in both palettes.
    widget.setAccessibleName("stale language text")
    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.accessibleName() != "stale language text"
    assert "крест" in widget.accessibleDescription()


def test_dense_false_markers_cannot_steal_sparse_true_marker_navigation(qtbot):
    exact = tuple(_projection(frame, frame == 317) for frame in range(1000))
    output = _presentation(exact, sampled=(exact[0], exact[-1]))
    widget = SequencePlotView()
    qtbot.addWidget(widget)
    widget.resize(320, 220)
    widget.set_series(output.series, boolean_lanes=output.boolean_lanes)
    point = widget.point_for_frame(317, band=1).toPoint()
    assert widget._frame_at_position(QPointF(point)) == 317


class _PersistedQuery:
    def __init__(self, count=25):
        self.count = count
        self.calls = []

    def get_run_input_snapshot(self, _run_id):
        return {"project_ref": "project", "timeline_id": "timeline", "timeline_revision": 1,
                "entries": [{"timeline_placement": {"timeline_frame_index": frame % 25}}
                            for frame in range(self.count)]}

    def get_run(self, _run_id):
        return SimpleNamespace(status="completed", stale=False, processor_id="synthetic", issues=())

    def get_run_config(self, _run_id):
        return {"recipe_hash": "a" * 64}

    def get_run_provenance(self, _run_id):
        return {"output_schemas": [_schema().to_dict()]}

    def project_to_timeline(self, _run_id, **kwargs):
        self.calls.append(kwargs)
        projections = tuple(_projection(frame, frame == 17) for frame in range(25)
                            if kwargs["start_frame"] <= frame <= kwargs["end_frame"])
        if kwargs["max_points"] is not None and len(projections) > 1:
            return (projections[0], projections[-1])  # Numeric sampler omits the rare event.
        return projections


def _query_context():
    return SequenceContext("project", 1, "timeline", 1, 25, SequenceScope(0, 24, 0))


def test_persisted_query_requests_exact_indexed_boolean_viewport():
    context = _query_context()
    service = _PersistedQuery()
    selection = SequenceSelection(revision=1, context_digest=context.digest, run_id="run", timeline_frame_index=0,
                                  input_ref=SequenceTimelineSampleRef(context.digest, "timeline", 1, 0))
    result = SequenceResultQueryAdapter(service).query_context_presentation(
        context, "run", max_points=25, viewport=(0, 24), selection=selection,
    )
    assert result.output_presentation is not None, result.message
    assert result.output_presentation.boolean_lanes, result.output_presentation.issue_codes
    assert [point.timeline_frame_index for point in result.output_presentation.boolean_lanes[0].points
            if point.value is True] == [17]
    assert any(call["max_points"] is None and call["start_frame"] == 0
               and call["end_frame"] == 24 and call["require_indexed"] for call in service.calls)
    assert all(call["start_frame"] >= 0 and call["end_frame"] <= 24 for call in service.calls)


def test_boolean_query_reports_entry_budget_limit_without_false_projection():
    context = _query_context()
    service = _PersistedQuery(count=1001)
    result = SequenceResultQueryAdapter(service).query_context_presentation(context, "run", max_points=25)
    assert result.status.value == "unavailable"
    assert result.message == "sequence_boolean_viewport_sample_budget_exceeded"
    assert result.output_presentation is None
    assert not any(call["max_points"] is None for call in service.calls)
