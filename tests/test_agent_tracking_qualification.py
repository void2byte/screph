"""Independent, bounded real-sequence qualification; no model is invoked.

Set SCREPH_TRACKING_FIXTURE to a ten-frame prepared input/sequence.json and
SCREPH_TRACKING_EVIDENCE to retain the immutable run/program evidence. The
first-frame seed below was authored from LASIESTA O_CL_01-170 pixels before
reading its evaluator-only oracle. Scores never tune this seed or a recipe.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from application_test_lab.journeys.sequence_agent_fixture import (
    _iou, _source_box_contract, evaluate_sequence_tracking,
    flatten_observations, materialize_sequence_fixture,
)
from application_test_lab.journeys.sequence_program_execution import run_published_sequence_program
from project_core.storage import ArtifactStore
from screen_selector.capture.application.frozen_source_catalog import create_frozen_reader, freeze_source_catalog
from screen_selector.capture.application.temporal_reader import TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.source_fingerprint import fingerprint_folder_members
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.providers.registry import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.contracts import SequenceContext, SequenceScope
from screen_selector.cv.temporal.contracts import TemporalProjectBinding, TemporalRunSpec
from screen_selector.cv.temporal.processor_resolver import resolve_temporal_processor
from screen_selector.cv.temporal.replay import prepare_temporal_replay
from screen_selector.cv.temporal.runner import TemporalCancellationToken
from screen_selector.cv.temporal.service import TemporalRunService


ROOT = Path(__file__).resolve().parents[1]
SEED = [133, 177, 219, 111]
PROVIDER = "screph.opencv.tracker_mil.v1"


def _save(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture
def real_tracking(tmp_path):
    manifest = Path(os.environ.get("SCREPH_TRACKING_FIXTURE", str(
        ROOT / ".tmp-py/agent-comprehensive-20260930/fixture/input/sequence.json")))
    if not manifest.is_file():
        pytest.skip("Independent ten-frame LASIESTA qualification fixture is not installed")
    metadata = json.loads(manifest.read_bytes())
    assert len(metadata["frame_paths"]) == 10, "Tracking qualification takes at most ten frames"
    assert metadata["original_indices"] == list(range(170, 180)), "The visible seed belongs to LASIESTA frame 170"
    directory = Path(os.environ.get("SCREPH_TRACKING_EVIDENCE", str(tmp_path))) / ("run-" + uuid4().hex[:8])
    directory.mkdir(parents=True)
    # This receipt is persisted before input execution or evaluator access.
    _save(directory / "authored-seed.json", {"source": "LASIESTA O_CL_01-170",
        "bbox": SEED, "coordinate_space": "source_image_px", "source_size": [352, 288],
        "authoring": "Visual first-frame pixels; evaluator not read", "model_invoked": False})
    fixture = materialize_sequence_fixture(manifest, directory)
    registry = build_default_temporal_provider_registry()
    _save(directory / "runtime-readiness.json", [{"provider_id": descriptor.provider_id,
        "available": descriptor.available, "capability": descriptor.capability.to_dict()}
        for descriptor in registry.descriptors() if "tracker_" in descriptor.provider_id])
    if not registry.descriptor(PROVIDER).available:
        pytest.skip("Actual OpenCV MIL unavailable; no backend substitution")
    paths = tuple(str(path) for path in fixture.frame_paths)
    fingerprint = fingerprint_folder_members(paths, root=fixture.frame_paths[0].parent)
    source = MediaSourceSpec("image_folder", str(fixture.frame_paths[0].parent),
        asset_id="lasie-sta-car", asset_revision_id=fixture.input_sha256, clip_id="car-clip",
        resolved_frame_paths=paths, frame_count=10, fingerprint_algorithm=fingerprint.algorithm,
        fingerprint_digest=fingerprint.digest, fingerprint_size_bytes=fingerprint.size_bytes,
        fingerprint_modified_ns=fingerprint.modified_ns, fingerprint_verification_level="content_sha256")
    entries = []
    for index in range(10):
        ref = SourceFrameRef(source.asset_id, source.asset_revision_id, index)
        entries.append(TemporalInputEntry(index, ref, TimelinePlacement("car-timeline", 1, source.clip_id, index, ref)))
    snapshot = TemporalInputSnapshot("lasie-sta-ten-frame", tuple(entries), "car-timeline", 1)
    store = TemporalRunStoreService(directory / "owner-results")
    catalog = freeze_source_catalog(snapshot, (source,), ArtifactStore(store.root))
    context = SequenceContext("car-project", 1, "car-timeline", 1, 10, SequenceScope(0, 9, 0), snapshot.snapshot_id)
    return directory, fixture, manifest.parent.parent / "evaluator/oracle.json", registry, store, snapshot, catalog, context


def _execute(state, run_id, *, cancellation=None, callback=None):
    directory, fixture, oracle, registry, store, snapshot, catalog, context = state
    params = {"seed_bbox": list(SEED)}
    resolved = resolve_temporal_processor(provider_id=PROVIDER, execution_definition={}, compiled_plan_digest="",
        provider_registry=registry, scope="offline_range", params=params, gap_policy="fail", direction="forward")
    spec = TemporalRunSpec(run_id, PROVIDER, snapshot, params=params, gap_policy="fail",
        source_catalog=catalog, capability_plan=resolved.capability_plan,
        project_binding=TemporalProjectBinding("car-project", 1))
    reader = create_frozen_reader(catalog, ArtifactStore(store.root))
    outcome = TemporalRunService(store).execute(run_spec=spec, reader=reader,
        read_spec=TemporalReadSpec(snapshot, reader.implementation_id), processor=resolved.processor,
        cancellation=cancellation, progress_callback=callback)
    return outcome


def _rows(store, context, run_id):
    query = SequenceResultQueryAdapter(store.query_service(), require_output_schema_presentation=True)
    return flatten_observations(query.query_context_observation_window(context, run_id,
        start_frame=0, end_frame=9, output_kind="track_observation"))


def _construction_scores(fixture, oracle_path, rows):
    expected = {row["sequence_index"]: row["visible_bbox"] for row in json.loads(oracle_path.read_bytes())["observations"]}
    scores = []
    for index in range(fixture.build_end + 1):
        eligible = [row for row in rows if row["frame_index"] == index and not row["empty"]
            and row["state"] in {"tracked", "observed", "keyframe"}
            and _source_box_contract(row["geometry"], fixture.source_size)]
        scores.append(_iou(eligible[0]["geometry"]["bbox"], expected[index]) if len(eligible) == 1 else 0.)
    return {"frames": len(scores), "mean_visible_bbox_iou": round(sum(scores) / len(scores), 4),
            "iou_035_coverage": sum(score >= .35 for score in scores) / len(scores), "per_frame_iou": scores}


def test_real_ten_frame_tracker_and_exact_published_program(real_tracking):
    directory, fixture, oracle, registry, store, snapshot, catalog, context = real_tracking
    outcome = _execute(real_tracking, "real-car-original")
    _save(directory / "execution.json", {"status": outcome.status.value, "requested": outcome.requested_count,
        "visited": outcome.visited_count, "duration_ms": outcome.duration_ms,
        "issues": [{"code": issue.code, "message": issue.message} for issue in outcome.issues]})
    assert outcome.status.value == "completed"
    assert outcome.visited_count == outcome.requested_count == 10
    original = _rows(store, context, outcome.run_id)
    _save(directory / "owner-observations.json", original)
    assert len(original) == 10
    assert original[0]["geometry"]["bbox"] == [float(value) for value in SEED]
    publication = prepare_temporal_replay(store.query_service(), outcome.run_id,
        source_store_root=store.root, artifact_store=ArtifactStore(directory / "published"))
    replay = run_published_sequence_program(publication.manifest_path, expected_digest=publication.artifact_digest,
        result_store=directory / "program-results", evidence_root=directory / "program-execution")
    _save(directory / "published-program-execution.json", replay)
    assert replay["closure_unchanged"] and replay["exit_code"] == 0
    receipt = replay["receipt"]
    assert receipt["run_id"] != outcome.run_id
    assert receipt["coverage"]["visited_count"] == receipt["coverage"]["requested_count"] == 10
    fresh_store = TemporalRunStoreService(receipt["result_store"])
    fresh = _rows(fresh_store, context, receipt["run_id"])
    original_record = store.query_service().get_run(outcome.run_id)
    fresh_record = fresh_store.query_service().get_run(receipt["run_id"])
    assert fresh_record.input_snapshot_hash == original_record.input_snapshot_hash
    assert fresh_record.config_hash == original_record.config_hash
    _save(directory / "program-observations.json", fresh)
    assert fresh[0]["geometry"]["bbox"] == original[0]["geometry"]["bbox"]
    assert [row["source_frame_ref"] for row in fresh] == [row["source_frame_ref"] for row in original]
    # Oracle is accessed only after both owner run and immutable program finish.
    identities = {index: entry.source_frame_ref.to_dict() for index, entry in enumerate(snapshot.entries)}
    metrics = {"model_invoked": False, "seed_frozen_before_evaluation": True,
        "input_sha256": fixture.input_sha256, "oracle_sha256": sha256(oracle.read_bytes()).hexdigest(),
        "construction": _construction_scores(fixture, oracle, original),
        "heldout_owner": evaluate_sequence_tracking(fixture, oracle, original, identities),
        "heldout_program": evaluate_sequence_tracking(fixture, oracle, fresh, identities),
        "replay_geometry_exact": [row["geometry"] for row in fresh] == [row["geometry"] for row in original],
        "limits": ["Ten-frame LASIESTA slice only; partial image-boundary occlusion",
                   "MIL confidence is a success flag, not an accuracy estimate",
                   "No disappearance/reacquisition or embedded model qualification"]}
    _save(directory / "qualification.json", metrics)
    print("TRACKING_QUALIFICATION=" + str(directory / "qualification.json"))
    # Use the pre-existing independent evaluator's thresholds. No parameter or
    # expected-score adjustment is allowed in response to withheld outcomes.
    assert metrics["heldout_owner"]["passed"], metrics["heldout_owner"]
    assert metrics["heldout_program"]["passed"], metrics["heldout_program"]
    # MIL's random sampling depends on OpenCV RNG state. Exact geometry is a
    # measurement, while replay guarantees frozen inputs/configuration; both
    # executions must independently meet the unchanged heldout thresholds.
    store.mark_stale(outcome.run_id, "source replaced after execution")
    with pytest.raises(ValueError, match="replay_run_not_completed"):
        prepare_temporal_replay(store.query_service(), outcome.run_id,
            source_store_root=store.root, artifact_store=ArtifactStore(directory / "stale-publication"))
    with pytest.raises(LookupError, match="stale"):
        _rows(store, context, outcome.run_id)


def test_real_tracker_cancel_releases_state_without_full_range_claim(real_tracking):
    directory, fixture, oracle, registry, store, snapshot, catalog, context = real_tracking
    token = TemporalCancellationToken()
    outcome = _execute(real_tracking, "real-car-cancelled", cancellation=token,
                       callback=lambda visited, requested: token.cancel() if visited == 2 else None)
    _save(directory / "cancellation.json", {"status": outcome.status.value, "visited": outcome.visited_count,
        "requested": outcome.requested_count, "issues": [issue.code for issue in outcome.issues]})
    assert outcome.status.value == "cancelled"
    assert 0 < outcome.visited_count < outcome.requested_count == 10
    with pytest.raises(ValueError, match="completed"):
        prepare_temporal_replay(store.query_service(), outcome.run_id,
            source_store_root=store.root, artifact_store=ArtifactStore(directory / "cancelled-publication"))
