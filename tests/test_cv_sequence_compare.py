from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from screen_selector.cv.sequences.adapters.experiment import (
    SequenceExperimentAdapter,
)
from screen_selector.cv.sequences.application.view_model import (
    SequenceWorkspaceViewModel,
)
from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequenceOutputColumn,
    SequenceOutputChannelPage,
    SequenceOutputChannelRow,
    SequenceOutputPresentation,
    SequenceOutputRow,
    SequenceOutputViewKind,
    SequencePlotPoint,
    SequencePlotSeries,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceScope,
    SequenceSelection,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
)


def _context(
    *,
    timeline_revision: int = 4,
    anchor_frame: int = 2,
    context_revision: int = 1,
) -> SequenceContext:
    return SequenceContext(
        project_ref="project-a",
        project_revision=2,
        timeline_id="timeline-a",
        timeline_revision=timeline_revision,
        source_frame_count=6,
        scope=SequenceScope(0, 5, anchor_frame),
        source_snapshot_ref="snapshot-a",
        context_revision=context_revision,
    )


def _schema() -> TemporalOutputSchema:
    return TemporalOutputSchema(
        output_kind="metric",
        schema_version="test.metric.v1",
        alignment=TemporalOutputAlignment.PAIR,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.PLOT,
        ),
        preferred_presentation=TemporalPresentationKind.PLOT,
        coordinate_space="source_image_px",
        clock_domain="timeline_frame",
        fields=(
            TemporalOutputField(
                path="magnitude",
                label="Magnitude",
                value_kind=TemporalValueKind.FLOAT,
                unit="px/frame",
                plottable=True,
            ),
        ),
    )


def _detail(
    run_id: str,
    *,
    processor_id: str,
    input_snapshot_hash: str = "input-hash",
    status: str = "completed",
) -> SequenceRunDetail:
    return SequenceRunDetail(
        run_id=run_id,
        processor_id=processor_id,
        project_ref="project-a",
        timeline_id="timeline-a",
        timeline_revision=4,
        input_snapshot_hash=input_snapshot_hash,
        config_hash=f"config-{run_id}",
        recipe_hash=f"recipe-{run_id}",
        execution_scope="offline_range",
        parameter_revision=1,
        implementation_id=f"implementation.{processor_id}",
        runtime_id="python",
        status=status,
    )


def _page(
    *,
    observations: int,
    empty: int,
    entities: int,
    mean_confidence: float,
    next_cursor: str = "",
) -> SequenceOutputChannelPage:
    return SequenceOutputChannelPage(
        items=(
            SequenceOutputChannelRow(
                output_kind="metric",
                first_sequence=0,
                last_sequence=5,
                observation_count=observations,
                empty_count=empty,
                entity_count=entities,
                confidence_count=observations,
                mean_confidence=mean_confidence,
                minimum_confidence=0.5,
                maximum_confidence=0.95,
            ),
        ),
        next_cursor=next_cursor,
        total_count=1,
    )


def _pair_selection(
    context: SequenceContext,
    *,
    run_id: str = "candidate",
) -> SequenceSelection:
    reference = SequenceTimelineSampleRef(
        context.digest,
        context.timeline_id,
        context.timeline_revision,
        1,
    )
    target = SequenceTimelineSampleRef(
        context.digest,
        context.timeline_id,
        context.timeline_revision,
        2,
    )
    return SequenceSelection(
        context_digest=context.digest,
        revision=3,
        run_id=run_id,
        timeline_frame_index=2,
        output_kind="metric",
        input_ref=SequenceFramePairRef(
            reference,
            target,
            SequenceInputAnchorRole.TARGET,
        ),
    )


def _window_selection(
    context: SequenceContext,
    *,
    run_id: str = "candidate",
) -> SequenceSelection:
    samples = tuple(
        SequenceTimelineSampleRef(
            context.digest,
            context.timeline_id,
            context.timeline_revision,
            frame,
        )
        for frame in (1, 2, 3)
    )
    return SequenceSelection(
        context_digest=context.digest,
        revision=4,
        run_id=run_id,
        timeline_frame_index=2,
        output_kind="metric",
        input_ref=SequenceWindowRef(
            first=samples[0],
            last=samples[2],
            anchor=samples[1],
            requested_start_frame=1,
            requested_end_frame=3,
        ),
    )


