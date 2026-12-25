from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.payload_contracts import (
    CVPayloadEnvelope,
    CVPayloadIssue,
    CVPayloadStatus,
    is_payload_ref,
)
from screen_selector.cv.sequences.adapters.output_presentation import (
    build_sequence_output_presentation,
)
from screen_selector.cv.sequences.contracts import (
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequencePayloadBinding,
    SequencePresentationStatus,
    SequenceSelection,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)
from screen_selector.cv.temporal.contracts import TemporalObservation
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)


def _sample(frame: int, *, context_digest: str = "ctx") -> SequenceTimelineSampleRef:
    return SequenceTimelineSampleRef(
        context_digest=context_digest,
        timeline_id="timeline",
        timeline_revision=4,
        timeline_frame_index=frame,
    )


def _pair(*, context_digest: str = "ctx") -> SequenceFramePairRef:
    return SequenceFramePairRef(
        reference=_sample(2, context_digest=context_digest),
        target=_sample(4, context_digest=context_digest),
        anchor_role=SequenceInputAnchorRole.TARGET,
    )


def _window(*, context_digest: str = "ctx") -> SequenceWindowRef:
    return SequenceWindowRef(
        first=_sample(1, context_digest=context_digest),
        last=_sample(5, context_digest=context_digest),
        anchor=_sample(3, context_digest=context_digest),
        requested_start_frame=1,
        requested_end_frame=5,
    )


def _envelope(*, kind: str = "optical_flow") -> CVPayloadEnvelope:
    return CVPayloadEnvelope(
        kind=kind,
        schema_version="flow.v1",
        status=CVPayloadStatus.PRESENT,
        coordinate_space="source_image_px",
        frame_id="asset:revision:4",
        clock_domain="timeline_frame",
        units={"magnitude": "px/frame"},
        value={"magnitude": 1.5, "vector": {"x": 1.0, "y": 0.0}},
    )


def test_payload_envelope_is_bounded_typed_and_content_addressed():
    envelope = _envelope()

    assert is_payload_ref(envelope.payload_ref)
    assert envelope.payload_ref == envelope.payload_ref
    restored = CVPayloadEnvelope.from_mapping(envelope.to_dict())
    assert restored == envelope
    assert restored.to_dict() == envelope.to_dict()
    assert restored.value["vector"]["x"] == 1.0
    assert CVPayloadEnvelope(
        kind="metric",
        schema_version="metric.v1",
        status="ok",
        value={"value": 1.0},
    ).status is CVPayloadStatus.PRESENT
    with pytest.raises(ValueError, match="cannot carry a plausible value"):
        CVPayloadEnvelope(
            kind="metric",
            schema_version="metric.v1",
            status="runtime_error",
            value={"value": 1.0},
        )

    with pytest.raises(ValueError, match="both value and artifact_ref"):
        CVPayloadEnvelope(
            kind="metric",
            schema_version="metric.v1",
            status=CVPayloadStatus.PRESENT,
            value={"value": 1.0},
            artifact_ref="artifact:metric",
        )

    with pytest.raises(ValueError, match="Spatial payloads"):
        CVPayloadEnvelope(
            kind="optical_flow",
            schema_version="flow.v1",
            status=CVPayloadStatus.PRESENT,
            clock_domain="timeline_frame",
            value={"magnitude": 1.0},
        )

    with pytest.raises(ValueError, match="require an explicit issue"):
        CVPayloadEnvelope(
            kind="metric",
            schema_version="metric.v1",
            status=CVPayloadStatus.UNAVAILABLE,
        )


def test_sequence_pair_binding_round_trips_and_matches_shared_selection():
    envelope = _envelope()
    pair = _pair()
    binding = SequencePayloadBinding.from_envelope(
        envelope,
        run_id="run-1",
        producer_id="flow.provider",
        input_ref=pair,
        recipe_hash="recipe-sha",
        producer_revision="impl-1",
        synchronization_generation=7,
    )

    assert binding.input_kind == "pair"
    assert (binding.span_start_frame, binding.span_end_frame) == (2, 4)
    assert binding.anchor_frame == 4
    assert binding.recipe_identity == "recipe-sha"
    assert "value" not in binding.to_dict()
    assert SequencePayloadBinding.from_mapping(binding.to_dict()) == binding

    selection = SequenceSelection(
        context_digest="ctx",
        revision=8,
        run_id="run-1",
        timeline_frame_index=4,
        input_ref=pair,
    )
    assert binding.matches_selection(selection)
    assert binding.matches_selection(replace(selection, revision=9))
    assert not binding.matches_selection(
        replace(selection, timeline_frame_index=3)
    )

    mismatched = replace(
        envelope,
        schema_version="flow.v2",
    )
    mismatch_binding = SequencePayloadBinding.from_envelope(
        mismatched,
        run_id="run-1",
        producer_id="flow.provider",
        input_ref=pair,
        recipe_hash="recipe-sha",
    )
    assert "sequence_payload_schema_mismatch" in (
        mismatch_binding.validate_envelope(envelope)
    )


