from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest

from application_test_lab.journeys import sequence_program_execution as execution
from application_test_lab.journeys.sequence_program_validation import validate_sequence_receipt
from screen_selector.cv.temporal.replay import PROGRAM_BYTES


@pytest.fixture
def published_replay(tmp_path):
    # Reuse the existing real short frozen-source/temporal-run publication fixture.
    from test_cv_temporal_replay import _run
    return _run(tmp_path)[3]


def _execute(tmp_path, artifact, suffix="", **kwargs):
    return execution.run_published_sequence_program(
        artifact.manifest_path, expected_digest=artifact.artifact_digest,
        result_store=tmp_path / f"program-results{suffix}",
        evidence_root=tmp_path / f"program-evidence{suffix}", **kwargs)


def test_exact_published_program_runs_in_fresh_isolated_process(tmp_path, published_replay, monkeypatch):
    commands = []
    popen = subprocess.Popen
    monkeypatch.setenv("SCREPH_TEST_CREDENTIAL", "must-not-be-inherited")

    def observe(command, **kwargs):
        commands.append((command, kwargs))
        return popen(command, **kwargs)

    monkeypatch.setattr(execution.subprocess, "Popen", observe)
    first = _execute(tmp_path, published_replay, "-first")
    second = _execute(tmp_path, published_replay, "-second")
    assert first["status"] == second["status"] == "completed"
    assert first["exit_code"] == second["exit_code"] == 0
    assert first["receipt"]["run_id"] != second["receipt"]["run_id"]
    assert first["receipt"]["original_run_id"] == "original"
    assert first["receipt"]["coverage"]["requested_count"] == 5
    assert first["receipt"]["coverage"]["visited_count"] == 5
    assert first["closure_before"] == first["closure_after"] == second["closure_after"]
    assert first["script_sha256"] == sha256(PROGRAM_BYTES).hexdigest()
    assert Path(first["program_path"]).read_bytes() == PROGRAM_BYTES
    assert json.loads(Path(first["stdout_path"]).read_text().strip().splitlines()[-1]) == first["receipt"]
    assert len(commands) == 2
    for command, options in commands:
        assert command[1] == "-I"
        assert Path(command[2]).name == "sequence_program_validation.py"
        assert "SCREPH_TEST_CREDENTIAL" not in options["env"]
        assert options["stdin"] == subprocess.DEVNULL
        assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    original = TemporalRunStoreService(tmp_path / "runs").query_service().query_run_observations("original")
    actual = TemporalRunStoreService(first["receipt"]["result_store"]).query_service().query_run_observations(first["receipt"]["run_id"])
    assert [(r.source_frame_ref, dict(r.payload)) for r in actual] == [(r.source_frame_ref, dict(r.payload)) for r in original]


@pytest.mark.parametrize("corruption", ("program", "manifest", "source", "digest"))
def test_corruption_rejected_before_dispatch(tmp_path, published_replay, monkeypatch, corruption):
    artifact = published_replay
    manifest_path = Path(artifact.manifest_path)
    manifest = json.loads(manifest_path.read_bytes())
    if corruption == "program":
        Path(artifact.program_path).write_bytes(b"raise AssertionError('must not execute')")
    elif corruption == "manifest":
        manifest["config_hash"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif corruption == "source":
        member = manifest["input_snapshot"]["source_catalog"]["assets"][0]["members"][0]
        (manifest_path.parent / member["artifact_ref"]).write_bytes(b"changed")
    else:
        from dataclasses import replace
        artifact = replace(artifact, artifact_digest="0" * 64)

    def forbidden(*args, **kwargs):
        pytest.fail("corrupt closure must be rejected before subprocess dispatch")

    monkeypatch.setattr(execution.subprocess, "Popen", forbidden)
    with pytest.raises(ValueError):
        _execute(tmp_path, artifact)
    assert not (tmp_path / "program-results").exists()


@pytest.mark.parametrize("field,value", (("original_run_id", "foreign"), ("status", "partial"),
                                         ("compiled_plan_digest", "wrong"), ("input_snapshot_hash", "wrong"),
                                         ("source_catalog_digest", "wrong"), ("run_id", "original")))
def test_receipt_cannot_claim_a_different_run(tmp_path, published_replay, field, value):
    result = _execute(tmp_path, published_replay)
    receipt = deepcopy(result["receipt"])
    receipt[field] = value
    manifest = json.loads(Path(published_replay.manifest_path).read_bytes())
    with pytest.raises(ValueError):
        validate_sequence_receipt(receipt, manifest, Path(result["receipt"]["result_store"]))


def test_completed_receipt_must_match_committed_config_and_coverage(tmp_path, published_replay):
    result = _execute(tmp_path, published_replay)
    receipt = deepcopy(result["receipt"])
    manifest = json.loads(Path(published_replay.manifest_path).read_bytes())
    destination = Path(receipt["result_store"])
    receipt["coverage"]["visited_count"] = 4
    with pytest.raises(ValueError, match="coverage"):
        validate_sequence_receipt(receipt, manifest, destination)
    receipt = result["receipt"]
    config_path = next(destination.rglob("config_snapshot.json"))
    config = json.loads(config_path.read_bytes())
    config["direction"] = "forward"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="config changed"):
        validate_sequence_receipt(receipt, manifest, destination)