def _sample_presentation(
    context: SequenceContext,
    run_id: str,
    *,
    offset: float,
    coordinate_space: str = "source_image_px",
) -> SequenceResultPresentation:
    columns = (
        SequenceOutputColumn(
            path="magnitude",
            label="Magnitude",
            value_kind="float",
            unit="px/frame",
        ),
    )
    output = SequenceOutputPresentation(
        status=SequencePresentationStatus.READY,
        view_kind=SequenceOutputViewKind.PLOT,
        output_kind="metric",
        schema_version="test.metric.v1",
        alignment="pair",
        coordinate_space=coordinate_space,
        clock_domain="timeline_frame",
        input_kind="pair",
        input_start_frame=1,
        input_end_frame=2,
        anchor_frame=2,
        columns=columns,
        rows=(
            SequenceOutputRow(
                timeline_frame_index=2,
                sequence_number=2,
                values=(2.0 + offset,),
                selected=True,
            ),
        ),
        series=(
            SequencePlotSeries(
                path="magnitude",
                label="Magnitude",
                unit="px/frame",
                points=tuple(
                    SequencePlotPoint(
                        timeline_frame_index=frame,
                        sequence_number=frame,
                        value=float(frame) + offset,
                        selected=frame == 2,
                    )
                    for frame in (1, 2, 3)
                ),
            ),
        ),
    )
    return SequenceResultPresentation(
        context_digest=context.digest,
        run_id=run_id,
        status=SequencePresentationStatus.READY,
        viewport_start=1,
        viewport_end=3,
        anchor_frame=2,
        output_presentation=output,
        run_status="completed",
    )


class _CompareQuery:
    def __init__(
        self,
        *,
        candidate_input_hash: str = "input-hash",
        candidate_schema: TemporalOutputSchema | None = None,
        candidate_processor_id: str = "candidate-provider",
        candidate_status: str = "completed",
        candidate_next_cursor: str = "",
    ) -> None:
        schema = _schema()
        self.details = {
            "baseline": _detail(
                "baseline",
                processor_id="baseline-provider",
            ),
            "candidate": _detail(
                "candidate",
                processor_id=candidate_processor_id,
                input_snapshot_hash=candidate_input_hash,
                status=candidate_status,
            ),
        }
        self.schemas = {
            "baseline": (schema,),
            "candidate": (
                (candidate_schema if candidate_schema is not None else schema),
            ),
        }
        self.pages = {
            "baseline": _page(
                observations=6,
                empty=1,
                entities=8,
                mean_confidence=0.7,
            ),
            "candidate": _page(
                observations=8,
                empty=0,
                entities=11,
                mean_confidence=0.8,
                next_cursor=candidate_next_cursor,
            ),
        }
        self.page_calls: list[tuple[str, str, int]] = []
        self.presentations = {}
        self.presentation_calls = []

    def list_context_runs(self, _context):
        return (
            tuple(
                SequenceRunRow(
                    run_id=detail.run_id,
                    processor_id=detail.processor_id,
                    status=detail.status,
                    requested_count=6,
                    visited_count=6,
                    issue_count=0,
                    stale=detail.stale,
                )
                for detail in self.details.values()
            ),
            (),
        )

    def get_context_run_detail(self, _context, run_id):
        try:
            return self.details[run_id]
        except KeyError as exc:
            raise LookupError(run_id) from exc

    def get_context_output_channel_page(
        self,
        _context,
        run_id,
        *,
        cursor="",
        limit=100,
    ):
        self.page_calls.append((run_id, cursor, limit))
        return self.pages[run_id]

    def get_context_output_schemas(self, _context, run_id):
        return self.schemas[run_id]

    def validate_context_experiment_run(
        self, _context, _run_ref, *, selected_frame=None, output_kind=""
    ):
        """Metadata-only double; this does not prove stored-run integrity."""
        del output_kind
        if selected_frame is None:
            return None
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        return selected_frame, SourceFrameRef(
            "test-metadata-asset", "test-metadata-revision",
            source_frame_ordinal=selected_frame,
        )

    def query_context_presentation(
        self,
        _context,
        run_id,
        *,
        max_points=200,
        viewport=None,
        selection=None,
    ):
        self.presentation_calls.append(
            (run_id, max_points, viewport, selection)
        )
        try:
            return self.presentations[run_id]
        except KeyError as exc:
            raise LookupError(run_id) from exc


def test_experiment_compare_uses_exact_input_schema_and_bounded_catalog():
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(query)
    context = _context()

    baseline_ref = adapter.pin_baseline(context, "baseline")
    comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
        limit=999,
    )

    assert comparison.status is SequencePresentationStatus.READY
    assert comparison.classification == "exploratory"
    assert comparison.input_compatible is True
    assert comparison.baseline_implementation_id != (
        comparison.candidate_implementation_id
    )
    assert query.page_calls == [
        ("baseline", "", 200),
        ("candidate", "", 200),
    ]
    assert len(comparison.output_rows) == 1
    row = comparison.output_rows[0]
    assert row.schema_compatible is True
    assert row.observation_delta == 2
    assert row.empty_delta == -1
    assert row.entity_delta == 3
    assert row.mean_confidence_delta == pytest.approx(0.1)


