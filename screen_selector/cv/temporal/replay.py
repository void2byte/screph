"""Saved offline run replay, with an atomic executable artifact publication."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from project_core.storage import ArtifactStore
from screen_selector.capture.application.frozen_source_catalog import (
    FrozenSourceError, canonical_bytes, checkpoint, create_frozen_reader,
    digest, validate_source_catalog, verify_source_objects,
)
from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from .contracts import TemporalProjectBinding, TemporalRangeBudget, TemporalRunSpec
from .execution_recipe import validate_temporal_execution_recipe
from .processor_resolver import resolve_temporal_processor
from .service import TemporalRunService, stable_config_hash, stable_input_snapshot_hash

REPLAY_SCHEMA = "screph.temporal.replay_artifact.v1"
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
PROGRAM_BYTES = b'''"""Execute the exact frozen Screph CV sequence; no GUI or input actuation."""
import argparse
from pathlib import Path
from automation_runtime import replay_project_cv_sequence

parser = argparse.ArgumentParser()
parser.add_argument("--result-store", required=True)
args = parser.parse_args()
receipt = replay_project_cv_sequence(
    Path(__file__).with_name("manifest.json"), result_store=args.result_store,
)
print(receipt.to_json())
'''
# The editable outer driver calls a separately verified frozen recipe closure.
WORKING_PROGRAM_BYTES = PROGRAM_BYTES.replace(
    b'Path(__file__).with_name("manifest.json")',
    b'Path(__file__).parent / "recipe" / "manifest.json"',
)


class TemporalReplayError(ValueError):
    pass


@dataclass(frozen=True)
class TemporalReplayArtifactReceipt:
    artifact_id: str
    artifact_ref: str
    manifest_path: str
    program_path: str
    artifact_digest: str
    original_run_id: str
    recipe_digest: str
    compiled_plan_digest: str
    source_catalog_digest: str
    status: str = "ready"

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class TemporalReplayReceipt:
    run_id: str
    original_run_id: str
    result_store: str
    status: str
    input_snapshot_hash: str
    source_catalog_digest: str
    authored_recipe_digest: str
    compiled_plan_digest: str
    coverage: dict

    def to_json(self):
        return canonical_bytes(asdict(self)).decode("utf-8")


def _restore_run_spec(snapshot_payload, recipe, run_id):
    if not snapshot_payload.get("source_catalog"):
        raise TemporalReplayError("replay_source_catalog_missing")
    if set(snapshot_payload) != {"snapshot_id", "project_ref", "project_generation", "timeline_id",
                                 "timeline_revision", "entries", "source_verification", "source_catalog"}:
        raise TemporalReplayError("replay_input_snapshot_fields")
    entries = []
    for row in snapshot_payload["entries"]:
        if set(row) != {"sequence_number", "source_frame_ref", "timeline_placement"}:
            raise TemporalReplayError("replay_input_entry_fields")
        source_ref = SourceFrameRef.from_dict(row["source_frame_ref"])
        raw = row["timeline_placement"]
        placement = None
        if raw is not None:
            if set(raw) != {"timeline_id", "timeline_revision", "clip_id", "timeline_frame_index", "source_frame_ref"}:
                raise TemporalReplayError("replay_timeline_placement_fields")
            placement = TimelinePlacement(raw["timeline_id"], raw["timeline_revision"], raw["clip_id"],
                                          raw["timeline_frame_index"], SourceFrameRef.from_dict(raw["source_frame_ref"]))
        entries.append(TemporalInputEntry(row["sequence_number"], source_ref, placement))
    snapshot = TemporalInputSnapshot(snapshot_payload["snapshot_id"], tuple(entries),
                                     snapshot_payload["timeline_id"], snapshot_payload["timeline_revision"])
    catalog = snapshot_payload["source_catalog"]
    if not catalog:
        raise TemporalReplayError("replay_source_catalog_missing")
    validate_source_catalog(catalog, snapshot)
    source = recipe["source"]
    if (source.get("source_catalog") != catalog
            or source["input_snapshot_id"] != snapshot.snapshot_id
            or source["timeline_id"] != snapshot.timeline_id
            or source["timeline_revision"] != snapshot.timeline_revision
            or source["frame_count"] != len(snapshot.entries)
            or source["source_verification"] != snapshot_payload["source_verification"]
            or source["project_ref"] != snapshot_payload["project_ref"]
            or source["project_generation"] != snapshot_payload["project_generation"]):
        raise TemporalReplayError("replay_recipe_source_mismatch")
    execution = recipe["execution"]
    binding = (TemporalProjectBinding(source["project_ref"], source["project_generation"])
               if source["project_ref"] else None)
    spec = TemporalRunSpec(
        run_id=run_id, processor_id=recipe["processor_id"], input_snapshot=snapshot,
        params=recipe["provider_params"], gap_policy=execution["gap_policy"], scope=execution["scope"],
        parameter_revision=execution["parameter_revision"], direction=execution["direction"],
        source_verification=source["source_verification"], stride=execution["stride"],
        processing_scale=execution["processing_scale"], pre_roll_frames=execution["pre_roll_frames"],
        post_roll_frames=execution["post_roll_frames"], execution_definition=execution["definition"],
        project_binding=binding, authored_recipe_digest=execution["authored_recipe_digest"],
        compiled_plan_digest=execution["compiled_plan_digest"], capability_plan=execution["capability_plan"],
        budget=TemporalRangeBudget(**execution["budget"]), source_catalog=catalog,
    )
    if spec.scope == "live" or stable_input_snapshot_hash(spec) != source["input_snapshot_hash"]:
        raise TemporalReplayError("replay_input_snapshot_hash_mismatch")
    return spec


def _validate_manifest(value):
    manifest = json.loads(canonical_bytes(value))
    if set(manifest) != {"schema_version", "original_run_id", "input_snapshot", "recipe", "config_hash",
                         "program_sha256", "artifact_digest"}:
        raise TemporalReplayError("replay_manifest_fields")
    body = dict(manifest)
    declared = body.pop("artifact_digest")
    if (manifest["schema_version"] != REPLAY_SCHEMA or declared != digest(body)
            or manifest["program_sha256"] != hashlib.sha256(PROGRAM_BYTES).hexdigest()):
        raise TemporalReplayError("replay_manifest_integrity")
    recipe = validate_temporal_execution_recipe(manifest["recipe"])
    spec = _restore_run_spec(manifest["input_snapshot"], recipe, manifest["original_run_id"])
    if stable_config_hash(spec, recipe["implementation_provenance"]) != manifest["config_hash"]:
        raise TemporalReplayError("replay_config_hash_mismatch")
    return manifest, spec


def prepare_temporal_replay(query_service, run_id, *, source_store_root, artifact_store,
                            cancellation=None, deadline=None):
    """Publish a fixed program and its exact closure; destination is host-owned."""
    checkpoint(cancellation, deadline)
    record = query_service.get_run(run_id)
    if record.status.value != "completed" or record.stale:
        raise TemporalReplayError("replay_run_not_completed")
    query_service.validate_terminal_commit(run_id)
    config = dict(query_service.get_run_config(run_id))
    recipe = config.get("execution_recipe")
    if not isinstance(recipe, dict) or config.get("execution_recipe_hash") != recipe.get("recipe_hash"):
        raise TemporalReplayError("replay_recipe_missing_or_changed")
    snapshot = dict(query_service.get_run_input_snapshot(run_id))
    manifest = {"schema_version": REPLAY_SCHEMA, "original_run_id": run_id,
                "input_snapshot": snapshot, "recipe": recipe, "config_hash": record.config_hash,
                "program_sha256": hashlib.sha256(PROGRAM_BYTES).hexdigest()}
    manifest["artifact_digest"] = digest(manifest)
    manifest, spec = _validate_manifest(manifest)
    if stable_input_snapshot_hash(spec) != record.input_snapshot_hash or spec.processor_id != record.processor_id:
        raise TemporalReplayError("replay_run_identity_mismatch")
    source_store = ArtifactStore(source_store_root)
    verify_source_objects(dict(spec.source_catalog), source_store, cancellation=cancellation, deadline=deadline)
    artifact_id = manifest["artifact_digest"]
    prefix = f"replay/{artifact_id}"

    def publish(ref, raw):
        checkpoint(cancellation, deadline)
        if not artifact_store.has_artifact(ref):
            artifact_store.write_bytes(ref, raw, producer="cv.temporal.replay")
        if artifact_store.read_bytes(ref, max_bytes=len(raw)) != raw:
            raise TemporalReplayError("replay_publication_readback_failed")
        checkpoint(cancellation, deadline)

    for asset in spec.source_catalog["assets"]:
        for member in asset["members"]:
            raw = source_store.read_bytes(member["artifact_ref"], max_bytes=member["size_bytes"])
            if hashlib.sha256(raw).hexdigest() != member["sha256"]:
                raise TemporalReplayError("replay_source_content_mismatch")
            publish(f"{prefix}/{member['artifact_ref']}", raw)
    publish(f"{prefix}/program.py", PROGRAM_BYTES)
    # One immutable manifest is the publication point; no receipt exists before it.
    raw = canonical_bytes(manifest)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise TemporalReplayError("replay_manifest_byte_budget")
    publish(f"{prefix}/manifest.json", raw)
    return TemporalReplayArtifactReceipt(
        artifact_id, f"{prefix}/manifest.json", str(artifact_store.resolve_ref(f"{prefix}/manifest.json")),
        str(artifact_store.resolve_ref(f"{prefix}/program.py")), artifact_id, run_id,
        recipe["recipe_hash"], spec.compiled_plan_digest, spec.source_catalog["catalog_sha256"],
    )


def replay_temporal_artifact(manifest_path, *, result_store, cancellation=None):
    """Execute effective saved input once, with fresh state and the existing runner."""
    checkpoint(cancellation)
    path = Path(manifest_path).absolute()
    store = ArtifactStore(path.parent)
    raw = store.read_bytes(path.name, max_bytes=MAX_MANIFEST_BYTES)
    manifest, original_spec = _validate_manifest(json.loads(raw))
    if store.read_bytes("program.py", max_bytes=len(PROGRAM_BYTES)) != PROGRAM_BYTES:
        raise TemporalReplayError("replay_program_integrity")
    verify_source_objects(dict(original_spec.source_catalog), store, cancellation=cancellation)
    destination = Path(result_store).absolute()
    if destination.resolve().is_relative_to(path.parent.resolve()) or path.parent.resolve().is_relative_to(destination.resolve()):
        raise TemporalReplayError("replay_result_store_overlaps_artifact")
    from screen_selector.cv.providers.registry import build_default_temporal_provider_registry
    resolved = resolve_temporal_processor(
        provider_id=original_spec.processor_id, execution_definition=dict(original_spec.execution_definition),
        compiled_plan_digest=original_spec.compiled_plan_digest,
        provider_registry=build_default_temporal_provider_registry(), scope=original_spec.scope,
        params=dict(original_spec.params), gap_policy=original_spec.gap_policy,
        direction=original_spec.direction, capability_plan=dict(original_spec.capability_plan),
    )
    if resolved.processor.processor_id != original_spec.processor_id:
        raise TemporalReplayError("replay_processor_identity_mismatch")
    prepare = getattr(resolved.processor, "prepare_execution", None)
    if callable(prepare):
        prepare(original_spec)
    if canonical_bytes(dict(getattr(resolved.processor, "execution_provenance", {}) or {})) != canonical_bytes(
            manifest["recipe"]["implementation_provenance"]):
        raise TemporalReplayError("replay_implementation_provenance_mismatch")
    output = ArtifactStore(destination)
    # Persist the exact input closure with the fresh run, so replay can itself be exported.
    for asset in original_spec.source_catalog["assets"]:
        for member in asset["members"]:
            ref = member["artifact_ref"]
            if not output.has_artifact(ref):
                output.write_file(ref, store.resolve_ref(ref), expected_source_digest="sha256:" + member["sha256"],
                                  max_bytes=member["size_bytes"], producer="cv.temporal.replay")
    checkpoint(cancellation)
    spec = replace(original_spec, run_id=f"replay_{uuid4().hex}")
    reader = create_frozen_reader(dict(spec.source_catalog), output)
    run_store = TemporalRunStoreService(destination)
    service = TemporalRunService(run_store)
    outcome = service.execute(run_spec=spec, reader=reader,
                              read_spec=TemporalReadSpec(spec.input_snapshot, reader.implementation_id),
                              processor=resolved.processor, cancellation=cancellation)
    record = run_store.query_service().get_run(outcome.run_id)
    return TemporalReplayReceipt(outcome.run_id, manifest["original_run_id"], str(destination),
                                 outcome.status.value, record.input_snapshot_hash,
                                 spec.source_catalog["catalog_sha256"], spec.authored_recipe_digest,
                                 spec.compiled_plan_digest, asdict(record.coverage))


def read_temporal_replay_files(manifest_path, *, expected_digest, cancellation=None, deadline=None):
    """Read a verified bounded Code working-copy closure without executing CV."""
    checkpoint(cancellation, deadline)
    path = Path(manifest_path).absolute()
    store = ArtifactStore(path.parent)
    raw = store.read_bytes(path.name, max_bytes=MAX_MANIFEST_BYTES)
    manifest, spec = _validate_manifest(json.loads(raw))
    if manifest["artifact_digest"] != expected_digest:
        raise TemporalReplayError("replay_working_copy_receipt_mismatch")
    program = store.read_bytes("program.py", max_bytes=len(PROGRAM_BYTES))
    if program != PROGRAM_BYTES:
        raise TemporalReplayError("replay_program_integrity")
    members = {member["artifact_ref"]: member for asset in spec.source_catalog["assets"] for member in asset["members"]}
    if len(members) + 2 > 512 or sum(member["size_bytes"] for member in members.values()) + len(raw) + len(program) > 64 * 1024 * 1024:
        raise TemporalReplayError("replay_working_copy_budget")
    verify_source_objects(dict(spec.source_catalog), store, cancellation=cancellation, deadline=deadline)
    files = {"manifest.json": raw, "program.py": program}
    for ref, member in members.items():
        checkpoint(cancellation, deadline)
        data = store.read_bytes(ref, max_bytes=member["size_bytes"])
        if len(data) != member["size_bytes"] or hashlib.sha256(data).hexdigest() != member["sha256"]:
            raise TemporalReplayError("replay_source_content_mismatch")
        files[ref] = data
    checkpoint(cancellation, deadline)
    return files
