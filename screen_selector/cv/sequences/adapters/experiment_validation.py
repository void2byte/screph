"""Read-only validation of dependencies of an immutable Sequence experiment."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.temporal.contracts import (
    TemporalProjectBinding,
    TemporalRangeBudget,
    TemporalRunSpec,
)
from screen_selector.cv.temporal.execution_recipe import (
    build_temporal_execution_recipe,
    validate_temporal_execution_recipe,
)
from screen_selector.cv.temporal.service import stable_config_hash, stable_input_snapshot_hash
from screen_selector.cv.temporal.output_schema import TemporalOutputSchema

from ..contracts import SequenceContext, SequenceScope
from ..experiment_manifest import SequenceExperimentRunRef
from .output_presentation import sequence_output_contract_mismatches
from .output_values import temporal_payload_value, typed_temporal_output_value


def _integer(value: object, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"Experiment dependency {name} must be a non-negative integer.")
    return value


def _source_ref(raw: object) -> SourceFrameRef:
    if not isinstance(raw, Mapping):
        raise ValueError("Experiment dependency source frame is missing.")
    result = SourceFrameRef.from_dict(raw)
    if result.to_dict() != dict(raw):
        raise ValueError("Experiment dependency source frame is not canonical.")
    for name in ("source_frame_ordinal", "pts_ns", "duration_ns"):
        if name in raw and type(raw[name]) is not int:
            raise ValueError("Experiment dependency source frame has an invalid numeric identity.")
    return result


def _input_snapshot(raw: Mapping) -> TemporalInputSnapshot:
    if set(raw) != {"snapshot_id", "project_ref", "project_generation", "timeline_id",
                    "timeline_revision", "entries", "source_verification", "source_catalog"}:
        raise ValueError("Experiment dependency input snapshot fields changed.")
    revision = _integer(raw["timeline_revision"], "timeline revision")
    rows = raw["entries"]
    if not isinstance(rows, list):
        raise ValueError("Experiment dependency input entries are invalid.")
    entries = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"sequence_number", "source_frame_ref", "timeline_placement"}:
            raise ValueError("Experiment dependency input entry fields changed.")
        sequence = _integer(row["sequence_number"], "sequence number")
        ref = _source_ref(row["source_frame_ref"])
        placement = None
        value = row["timeline_placement"]
        if value is not None:
            if not isinstance(value, Mapping) or set(value) != {"timeline_id", "timeline_revision", "clip_id", "timeline_frame_index", "source_frame_ref"}:
                raise ValueError("Experiment dependency placement fields changed.")
            placement = TimelinePlacement(
                value["timeline_id"], _integer(value["timeline_revision"], "placement revision"),
                value["clip_id"], _integer(value["timeline_frame_index"], "frame index"),
                _source_ref(value["source_frame_ref"]),
            )
            if placement.timeline_id != raw["timeline_id"] or placement.timeline_revision != revision:
                raise ValueError("Experiment dependency placement belongs to another timeline.")
        entries.append(TemporalInputEntry(sequence, ref, placement))
    return TemporalInputSnapshot(raw["snapshot_id"], tuple(entries), raw["timeline_id"], revision)


def validate_experiment_run(
    query,
    context: SequenceContext,
    expected: SequenceExperimentRunRef,
    *,
    selected_frame: int | None = None,
    output_kind: str = "",
) -> tuple[int, SourceFrameRef] | None:
    """Check a committed dependency through the existing scoped query only.

    Never changes project generation, reads another store or runs a processor.
    For FRAME selection the return value identifies one unique persisted input
    and observation, rather than treating an output frame as a stateless run.
    """

    run_id = expected.run_id
    query.validate_terminal_commit(run_id, required_indexes=("result_catalog", "frame_locations"))
    record = query.get_run(run_id)
    if record.status.value != "completed" or record.stale:
        raise ValueError("Experiment dependency is not an immutable completed run.")
    raw = dict(query.get_run_input_snapshot(run_id))
    config = dict(query.get_run_config(run_id))
    provenance = dict(query.get_run_provenance(run_id))
    snapshot = _input_snapshot(raw)
    if (raw["project_ref"] != context.project_ref or raw["project_generation"] != context.project_revision
            or snapshot.timeline_id != context.timeline_id
            or snapshot.timeline_revision != context.timeline_revision):
        raise ValueError("Experiment dependency belongs to another project/timeline.")
    binding = TemporalProjectBinding(raw["project_ref"], _integer(raw["project_generation"], "project generation"))
    if config.get("project_binding") != binding.to_dict():
        raise ValueError("Experiment dependency project binding changed.")
    recipe = validate_temporal_execution_recipe(config["execution_recipe"])
    implementation = recipe["implementation_provenance"]
    if not isinstance(implementation, Mapping) or any(provenance.get(key) != value for key, value in implementation.items()):
        raise ValueError("Experiment dependency implementation provenance changed.")
    spec = TemporalRunSpec(
        run_id=run_id, processor_id=config["processor_id"], input_snapshot=snapshot,
        params=config["params"], gap_policy=config["gap_policy"], scope=config["scope"],
        parameter_revision=config["parameter_revision"], direction=config["direction"],
        stride=config["stride"], processing_scale=config["processing_scale"],
        pre_roll_frames=config["pre_roll_frames"], post_roll_frames=config["post_roll_frames"],
        execution_definition=config["execution_definition"], project_binding=binding,
        authored_recipe_digest=config["authored_recipe_digest"], compiled_plan_digest=config["compiled_plan_digest"],
        capability_plan=config["capability_plan"], budget=TemporalRangeBudget(**config["budget"]),
        source_verification=raw["source_verification"], source_catalog=raw["source_catalog"],
    )
    input_hash = stable_input_snapshot_hash(spec)
    # Hash the bytes' decoded value as well: dataclass normalisation is not a
    # licence to accept additional fields or a modified input ordering.
    raw_hash = hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    config_hash = stable_config_hash(spec, dict(implementation))
    restored_recipe = build_temporal_execution_recipe(spec, input_snapshot_hash=input_hash, execution_provenance=implementation)
    if (input_hash != raw_hash or input_hash != expected.input_snapshot_hash
            or input_hash != record.input_snapshot_hash or snapshot.snapshot_id != record.input_snapshot_id
            or config_hash != record.config_hash or config_hash != expected.config_hash
            or restored_recipe != recipe or recipe["recipe_hash"] != expected.recipe_hash
            or config.get("execution_recipe_hash") != expected.recipe_hash
            or spec.processor_id != record.processor_id or spec.processor_id != expected.processor_id
            or str(provenance.get("implementation_id") or "") != expected.implementation_id
            or str(provenance.get("runtime_id") or "") != expected.runtime_id
            or spec.authored_recipe_digest != expected.authored_recipe_digest
            or spec.compiled_plan_digest != expected.compiled_plan_digest):
        raise ValueError("Experiment dependency input/config/recipe/provenance identity changed.")
    if selected_frame is None:
        return None
    frame = _integer(selected_frame, "selected frame")
    matches = tuple(entry for entry in snapshot.entries if entry.timeline_placement is not None
                    and entry.timeline_placement.timeline_frame_index == frame)
    if len(matches) != 1:
        raise ValueError("Experiment frame has no unique frozen input entry.")
    selected = matches[0]
    projections = query.project_to_timeline(run_id, timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision, start_frame=frame, end_frame=frame,
        max_points=None, require_indexed=True)
    if len(projections) != 1:
        raise ValueError("Experiment frame has no unique persisted projection.")
    projection = projections[0]
    if projection.timeline_frame_index != frame or projection.sequence_number != selected.sequence_number or projection.issue_codes:
        raise ValueError("Experiment frame projection identity changed.")
    observations = tuple(item for item in projection.observations if item.output_kind == output_kind)
    if len(observations) != 1:
        raise ValueError("Experiment frame has no unique persisted output observation.")
    observation = observations[0]
    if (observation.sequence_number != selected.sequence_number or observation.source_frame_ref != selected.source_frame_ref
            or observation.empty or observation.pending):
        raise ValueError("Experiment frame observation does not match its frozen input.")
    schemas = tuple(TemporalOutputSchema.from_mapping(item) for item in provenance.get("output_schemas", ()))
    matching_schemas = tuple(item for item in schemas if item.output_kind == output_kind)
    if (len(matching_schemas) != 1 or not isinstance(observation.payload, Mapping)
            or sequence_output_contract_mismatches(matching_schemas[0], observation.payload, observation_empty=False)):
        raise ValueError("Experiment frame observation does not match its persisted output schema.")
    for field in matching_schemas[0].fields:
        value, present = temporal_payload_value(observation.payload, field.path)
        if not present:
            if field.required:
                raise ValueError("Experiment frame observation has a missing required field.")
        else:
            typed_temporal_output_value(field, value)
    return selected.sequence_number, selected.source_frame_ref


def experiment_origin_context(manifest, *, source_frame_count=None):
    selected = manifest.selected_input
    count = max(selected.end_frame + 1, source_frame_count or 0)
    return SequenceContext(project_ref=manifest.project_ref, project_revision=manifest.project_revision,
        timeline_id=manifest.timeline_id, timeline_revision=manifest.timeline_revision,
        source_frame_count=count, scope=SequenceScope(0, count - 1, selected.anchor_frame))


def validate_manifest_run(query, manifest, run_id):
    """Check exact ref membership and every persisted schema on historical reads."""
    expected = next((item for item in (manifest.baseline, manifest.candidate) if item.run_id == run_id), None)
    if expected is None:
        raise LookupError("Run is not a member of this experiment.")
    selected = manifest.selected_input
    validate_experiment_run(query, experiment_origin_context(manifest), expected,
        selected_frame=selected.anchor_frame if selected.input_kind == "frame" else None,
        output_kind=selected.output_kind)
    snapshot = _input_snapshot(query.get_run_input_snapshot(run_id))
    for frame in {selected.start_frame, selected.end_frame, selected.anchor_frame}:
        if sum(entry.timeline_placement is not None
               and entry.timeline_placement.timeline_frame_index == frame
               for entry in snapshot.entries) != 1:
            raise ValueError("Experiment selection has no unique frozen input endpoint.")
    provenance = query.get_run_provenance(run_id)
    raw_schemas = provenance.get("output_schemas")
    if not isinstance(raw_schemas, (list, tuple)):
        raise ValueError("Experiment dependency output schemas are missing.")
    schemas = tuple(TemporalOutputSchema.from_mapping(item) for item in raw_schemas)
    if len(schemas) != len(manifest.output_contracts) or len({item.output_kind for item in schemas}) != len(schemas):
        raise ValueError("Experiment dependency output schema set changed.")
    for contract in manifest.output_contracts:
        schema = next((item for item in schemas if item.output_kind == contract.output_kind), None)
        if schema is None:
            raise ValueError("Experiment dependency output schema is missing.")
        digest = hashlib.sha256(json.dumps(schema.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        if digest != contract.schema_digest:
            raise ValueError("Experiment dependency output schema hash changed.")