@pytest.mark.parametrize("failure", ("cancelled", "timed out", "output limits"))
def test_bounded_process_is_killed_and_waited(tmp_path, published_replay, monkeypatch, failure):
    state = {"started": False, "killed": False, "waited": False}
    real_monotonic = execution.monotonic

    class HangingProcess:
        returncode = None

        def __init__(self, command, **kwargs):
            state["started"] = True
            if failure == "output limits":
                kwargs["stdout"].write(b"x" * (execution.MAX_OUTPUT_BYTES + 1))
                kwargs["stdout"].flush()

        def poll(self):
            return self.returncode

        def kill(self):
            state["killed"] = True
            self.returncode = -9

        def wait(self, timeout):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("bounded-program", timeout)
            state["waited"] = True
            return self.returncode

    monkeypatch.setattr(execution.subprocess, "Popen", HangingProcess)
    if failure == "timed out":
        monkeypatch.setattr(execution, "monotonic", lambda: real_monotonic() + (1000 if state["started"] else 0))
    with pytest.raises(RuntimeError, match=failure):
        _execute(tmp_path, published_replay, should_stop=lambda: state["started"] and failure == "cancelled")
    assert state == {"started": True, "killed": True, "waited": True}


def test_result_store_cannot_reuse_old_run(tmp_path, published_replay):
    _execute(tmp_path, published_replay)
    with pytest.raises(ValueError, match="fresh empty result store"):
        execution.run_published_sequence_program(
            published_replay.manifest_path, expected_digest=published_replay.artifact_digest,
            result_store=tmp_path / "program-results", evidence_root=tmp_path / "second-evidence")


def test_code_closure_requires_exact_authorized_source_interval(published_replay):
    inspected = execution.inspect_sequence_program(published_replay.manifest_path,
        expected_digest=published_replay.artifact_digest, expected_indices=[8, 6, 4, 2, 0])
    assert inspected["source_indices"] == [8, 6, 4, 2, 0]
    assert len(inspected["closure_hashes"]) == 7
    with pytest.raises(ValueError, match="approved interval"):
        execution.inspect_sequence_program(published_replay.manifest_path,
            expected_digest=published_replay.artifact_digest, expected_indices=[0, 1, 2])


def _manifest_for_spec(spec, provenance):
    """Owner hash-valid inputs; no processing or newly authored CV algorithm."""
    from screen_selector.capture.application.frozen_source_catalog import digest
    from screen_selector.cv.temporal.execution_recipe import build_temporal_execution_recipe
    from screen_selector.cv.temporal.replay import REPLAY_SCHEMA, _validate_manifest
    from screen_selector.cv.temporal.service import _input_snapshot_payload, stable_config_hash, stable_input_snapshot_hash
    manifest = {"schema_version": REPLAY_SCHEMA, "original_run_id": spec.run_id,
        "input_snapshot": _input_snapshot_payload(spec),
        "recipe": build_temporal_execution_recipe(spec, input_snapshot_hash=stable_input_snapshot_hash(spec),
                                                   execution_provenance=provenance),
        "config_hash": stable_config_hash(spec, provenance), "program_sha256": sha256(PROGRAM_BYTES).hexdigest()}
    manifest["artifact_digest"] = digest(manifest)
    _validate_manifest(manifest)
    return {"manifest": manifest}