def test_experiment_compare_rejects_input_mismatch_before_catalog_read():
    query = _CompareQuery(candidate_input_hash="different-input")
    adapter = SequenceExperimentAdapter(query)
    context = _context()

    comparison = adapter.compare_runs(
        context,
        adapter.pin_baseline(context, "baseline"),
        "candidate",
    )

    assert comparison.status is SequencePresentationStatus.UNAVAILABLE
    assert comparison.input_compatible is False
    assert comparison.issue_codes == (
        "sequence_compare_input_snapshot_mismatch",
    )
    assert query.page_calls == []


@pytest.mark.parametrize(
    "candidate_schema",
    (
        replace(
            _schema(),
            fields=(
                replace(_schema().fields[0], unit="m/frame"),
            ),
        ),
        replace(_schema(), coordinate_space="world_m"),
        replace(_schema(), clock_domain="sensor_timestamp"),
    ),
    ids=("unit", "coordinate", "clock"),
)
def test_experiment_compare_fails_closed_on_output_contract_mismatch(
    candidate_schema,
):
    query = _CompareQuery(candidate_schema=candidate_schema)
    adapter = SequenceExperimentAdapter(query)
    context = _context()

    comparison = adapter.compare_runs(
        context,
        adapter.pin_baseline(context, "baseline"),
        "candidate",
    )

    assert comparison.status is SequencePresentationStatus.UNAVAILABLE
    assert comparison.output_rows[0].status is (
        SequencePresentationStatus.UNAVAILABLE
    )
    assert comparison.output_rows[0].schema_compatible is False
    assert "sequence_compare_output_schema_mismatch" in (
        comparison.output_rows[0].issue_codes
    )
    assert "sequence_compare_output_schema_mismatch" in (
        comparison.issue_codes
    )


def test_experiment_compare_marks_truncated_or_partial_candidate_partial():
    query = _CompareQuery(
        candidate_status="partial",
        candidate_next_cursor="more",
    )
    adapter = SequenceExperimentAdapter(query)
    context = _context()

    comparison = adapter.compare_runs(
        context,
        adapter.pin_baseline(context, "baseline"),
        "candidate",
    )

    assert comparison.status is SequencePresentationStatus.PARTIAL
    assert "sequence_compare_output_catalog_truncated" in (
        comparison.issue_codes
    )


def test_experiment_compare_reads_exact_selected_input_and_builds_plot_delta():
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(query)
    context = _context()
    baseline_ref = adapter.pin_baseline(context, "baseline")
    run_comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    selection = _pair_selection(context)
    query.presentations["baseline"] = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    candidate = _sample_presentation(
        context,
        "candidate",
        offset=1.25,
    )

    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        run_comparison,
        selection,
        candidate,
    )

    assert sample is not None
    assert sample.status is SequencePresentationStatus.READY
    assert sample.view_kind is SequenceOutputViewKind.PLOT
    assert sample.input_kind == "pair"
    assert sample.anchor_frame == 2
    assert sample.values[0].delta == pytest.approx(1.25)
    assert [
        point.value for point in sample.delta_series[0].points
    ] == pytest.approx([1.25, 1.25, 1.25])
    run_id, max_points, viewport, baseline_selection = (
        query.presentation_calls[-1]
    )
    assert run_id == "baseline"
    assert max_points == 3
    assert viewport == (1, 3)
    assert baseline_selection.run_id == "baseline"
    assert baseline_selection.input_ref == selection.input_ref
    assert baseline_selection.observation_ref == ""
    assert baseline_selection.entity_ref == ""


def test_experiment_compare_reuses_exact_bounded_window_for_baseline_read():
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(query)
    context = _context()
    baseline_ref = adapter.pin_baseline(context, "baseline")
    run_comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    baseline = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    candidate = _sample_presentation(
        context,
        "candidate",
        offset=0.5,
    )
    baseline = replace(
        baseline,
        output_presentation=replace(
            baseline.output_presentation,
            input_kind="window",
            input_start_frame=1,
            input_end_frame=3,
        ),
    )
    candidate = replace(
        candidate,
        output_presentation=replace(
            candidate.output_presentation,
            input_kind="window",
            input_start_frame=1,
            input_end_frame=3,
        ),
    )
    query.presentations["baseline"] = baseline
    selection = _window_selection(context)

    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        run_comparison,
        selection,
        candidate,
    )

    assert sample is not None
    assert sample.status is SequencePresentationStatus.READY
    assert sample.input_kind == "window"
    assert (sample.input_start_frame, sample.input_end_frame) == (1, 3)
    baseline_selection = query.presentation_calls[-1][3]
    assert baseline_selection.run_id == "baseline"
    assert baseline_selection.input_ref == selection.input_ref


