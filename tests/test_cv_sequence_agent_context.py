from __future__ import annotations

from dataclasses import replace
import json

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.sequences.adapters import (
    SequenceAgentContextAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequenceActiveInput,
    SequenceAgentContextSnapshot,
    SequenceContext,
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequenceInputBoundaryPolicy,
    SequenceInputPattern,
    SequenceInputPolicy,
    SequenceMethodCardSnapshot,
    SequenceObservationProjection,
    SequenceOutputColumn,
    SequenceOutputPresentation,
    SequenceOutputRow,
    SequenceOutputViewKind,
    SequencePlotPoint,
    SequencePlotSeries,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceRunDetail,
    SequenceRunRow,
    SequenceSampleProjection,
    SequenceScope,
    SequenceSelection,
    SequenceTaskProfileSnapshot,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
    SequenceWorkspaceSnapshot,
)
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)


_RAW_MARKER = "RAW_SEQUENCE_PAYLOAD_MUST_NOT_EGRESS"


def _context(*, project_ref: str = "project-a") -> SequenceContext:
    return SequenceContext(
        project_ref=project_ref,
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=7,
        source_frame_count=10,
        scope=SequenceScope(0, 9, 4),
        source_snapshot_ref="snapshot-a",
        context_revision=11,
    )


def _sample(
    context: SequenceContext,
    frame: int,
) -> SequenceTimelineSampleRef:
    return SequenceTimelineSampleRef(
        context.digest,
        context.timeline_id,
        context.timeline_revision,
        frame,
    )