@pytest.fixture
def evaluation_specs(published_replay):
    from screen_selector.capture.application.frozen_source_catalog import digest
    from screen_selector.cv.temporal.replay import _validate_manifest
    full, spec = _validate_manifest(json.loads(Path(published_replay.manifest_path).read_bytes()))
    catalog = deepcopy(full["input_snapshot"]["source_catalog"])
    snapshot = replace(spec.input_snapshot, snapshot_id="construction-snapshot", entries=spec.input_snapshot.entries[:3])
    refs = {entry.source_frame_ref.to_dict()["source_frame_ordinal"] for entry in snapshot.entries}
    for asset in catalog["assets"]:
        asset["members"] = [row for row in asset["members"] if row["source_frame_ref"]["source_frame_ordinal"] in refs]
    catalog["input_snapshot_id"] = snapshot.snapshot_id
    catalog.pop("catalog_sha256")
    catalog["catalog_sha256"] = digest(catalog)
    build = replace(spec, run_id="construction-run", input_snapshot=snapshot, source_catalog=catalog)
    return build, spec, full["recipe"]["implementation_provenance"]


def _authored_state(spec, request_revision):
    from screen_selector.cv.sequences.authoring_recipe import build_sequence_authoring_state
    from screen_selector.cv.sequences.contracts import SequenceAuthoringRequest, SequenceInputPattern, SequenceScope
    snapshot = spec.input_snapshot
    request = SequenceAuthoringRequest(request_revision=request_revision, context_digest=f"context-{request_revision}",
        project_ref="project", project_revision=1, timeline_id=snapshot.timeline_id,
        timeline_revision=snapshot.timeline_revision, source_snapshot_ref=snapshot.snapshot_id,
        scope=SequenceScope(0, len(snapshot.entries) - 1, 1), representative_frame=0,
        provider_id=spec.processor_id, method_id="activity_event", input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={})
    return build_sequence_authoring_state(request, snapshot, authoring_revision=request_revision, parameter_revision=0,
        params=spec.params, capability_plan=spec.capability_plan, execution_scope=spec.scope,
        gap_policy=spec.gap_policy, direction=spec.direction, stride=spec.stride, processing_scale=spec.processing_scale,
        pre_roll_frames=spec.pre_roll_frames, post_roll_frames=spec.post_roll_frames, live_drop_policy="reject",
        compiled_plan_digest=spec.compiled_plan_digest, execution_definition=spec.execution_definition)


def test_expanded_source_changes_authored_binding_digest_but_preserves_executable_recipe(evaluation_specs):
    build, full, provenance = evaluation_specs
    first, second = _authored_state(build, 1), _authored_state(full, 2)
    assert first.recipe_digest != second.recipe_digest
    for key in ("parameters", "method", "execution", "capability_plan", "compiled_plan_digest", "execution_definition"):
        assert first.recipe[key] == second.recipe[key]
    build = replace(build, authored_recipe_digest=first.recipe_digest)
    full = replace(full, authored_recipe_digest=second.recipe_digest)
    result = execution.require_same_sequence_recipe(_manifest_for_spec(build, provenance), _manifest_for_spec(full, provenance))
    assert result["recipe_unchanged"] and result["construction_frames"] == 3 and result["evaluation_frames"] == 5
    assert result["construction_authored_recipe_digest"] == first.recipe_digest
    assert result["replay_authored_recipe_digest"] == second.recipe_digest
    assert result["authored_recipe_digests_equal"] is False
    assert result["executable_recipe_comparison"] == "canonical_bytes_equal"


@pytest.mark.parametrize("fault", [None, "execution", "source_bytes", "source_identity", "not_prefix",
    "provider", "seed", "graph_seed", "compiled", "algorithm", "parameter_revision", "provenance", "project", "fingerprint"])