def test_experiment_compare_uses_table_capability_for_scalar_sample_delta():
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(query)
    context = _context()
    baseline_ref = adapter.pin_baseline(context, "baseline")
    run_comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    baseline = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    candidate = _sample_presentation(
        context,
        "candidate",
        offset=2.5,
    )
    baseline = replace(
        baseline,
        output_presentation=replace(
            baseline.output_presentation,
            view_kind=SequenceOutputViewKind.TABLE,
            series=(),
        ),
    )
    candidate = replace(
        candidate,
        output_presentation=replace(
            candidate.output_presentation,
            view_kind=SequenceOutputViewKind.TABLE,
            series=(),
        ),
    )
    query.presentations["baseline"] = baseline

    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        run_comparison,
        _pair_selection(context),
        candidate,
    )

    assert sample is not None
    assert sample.status is SequencePresentationStatus.READY
    assert sample.view_kind is SequenceOutputViewKind.TABLE
    assert sample.values[0].delta == pytest.approx(2.5)
    assert sample.delta_series == ()


@pytest.mark.parametrize(
    ("mismatch", "issue_code"),
    (
        (
            "coordinate",
            "sequence_compare_sample_coordinate_space_mismatch",
        ),
        ("clock", "sequence_compare_sample_clock_domain_mismatch"),
        ("unit", "sequence_compare_sample_units_mismatch"),
    ),
)
def test_experiment_sample_compare_rejects_runtime_contract_mismatch(
    mismatch,
    issue_code,
):
    query = _CompareQuery()
    adapter = SequenceExperimentAdapter(query)
    context = _context()
    baseline_ref = adapter.pin_baseline(context, "baseline")
    run_comparison = adapter.compare_runs(
        context,
        baseline_ref,
        "candidate",
    )
    baseline = _sample_presentation(
        context,
        "baseline",
        offset=0.0,
    )
    baseline_output = baseline.output_presentation
    if mismatch == "coordinate":
        baseline_output = replace(
            baseline_output,
            coordinate_space="world_m",
        )
    elif mismatch == "clock":
        baseline_output = replace(
            baseline_output,
            clock_domain="sensor_timestamp",
        )
    else:
        baseline_output = replace(
            baseline_output,
            columns=(
                replace(
                    baseline_output.columns[0],
                    unit="m/frame",
                ),
            ),
        )
    query.presentations["baseline"] = replace(
        baseline,
        output_presentation=baseline_output,
    )

    sample = adapter.compare_selected_input(
        context,
        baseline_ref,
        run_comparison,
        _pair_selection(context),
        _sample_presentation(
            context,
            "candidate",
            offset=1.0,
        ),
    )

    assert sample is not None
    assert sample.status is SequencePresentationStatus.UNAVAILABLE
    assert sample.delta_series == ()
    assert issue_code in sample.issue_codes


def test_view_model_keeps_transient_baseline_across_playhead_only_refresh():
    query = _CompareQuery(candidate_processor_id="flow")
    query.details["baseline"] = replace(
        query.details["baseline"],
        processor_id="flow",
        implementation_id="implementation.flow.baseline",
    )
    model = SequenceWorkspaceViewModel(
        lambda: (
                SimpleNamespace(
                provider_id="flow",
                display_name="Optical flow",
                output_kinds=("metric",),
                available=True,
                unavailable_reason="",
                requires_seed_bbox=False,
                method_id="estimate_optical_flow",
                algorithm_id="flow",
                    implementation_id="implementation.flow",
                    capability=next(
                        item.capability
                        for item in build_default_temporal_provider_registry().descriptors()
                        if item.method_id == "estimate_optical_flow"
                    ),
                ),
        ),
        query,
        experiment_adapter=SequenceExperimentAdapter(query),
        defer_presentation_queries=True,
    )
    context = _context()

    initial = model.refresh(context)
    assert initial.selected_run_id == "baseline"
    pinned = model.pin_selected_run_as_baseline()
    assert pinned.baseline_ref is not None
    assert pinned.comparison is not None
    assert pinned.comparison.status is SequencePresentationStatus.IDLE

    compared = model.select_run("candidate")
    assert compared.comparison is not None
    assert compared.comparison.status is SequencePresentationStatus.READY

    playhead_only = model.refresh(
        _context(anchor_frame=3, context_revision=2)
    )
    assert playhead_only.baseline_ref == pinned.baseline_ref
    assert playhead_only.comparison == compared.comparison

    revised = model.refresh(
        _context(
            timeline_revision=5,
            anchor_frame=3,
            context_revision=3,
        )
    )
    assert revised.baseline_ref is None
    assert revised.comparison is None
