"""Read-only assertions. Ground truth is never supplied to the CV processor."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, fields, is_dataclass
from enum import Enum

from screen_selector.cv.temporal.processors.scene_boundary import (
    NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION, NativeSceneDifferenceProcessor,
)
from .fixture import COUNT

PROVIDER = NativeSceneDifferenceProcessor.processor_id


class SequenceDemoOwnerGap(RuntimeError):
    """A production owner cannot meet the lesson's acceptance contract."""


def presentation_evidence(value):
    """Project immutable presentation DTOs into independent JSON evidence."""
    if isinstance(value, Enum):
        return presentation_evidence(value.value)
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: presentation_evidence(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: presentation_evidence(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [presentation_evidence(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError(f"Unsupported sequence presentation evidence: {type(value).__name__}")


def verify_observations(samples, frozen, *, expected_boundaries):
    if len(samples) != COUNT or len(frozen.entries) != COUNT:
        raise AssertionError("Sequence must publish all thirteen samples, including boundary=false")
    rows = []
    for index, (sample, entry) in enumerate(zip(samples, frozen.entries, strict=True)):
        observations = tuple(item for item in sample.observations if item.output_kind == "scene_boundary")
        if sample.timeline_frame_index != index or sample.sequence_number != index or len(observations) != 1:
            raise AssertionError("Duplicate, missing or reordered scene sample")
        observation = observations[0]
        typed = observation.typed_values
        if (typed.get("schema_version") != NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION
                or typed.get("issue_codes") or typed.get("truncated")):
            raise AssertionError("Scene result has an incomplete or unexpected output schema")
        values = {field["path"]: field["value"] for field in typed["fields"]}
        if (observation.source_frame_ref != entry.source_frame_ref or observation.empty
                or type(values.get("boundary")) is not bool or type(values.get("score")) not in (int, float)):
            raise AssertionError("Scene result lost its exact SourceFrameRef or typed values")
        rows.append(dict(index=index, boundary=values["boundary"], score=values["score"],
                         source_frame_ref=entry.source_frame_ref.to_dict()))
    detected = [row["index"] for row in rows if row["boundary"]]
    if detected != list(expected_boundaries):
        raise AssertionError(f"Actual scene boundaries {detected}; expected {list(expected_boundaries)}")
    if any(rows[index]["score"] < .35 for index in (4, 9)):
        raise AssertionError("The missed cut must exceed the unchanged detection threshold")
    return rows


def verify_run(detail, samples, frozen, config, *, gap, expected_boundaries):
    if (detail.processor_id != PROVIDER or detail.status != "completed" or detail.stale
            or detail.execution_scope != "offline_range" or not detail.recipe_hash
            or not detail.config_hash or not detail.input_snapshot_hash):
        raise AssertionError("Scene lesson requires an immutable, completed native run")
    if dict(config["params"]) != {"threshold": .35, "minimum_gap": gap}:
        raise AssertionError("Native owner ran different parameters")
    if (config["direction"] != "forward" or config["stride"] != 1
            or config["processing_scale"] != 1.0 or config["execution_recipe_hash"] != detail.recipe_hash):
        raise AssertionError("Native owner ran a different recipe")
    return dict(detail=asdict(detail), config=dict(config),
                observations=verify_observations(samples, frozen, expected_boundaries=expected_boundaries))


def verify_pair(baseline, candidate):
    a, b = baseline["detail"], candidate["detail"]
    equal = ("processor_id", "project_ref", "timeline_id", "timeline_revision", "input_snapshot_hash")
    if a["run_id"] == b["run_id"] or any(a[key] != b[key] for key in equal):
        raise AssertionError("A/B must be different runs on exactly the same frozen input")
    if a["config_hash"] == b["config_hash"] or a["recipe_hash"] == b["recipe_hash"]:
        raise AssertionError("A/B parameter change was not reflected in the saved recipe")
    pa, pb = baseline["config"]["params"], candidate["config"]["params"]
    if {key for key in pa.keys() | pb.keys() if pa.get(key) != pb.get(key)} != {"minimum_gap"}:
        raise AssertionError("A/B changed more than minimum_gap")
    for key in ("project_binding", "direction", "stride", "processing_scale", "pre_roll_frames", "post_roll_frames", "gap_policy", "scope"):
        if baseline["config"].get(key) != candidate["config"].get(key):
            raise AssertionError("A/B changed an execution setting")
    for left, right in zip(baseline["observations"], candidate["observations"], strict=True):
        if left["source_frame_ref"] != right["source_frame_ref"] or left["score"] != right["score"]:
            raise AssertionError("A/B changed input pixels or difference scores")
    return dict(baseline_run_id=a["run_id"], candidate_run_id=b["run_id"],
                input_snapshot_hash=a["input_snapshot_hash"], changed_parameter="minimum_gap")


def verify_experiment(manifest, baseline, candidate):
    verify_pair(baseline, candidate)
    for ref, run in ((manifest.baseline, baseline), (manifest.candidate, candidate)):
        for name in ("run_id", "processor_id", "input_snapshot_hash", "config_hash", "recipe_hash",
                     "implementation_id", "runtime_id", "authored_recipe_digest", "compiled_plan_digest"):
            if getattr(ref, name) != run["detail"][name]:
                raise AssertionError(f"Experiment {name} does not match the completed run")
    if manifest.selected_input.anchor_frame != 9:
        raise AssertionError("Experiment must compare the independently annotated second cut")
    if not any(item.schema_version == NATIVE_SCENE_BOUNDARY_SCHEMA_VERSION for item in manifest.output_contracts):
        raise AssertionError("Experiment lost the native scene output schema")
    return manifest.to_dict()


def verify_boundary_markers(lanes, observations):
    boundary = next((lane for lane in lanes if lane.path == "boundary"), None)
    expected = [(row["index"], row["boundary"]) for row in observations]
    actual = [] if boundary is None else [(point.timeline_frame_index, point.value) for point in boundary.points]
    if actual != expected or any(type(value) is not bool for _, value in actual):
        raise AssertionError("Native boundary markers do not represent every persisted Boolean decision")
    return [frame for frame, value in actual if value]


def verify_saved_read(read, manifest, receipts):
    if (read.status.value != "ready" or read.experiment_id != manifest.experiment_id
            or read.origin_context.project_revision != manifest.project_revision):
        raise AssertionError("Reopened presentation does not identify the saved experiment")
    parameters = {row.name: (row.baseline_value, row.candidate_value) for row in read.parameters}
    if parameters != {"threshold": (.35, .35), "minimum_gap": (8, 3)}:
        raise AssertionError("Readonly presentation does not publish the persisted A/B settings")
    for label, result in (("A", read.baseline_presentation), ("B", read.candidate_presentation)):
        observation = receipts[label]["observations"][9]
        if (result is None or result.status.value != "ready"
                or result.run_id != receipts[label]["detail"]["run_id"]
                or len(result.active_observations) != 1
                or result.active_observations[0].source_frame_ref.to_dict() != observation["source_frame_ref"]):
            raise AssertionError("Readonly presentation lost its exact selected SourceFrameRef")
        # The table describes the selected frame; plots retain the bounded
        # sequence viewport, including every persisted boundary decision.
        verify_boundary_markers(result.output_presentation.boolean_lanes, receipts[label]["observations"])
    comparison = read.sample_comparison
    boundary = next((row for row in comparison.values if row.column.path == "boundary"), None)
    score = next((row for row in comparison.values if row.column.path == "score"), None)
    if (comparison.status.value != "ready" or comparison.anchor_frame != 9
            or boundary is None or boundary.baseline_value is not False or boundary.candidate_value is not True):
        raise AssertionError("Reopened comparison lost the boundary decision change")
    if (score is None or score.baseline_value != receipts["A"]["observations"][9]["score"]
            or score.candidate_value != receipts["B"]["observations"][9]["score"]
            or score.baseline_value != score.candidate_value):
        raise AssertionError("Reopened comparison changed the original difference score")
    return parameters


def require_reachable_runs(manifest, query, frozen, *, boundary_frames):
    """Read both complete runs through a newly issued bounded owner reader."""
    from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
    results = SequenceResultQueryAdapter(query, require_output_schema_presentation=True)
    receipts = {}
    for label, ref, gap, boundaries in (
        ("A", manifest.baseline, 8, boundary_frames[:1]),
        ("B", manifest.candidate, 3, boundary_frames),
    ):
        try:
            query.validate_terminal_commit(ref.run_id)
            config = query.get_run_config(ref.run_id)
            inputs = query.get_run_input_snapshot(ref.run_id)
            context = results.experiment_origin_context(manifest)
            if len(inputs["entries"]) != COUNT or context.source_frame_count != COUNT:
                raise AssertionError("Reopened dependent input range is incomplete")
            detail = results.get_context_run_detail(context, ref.run_id)
            samples = results.query_context_observation_window(context, ref.run_id,
                start_frame=0, end_frame=COUNT - 1, output_kind="scene_boundary")
            receipts[label] = verify_run(detail, samples, frozen, config,
                                         gap=gap, expected_boundaries=boundaries)
        except Exception as error:
            raise SequenceDemoOwnerGap(
                f"sequence_experiment_run_dependency_unavailable: {ref.run_id}: {error}"
            ) from error
    verify_experiment(manifest, receipts["A"], receipts["B"])
    return receipts