def test_evaluation_expands_only_the_source_after_recipe_freeze(evaluation_specs, fault):
    from screen_selector.capture.application.frozen_source_catalog import canonical_bytes, digest
    from screen_selector.cv.temporal.contracts import TemporalProjectBinding
    build, full, provenance = evaluation_specs
    original_provenance = deepcopy(provenance)
    if fault == "execution":
        full = replace(full, stride=full.stride + 1)
    elif fault in {"source_bytes", "fingerprint", "source_identity"}:
        catalog = json.loads(canonical_bytes(full.source_catalog))
        snapshot = full.input_snapshot
        if fault == "source_bytes":
            member = catalog["assets"][0]["members"][0]
            member.update(sha256="0" * 64, artifact_ref="source_objects/" + "0" * 64 + ".png")
        elif fault == "fingerprint":
            catalog["assets"][0]["fingerprint"]["digest"] = "0" * 64
        else:
            entries = []
            for entry in full.input_snapshot.entries:
                ref = replace(entry.source_frame_ref, asset_revision_id="foreign")
                entries.append(replace(entry, source_frame_ref=ref,
                                       timeline_placement=replace(entry.timeline_placement, source_frame_ref=ref)))
            snapshot = replace(full.input_snapshot, entries=tuple(entries))
            for asset in catalog["assets"]:
                asset["asset_revision_id"] = "foreign"
                for member in asset["members"]:
                    member["source_frame_ref"]["asset_revision_id"] = "foreign"
        catalog.pop("catalog_sha256")
        catalog["catalog_sha256"] = digest(catalog)
        full = replace(full, input_snapshot=snapshot, source_catalog=catalog)
    elif fault == "not_prefix":
        entries = tuple(replace(entry, sequence_number=index) for index, entry in enumerate(reversed(full.input_snapshot.entries)))
        full = replace(full, input_snapshot=replace(full.input_snapshot, entries=entries))
    elif fault == "provider":
        full = replace(full, processor_id="foreign-provider")
    elif fault == "seed":
        full = replace(full, params={**dict(full.params), "seed_bbox": [1, 2, 3, 4]})
    elif fault in {"graph_seed", "algorithm"}:
        definition = {"spec": {"nodes": [{"method_id": "tracker", "params": {"seed_bbox": [1, 2, 3, 4]}}]}}
        build = replace(build, execution_definition=definition)
        changed = deepcopy(definition)
        if fault == "graph_seed":
            changed["spec"]["nodes"][0]["params"]["seed_bbox"][0] += 1
        else:
            changed["spec"]["nodes"][0]["method_id"] = "changed-algorithm"
        full = replace(full, execution_definition=changed)
    elif fault == "compiled":
        full = replace(full, compiled_plan_digest="a" * 64)
    elif fault == "parameter_revision":
        full = replace(full, parameter_revision=full.parameter_revision + 1)
    elif fault == "provenance":
        provenance = {**provenance, "runtime_id": "foreign-runtime"}
    elif fault == "project":
        full = replace(full, project_binding=TemporalProjectBinding("foreign-project", 1))
    construction, replay = _manifest_for_spec(build, original_provenance), _manifest_for_spec(full, provenance)
    if fault:
        with pytest.raises(ValueError, match="Sequence evaluation changed|frozen construction prefix"):
            execution.require_same_sequence_recipe(construction, replay)
    else:
        assert execution.require_same_sequence_recipe(construction, replay)["authored_recipe_digests_equal"]


@pytest.mark.parametrize("fault", ["missing_field", "schema", "recipe_hash", "config_hash", "extra_field"])
def test_recipe_comparison_validates_owner_manifest_before_normalizing(evaluation_specs, fault):
    build, full, provenance = evaluation_specs
    construction, replay = _manifest_for_spec(build, provenance), _manifest_for_spec(full, provenance)
    manifest = replay["manifest"]
    if fault == "missing_field":
        manifest.pop("input_snapshot")
    elif fault == "schema":
        manifest["schema_version"] = "unknown"
    elif fault == "recipe_hash":
        manifest["recipe"]["recipe_hash"] = "0" * 64
    elif fault == "config_hash":
        manifest["config_hash"] = "0" * 64
    else:
        manifest["unexpected"] = True
    with pytest.raises(ValueError, match="valid owner replay manifests"):
        execution.require_same_sequence_recipe(construction, replay)


