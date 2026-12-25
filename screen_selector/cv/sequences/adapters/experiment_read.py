"""Historical experiment reads retain their frozen context and never actuate."""

from __future__ import annotations

from dataclasses import dataclass, replace

from screen_selector.cv.temporal.immutable_read import (
    ImmutableTemporalFileReadSource, ImmutableTemporalReadAuthority,
    immutable_file_read_operation,
)
from ..contracts import (
    SequenceExperimentParameterComparison, SequenceExperimentReadPresentation,
    SequenceFramePairRef, SequenceInputAnchorRole,
    SequencePresentationStatus, SequenceSelection, SequenceTimelineSampleRef, SequenceWindowRef,
)
from ..experiment_manifest import SequenceExperimentManifest
from .experiment import SequenceExperimentAdapter


@dataclass(frozen=True, slots=True)
class SequenceExperimentReadScope:
    manifest: SequenceExperimentManifest
    authority: ImmutableTemporalReadAuthority
    live_context_digest: str


@dataclass(frozen=True, slots=True)
class SequenceExperimentFileReadRequest:
    """Worker input: exact immutable evidence and identity, without GUI owners."""

    request_id: str
    manifest: SequenceExperimentManifest
    source: ImmutableTemporalFileReadSource
    live_context_digest: str

    def __post_init__(self):
        if not self.request_id or not self.live_context_digest:
            raise ValueError("Experiment file read requires request and context identities.")
        if type(self.source) is not ImmutableTemporalFileReadSource:
            raise TypeError("Experiment file read requires an owner-issued source.")
        if self.source.run_ids != (self.manifest.baseline.run_id, self.manifest.candidate.run_id):
            raise ValueError("Experiment file read source does not match its exact A/B refs.")


def read_saved_experiment_file(request: SequenceExperimentFileReadRequest, cancel_event):
    """Worker entry: no DataManager, Qt object, live binding or authority callback."""
    from .experiment_validation import validate_manifest_run
    from .temporal_store_query import SequenceResultQueryAdapter

    def validate_run(query, run_id):
        validate_manifest_run(query, request.manifest, run_id)

    with immutable_file_read_operation(request.source, validate_run, cancel_event=cancel_event) as raw:
        query = SequenceResultQueryAdapter(raw, require_output_schema_presentation=True)
        result = _read_projection(request.manifest, query)
    return result


def read_saved_experiment(scope: SequenceExperimentReadScope, live_query):
    scope.authority.assert_current()
    # Nothing is published until full final validation and read-back succeed.
    with live_query.immutable_experiment_operation(scope.authority) as query:
        result = _read_projection(scope.manifest, query)
    return result


def _read_projection(manifest, query):
    selected = manifest.selected_input
    context = query.experiment_origin_context(manifest)
    sample_ref = lambda index: SequenceTimelineSampleRef(context.digest, context.timeline_id, context.timeline_revision, index)
    if selected.input_kind == "frame":
        input_ref = sample_ref(selected.anchor_frame)
    elif selected.input_kind == "pair":
        role = SequenceInputAnchorRole.REFERENCE if selected.anchor_frame == selected.start_frame else SequenceInputAnchorRole.TARGET
        input_ref = SequenceFramePairRef(sample_ref(selected.start_frame), sample_ref(selected.end_frame), role)
    else:
        # The durable contract owns exact bounds; this uses the existing window DTO.
        input_ref = SequenceWindowRef(sample_ref(selected.start_frame), sample_ref(selected.end_frame), sample_ref(selected.anchor_frame),
            selected.start_frame, selected.end_frame)
    selection = SequenceSelection(context.digest, 0, run_id=manifest.candidate.run_id,
        timeline_frame_index=selected.anchor_frame, output_kind=selected.output_kind, input_ref=input_ref)
    adapter = SequenceExperimentAdapter(query)
    baseline_ref = adapter.pin_baseline(context, manifest.baseline.run_id)
    comparison = adapter.compare_runs(context, baseline_ref, manifest.candidate.run_id)
    candidate = query.query_context_presentation(context, manifest.candidate.run_id, selection=selection)
    baseline = query.query_context_presentation(context, manifest.baseline.run_id,
        selection=replace(selection, run_id=manifest.baseline.run_id))
    sample = adapter.compare_selected_input(context, baseline_ref, comparison, selection, candidate)
    ready = (comparison.status is SequencePresentationStatus.READY and sample is not None
             and sample.status is SequencePresentationStatus.READY)
    if not ready:
        raise ValueError("Saved experiment dependencies do not provide a ready exact comparison.")
    baseline_params = query.get_context_run_parameters(context, manifest.baseline.run_id)
    candidate_params = query.get_context_run_parameters(context, manifest.candidate.run_id)
    parameters = tuple(SequenceExperimentParameterComparison(
        name, baseline_params.get(name), candidate_params.get(name))
        for name in sorted(baseline_params.keys() | candidate_params.keys()))
    return SequenceExperimentReadPresentation(experiment_id=manifest.experiment_id,
        status=SequencePresentationStatus.READY, origin_context=context,
        baseline_presentation=baseline, candidate_presentation=candidate,
        comparison=comparison, sample_comparison=sample, parameters=parameters)