def _workspace_snapshot(
    *,
    input_kind: str,
    view_kind: SequenceOutputViewKind,
    project_ref: str = "project-a",
) -> SequenceWorkspaceSnapshot:
    context = _context(project_ref=project_ref)
    if input_kind == "pair":
        input_pattern = SequenceInputPattern.FRAME_PAIR
        policy = SequenceInputPolicy(
            input_pattern=input_pattern,
            minimum_samples=2,
            pair_delta=1,
            anchor_role=SequenceInputAnchorRole.TARGET,
        )
        input_ref = SequenceFramePairRef(
            _sample(context, 3),
            _sample(context, 4),
            SequenceInputAnchorRole.TARGET,
        )
        alignment = TemporalOutputAlignment.PAIR
        start_frame = 3
        end_frame = 4
    else:
        input_pattern = SequenceInputPattern.SLIDING_WINDOW
        policy = SequenceInputPolicy(
            input_pattern=input_pattern,
            minimum_samples=3,
            look_behind=2,
            look_ahead=2,
            anchor_role=SequenceInputAnchorRole.CENTER,
            boundary_policy=SequenceInputBoundaryPolicy.CLIP,
        )
        input_ref = SequenceWindowRef(
            first=_sample(context, 2),
            last=_sample(context, 6),
            anchor=_sample(context, 4),
            requested_start_frame=2,
            requested_end_frame=6,
        )
        alignment = TemporalOutputAlignment.WINDOW
        start_frame = 2
        end_frame = 6
    active_input = SequenceActiveInput(
        input_pattern=input_pattern,
        policy=policy,
        focus_sample=_sample(context, 4),
        input_ref=input_ref,
        complete=True,
    )
    presentation_kind = (
        TemporalPresentationKind.PLOT
        if view_kind is SequenceOutputViewKind.PLOT
        else TemporalPresentationKind.TABLE
    )
    output_schema = TemporalOutputSchema(
        output_kind="motion_metric",
        schema_version="test.motion-metric.v1",
        alignment=alignment,
        presentation_kinds=(
            TemporalPresentationKind.TABLE,
            TemporalPresentationKind.PLOT,
        ),
        preferred_presentation=presentation_kind,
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
            TemporalOutputField(
                path="quality",
                label="Quality",
                value_kind=TemporalValueKind.TEXT,
            ),
        ),
    )
    columns = (
        SequenceOutputColumn(
            path="magnitude",
            label="Magnitude",
            value_kind="float",
            unit="px/frame",
        ),
        SequenceOutputColumn(
            path="quality",
            label="Quality",
            value_kind="text",
        ),
    )
    series = (
        (
            SequencePlotSeries(
                path="magnitude",
                label="Magnitude",
                unit="px/frame",
                points=tuple(
                    SequencePlotPoint(
                        timeline_frame_index=frame,
                        sequence_number=frame,
                        value=float(frame) / 2.0,
                        selected=frame == 4,
                    )
                    for frame in range(start_frame, end_frame + 1)
                ),
            ),
        )
        if view_kind is SequenceOutputViewKind.PLOT
        else ()
    )
    output = SequenceOutputPresentation(
        status=SequencePresentationStatus.READY,
        view_kind=view_kind,
        output_kind="motion_metric",
        schema_version=output_schema.schema_version,
        alignment=alignment.value,
        coordinate_space=output_schema.coordinate_space,
        clock_domain=output_schema.clock_domain,
        input_kind=input_kind,
        input_start_frame=start_frame,
        input_end_frame=end_frame,
        anchor_frame=4,
        columns=columns,
        rows=(
            SequenceOutputRow(
                timeline_frame_index=4,
                sequence_number=4,
                values=(1.25, "validated"),
                selected=True,
            ),
        ),
        series=series,
    )
    observation = SequenceObservationProjection(
        observation_ref="run-a:4:4:0",
        source_frame_ref=SourceFrameRef(
            "asset-a",
            "revision-a",
            source_frame_ordinal=4,
        ),
        sequence_number=4,
        output_kind="motion_metric",
        empty=False,
        payload_preview=json.dumps({"secret": _RAW_MARKER}),
        spatial_geometry={"secret": _RAW_MARKER},
    )
    presentation = SequenceResultPresentation(
        context_digest=context.digest,
        run_id="run-a",
        status=SequencePresentationStatus.READY,
        viewport_start=0,
        viewport_end=9,
        anchor_frame=4,
        active_samples=(
            SequenceSampleProjection(
                timeline_frame_index=4,
                sequence_number=4,
                observations=(observation,),
            ),
        ),
        output_presentation=output,
        run_status="completed",
    )
    return SequenceWorkspaceSnapshot(
        context=context,
        profiles=(
            SequenceTaskProfileSnapshot(
                profile_id="sequences.general",
                profile_version="1",
                display_name="General sequences",
                description="Generic typed temporal outputs.",
                method_ids=("motion",),
                input_patterns=(input_pattern,),
                inventory_kind="outputs",
                inspector_sections=("input", "result"),
                timeline_lanes=("metrics",),
            ),
        ),
        methods=(
            SequenceMethodCardSnapshot(
                provider_id="provider.motion",
                method_id="motion",
                display_name="Motion",
                input_pattern=input_pattern,
                output_kinds=("motion_metric",),
                profile_ids=("sequences.general",),
                available=True,
                input_policy=policy,
                output_schemas=(output_schema,),
                algorithm_id="motion.algorithm",
                implementation_id="motion.impl",
                authoring_revision=3,
                parameter_revision=5,
                authoring_context_digest=context.digest,
                recipe_digest="sha256:recipe",
                compiled_plan_digest="sha256:plan",
                capability_ready=True,
            ),
        ),
        runs=(
            SequenceRunRow(
                run_id="run-a",
                processor_id="provider.motion",
                status="completed",
                requested_count=10,
                visited_count=10,
                issue_count=0,
                stale=False,
            ),
        ),
        selected_profile_id="sequences.general",
        selected_run_detail=SequenceRunDetail(
            run_id="run-a",
            processor_id="provider.motion",
            project_ref=context.project_ref,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash="sha256:input",
            config_hash="sha256:config",
            recipe_hash="sha256:recipe",
            execution_scope="offline_range",
            parameter_revision=5,
            implementation_id="motion.impl",
            runtime_id="python",
            authored_recipe_digest="sha256:recipe",
            compiled_plan_digest="sha256:plan",
            capability_ready=True,
            status="completed",
        ),
        selected_provider_id="provider.motion",
        selected_run_id="run-a",
        selection=SequenceSelection(
            context_digest=context.digest,
            revision=8,
            run_id="run-a",
            timeline_frame_index=4,
            sequence_number=4,
            output_kind="motion_metric",
            input_ref=input_ref,
        ),
        active_input=active_input,
        presentation=presentation,
    )