def test_sequence_window_binding_preserves_window_alignment():
    binding = SequencePayloadBinding.from_envelope(
        _envelope(),
        run_id="run-window",
        producer_id="flow.provider",
        input_ref=_window(),
        recipe_ref="recipe-window",
    )

    assert binding.input_kind == "window"
    assert binding.anchor_frame == 3
    assert (binding.span_start_frame, binding.span_end_frame) == (1, 5)


def _pair_schema() -> TemporalOutputSchema:
    return TemporalOutputSchema(
        output_kind="optical_flow",
        schema_version="flow.v1",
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


def _pair_projection(frame: int, value: float):
    source_ref = SourceFrameRef(
        "asset",
        "revision",
        source_frame_ordinal=frame,
    )
    observation = TemporalObservation(
        sequence_number=frame,
        source_frame_ref=source_ref,
        output_kind="optical_flow",
        payload={
            "schema_version": "flow.v1",
            "coordinate_space": "source_image_px",
            "clock_domain": "timeline_frame",
            "units": {"magnitude": "px/frame"},
            "magnitude": value,
        },
    )
    return SimpleNamespace(
        timeline_frame_index=frame,
        sequence_number=frame,
        observations=(observation,),
        issue_codes=(),
    )


def test_schema_aware_pair_plot_carries_binding_without_raw_payload():
    pair = _pair()
    presentation = build_sequence_output_presentation(
        _pair_schema(),
        input_ref=pair,
        viewport_projections=(
            _pair_projection(2, 1.0),
            _pair_projection(4, 2.0),
        ),
        active_projections=(
            _pair_projection(2, 1.0),
            _pair_projection(4, 2.0),
        ),
        fallback_anchor=4,
        run_id="run-flow",
        recipe_hash="recipe-flow",
        producer_id="flow.provider",
        producer_revision="impl-flow",
    )

    assert presentation.status is SequencePresentationStatus.READY
    assert presentation.view_kind.value == "plot"
    assert len(presentation.series) == 1
    assert len(presentation.payload_bindings) == 1
    assert all(
        binding.input_ref == pair
        and binding.input_kind == "pair"
        and binding.matches_selection(
            SequenceSelection(
                context_digest="ctx",
                revision=1,
                run_id="run-flow",
                timeline_frame_index=4,
                input_ref=pair,
            )
        )
        for binding in presentation.payload_bindings
    )
    assert all("value" not in binding.to_dict() for binding in presentation.payload_bindings)


def test_missing_temporal_spatial_identity_is_unavailable_not_inferred():
    pair = _pair()
    projections = (
        _pair_projection(2, 1.0),
        _pair_projection(4, 2.0),
    )
    broken = tuple(
        SimpleNamespace(
            **{
                **vars(projection),
                "observations": (
                    replace(
                        projection.observations[0],
                        payload={
                            "schema_version": "flow.v1",
                            "clock_domain": "timeline_frame",
                            "units": {"magnitude": "px/frame"},
                            "magnitude": 1.0,
                        },
                    ),
                ),
            },
        )
        for projection in projections
    )

    presentation = build_sequence_output_presentation(
        _pair_schema(),
        input_ref=pair,
        viewport_projections=broken,
        active_projections=broken,
        fallback_anchor=4,
        run_id="run-flow",
        recipe_hash="recipe-flow",
        producer_id="flow.provider",
    )

    assert presentation.status is SequencePresentationStatus.UNAVAILABLE
    assert "sequence_payload_envelope_invalid" in presentation.issue_codes
    assert presentation.payload_bindings == ()