@pytest.mark.parametrize("fault", [None, "candidate", "report_only", "old_run"])
def test_generated_sequence_result_requires_committed_exact_recipe(tmp_path, published_replay, fault):
    # This qualifies the finite validator, not model authorship or Workbench UI.
    run = _execute(tmp_path, published_replay)
    inspected = execution.inspect_sequence_program(published_replay.manifest_path,
        expected_digest=published_replay.artifact_digest, expected_indices=[8, 6, 4, 2, 0])
    candidate = {"path": published_replay.program_path, "sha256": sha256(PROGRAM_BYTES).hexdigest()}
    receipt = deepcopy(run["receipt"])
    if fault == "candidate":
        candidate["sha256"] = "0" * 64
    elif fault == "old_run":
        receipt["run_id"] = receipt["original_run_id"]
    store = tmp_path / "uncommitted" if fault == "report_only" else Path(receipt["result_store"])
    output = tmp_path / "generated-receipt.json"
    output.write_text(json.dumps(receipt), encoding="utf-8")
    if fault:
        with pytest.raises(ValueError):
            execution.validate_generated_sequence_result(candidate, inspected, output, store)
    else:
        actual = execution.validate_generated_sequence_result(candidate, inspected, output, store)
        assert actual["closure_unchanged"] and actual["receipt"] == receipt


def test_saved_sequence_graph_reopens_through_production_loader(tmp_path):
    from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
    from screen_selector.selector.persistence.named_graph_artifacts import (
        NAMED_GRAPH_LIBRARY_ARTIFACT_REF, SelectorProjectNamedGraphArtifactPort)
    from tests.test_cv_named_graph_project_artifacts import _temporal_graph, _ProjectOwner
    from application_test_lab.journeys.sequence_program_validation import validate_saved_sequence_project
    from types import SimpleNamespace
    owner = _ProjectOwner(tmp_path)
    port = SelectorProjectNamedGraphArtifactPort(owner)
    graph = DefaultCVPanelRecipePort(port).publish_graph_artifact(
        panel=SimpleNamespace(pipeline_editor=SimpleNamespace(get_graph_spec=_temporal_graph)), artifact_name="Motion graph")
    state = owner.get_current_named_graph_artifact_library_state()
    project = {"json_role": "canonical_project", "project_info": {"project_id": owner.current_project_id},
        "artifact_root": owner.current_artifact_root_rel,
        "cv_named_graph_artifact_library": {"artifact_ref": NAMED_GRAPH_LIBRARY_ARTIFACT_REF,
            "content_hash": state["content_hash"], "content_digest": state["payload"]["content_digest"],
            "schema_version": state["payload"]["schema_version"], "artifact_count": 1, "revision": 1}}
    path = tmp_path / "sequence.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    receipt = {"canonical_path": str(path), "canonical_sha256": "sha256:" + sha256(path.read_bytes()).hexdigest(),
               "project_id": owner.current_project_id}
    actual = validate_saved_sequence_project(receipt, graph)
    assert actual["production_loader_verified"] and actual["graph_artifact_digest"] == graph.artifact_digest
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="owner receipt"):
        validate_saved_sequence_project(receipt, graph)


@pytest.mark.parametrize("fault", [None, "no_journal", "stale_bytes", "wrong_size", "foreign_path", "not_applied", "preexisting"])
def test_code_candidate_is_bound_to_actual_native_write_journal(tmp_path, fault):
    workspace = tmp_path / "code"
    workspace.mkdir()
    path = workspace / "sequence_replay.py"
    text = "# native turn output\n"
    path.write_bytes(text.encode("utf-8"))
    change = {"path": str(path), "change_status": "applied", "before_exists": False,
              "after_exists": True, "before_text": "", "after_text": text, "request_id": "native-request"}
    if fault == "stale_bytes":
        change["after_text"] = "# earlier output\n"
    elif fault == "wrong_size":
        change["after_text"] += " "
    elif fault == "foreign_path":
        change["path"] = str(workspace / "other.py")
    elif fault == "not_applied":
        change["change_status"] = "pending"
    elif fault == "preexisting":
        change.update(before_exists=True, before_text="# previous\n")
    payload = {} if fault == "no_journal" else {"workspace_changes": [change]}
    if fault:
        with pytest.raises(ValueError, match="journal"):
            execution.freeze_sequence_code_candidate(payload, path, workspace, tmp_path / "frozen")
    else:
        candidate = execution.freeze_sequence_code_candidate(payload, path, workspace, tmp_path / "frozen")
        assert Path(candidate["path"]).read_text() == text
        assert candidate["native_write"]["after"]["sha256_bytes"] == "sha256:" + candidate["sha256"]
        assert candidate["native_write"]["request_id"] == "native-request"