@pytest.mark.parametrize(
    ("input_kind", "view_kind"),
    (
        ("pair", SequenceOutputViewKind.TABLE),
        ("window", SequenceOutputViewKind.PLOT),
    ),
)
def test_sequence_agent_context_projects_typed_bounded_result(
    input_kind,
    view_kind,
):
    snapshot = _workspace_snapshot(
        input_kind=input_kind,
        view_kind=view_kind,
    )

    result = SequenceAgentContextAdapter(lambda: snapshot).build_snapshot()
    payload = result.to_dict()
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")

    assert result.status == "ready"
    assert result.available is True
    assert payload["input"]["reference"]["kind"] == input_kind
    assert payload["profile"]["profile_id"] == "sequences.general"
    assert payload["selection"]["input"]["kind"] == input_kind
    assert payload["presentation"]["output"]["view_kind"] == view_kind.value
    assert payload["presentation"]["output"]["columns"][0]["unit"] == "px/frame"
    assert (
        payload["presentation"]["output"]["active_rows"][0]["values"][
            "magnitude"
        ]
        == 1.25
    )
    assert len(encoded) <= 8192
    assert _RAW_MARKER not in encoded.decode("utf-8")
    assert "payload_preview" not in payload["presentation"]
    assert "spatial_geometry" not in payload["presentation"]
    assert "points" not in payload["presentation"]["output"]


def test_sequence_agent_context_revision_tracks_linked_selection():
    snapshot = _workspace_snapshot(
        input_kind="pair",
        view_kind=SequenceOutputViewKind.TABLE,
    )
    updated = replace(
        snapshot,
        selection=replace(
            snapshot.selection,
            revision=snapshot.selection.revision + 1,
        ),
    )

    first = SequenceAgentContextAdapter(lambda: snapshot).build_snapshot()
    second = SequenceAgentContextAdapter(lambda: updated).build_snapshot()

    assert first.context_digest == second.context_digest
    assert first.context_revision != second.context_revision


def test_sequence_agent_context_keeps_partial_presentation_explicit():
    snapshot = _workspace_snapshot(
        input_kind="window",
        view_kind=SequenceOutputViewKind.PLOT,
    )
    partial = replace(
        snapshot,
        presentation=replace(
            snapshot.presentation,
            status=SequencePresentationStatus.PARTIAL,
        ),
    )

    result = SequenceAgentContextAdapter(lambda: partial).build_snapshot()

    assert result.available is True
    assert result.status == "partial"
    assert (
        "sequence_agent_presentation_partial"
        in result.issue_codes
    )


def test_sequence_agent_context_blocks_stale_presentation():
    snapshot = _workspace_snapshot(
        input_kind="window",
        view_kind=SequenceOutputViewKind.PLOT,
    )
    stale = replace(
        snapshot,
        presentation=replace(
            snapshot.presentation,
            status=SequencePresentationStatus.STALE,
        ),
    )

    result = SequenceAgentContextAdapter(lambda: stale).build_snapshot()

    assert result.available is True
    assert result.status == "partial"
    assert "sequence_agent_presentation_stale" in result.issue_codes


def test_sequence_agent_context_opaques_absolute_project_refs():
    private_ref = r"C:\private\customer\project.screph"
    snapshot = _workspace_snapshot(
        input_kind="pair",
        view_kind=SequenceOutputViewKind.TABLE,
        project_ref=private_ref,
    )

    payload = SequenceAgentContextAdapter(
        lambda: snapshot
    ).build_snapshot().to_dict()
    serialized = json.dumps(payload, ensure_ascii=False)

    assert private_ref not in serialized
    assert payload["project"]["project_ref"].startswith("sha256:")


def test_sequence_agent_context_inactive_does_not_read_workspace():
    def _unexpected_snapshot():
        raise AssertionError("inactive adapter must not read workspace state")

    result = SequenceAgentContextAdapter(
        _unexpected_snapshot,
        active_provider=lambda: False,
    ).build_snapshot()

    assert result.active is False
    assert result.available is False
    assert result.status == "inactive"
    assert result.to_dict()["message"] == "Sequence workspace is not active."


def test_sequence_agent_context_contract_rejects_oversized_payload():
    with pytest.raises(ValueError, match="byte budget"):
        SequenceAgentContextSnapshot(
            active=True,
            available=True,
            status="ready",
            context_revision="sha256:" + ("1" * 64),
            context_digest="context-a",
            payload={"oversized": "x" * 8192},
        )
