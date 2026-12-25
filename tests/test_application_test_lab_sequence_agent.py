"""Independent coordinate/oracle checks; no native model qualification."""

from copy import deepcopy
from hashlib import sha256
import json

from PIL import Image
import pytest

from application_test_lab.journeys.sequence_agent_fixture import (
    evaluate_sequence_tracking, materialize_sequence_fixture, require_native_sequence_split,
)


@pytest.fixture
def sequence_case(tmp_path):
    inputs = tmp_path / "input"
    inputs.mkdir()
    frames = []
    for index in range(8):
        path = inputs / f"frame-{index:02}.png"
        Image.new("RGB", (100, 60), (index * 20, 0, 0)).save(path)
        frames.append({"sequence_index": index, "source_frame": 150 + index,
                       "path": path.name, "sha256": sha256(path.read_bytes()).hexdigest()})
    manifest = {"format": "screph.agent-sequence-input.v1", "frame_paths": [row["path"] for row in frames],
                "frames": frames, "frame_ids": [f"fixture/{i}" for i in range(8)],
                "original_indices": list(range(150, 158)), "source_size": [100, 60],
                "build_end": 3, "withheld_start": 4}
    source = inputs / "sequence.json"
    source.write_text(json.dumps(manifest), encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    fixture = materialize_sequence_fixture(source, output)
    identities = {i: {"asset_id": "fixture", "asset_revision_id": "v1", "source_frame_ordinal": i} for i in range(8)}
    oracle = {"format": "screph.agent-sequence-oracle.v1", "coordinate_space": "source_image_px",
              "bbox_format": "xywh_half_open", "evaluation_indices": [4, 7], "observations": [
                  {"sequence_index": i, "source_frame": 150 + i, "object_id": "1", "visible_bbox": [8 * i, 10, 20, 12]}
                  for i in range(8)]}
    oracle_path = tmp_path / "evaluator-only-oracle.json"
    oracle_path.write_text(json.dumps(oracle), encoding="utf-8")
    observations = [{"frame_index": i, "source_frame_ref": identities[i], "entity_ref": "car-1",
                     "output_kind": "track_mask_observation", "state": "tracked", "empty": False,
                     "geometry": {"kind": "bbox_xywh", "bbox": [8 * i, 10, 20, 12],
                                  "coordinate_space": "source_image_px", "contract": {
                                      "space": "source_image_px", "units": "px", "origin": "top_left",
                                      "image_size_px": {"width": 100, "height": 60}}}} for i in range(4, 8)]
    return fixture, oracle_path, oracle, observations, identities, source, output


def test_input_materialization_preserves_hashes_and_excludes_oracle(sequence_case):
    fixture, _oracle_path, _oracle, _rows, _ids, source, output = sequence_case
    assert fixture.input_sha256 == sha256(source.read_bytes()).hexdigest()
    assert len(fixture.frame_paths) == 8
    assert all(path.is_relative_to(output) for path in fixture.frame_paths)
    assert not tuple(output.rglob("*oracle*"))
    fixture.frame_paths[0].write_bytes(b"changed")
    # Input integrity must fail before account admission or a model request.
    source.with_name("frame-00.png").write_bytes(b"changed")
    retry = output / "retry"
    retry.mkdir()
    with pytest.raises(ValueError, match="hash changed"):
        materialize_sequence_fixture(source, retry)


@pytest.mark.parametrize("fault", ["oracle_metadata", "frame_box", "duplicate_path", "duplicate_id", "over_ten"])
def test_model_input_rejects_oracle_metadata_and_unapproved_frames(sequence_case, fault):
    _fixture, _oracle_path, _oracle, _rows, _ids, source, output = sequence_case
    manifest = json.loads(source.read_text(encoding="utf-8"))
    if fault == "oracle_metadata":
        manifest["evaluator_oracle"] = "private/oracle.json"
    elif fault == "frame_box":
        manifest["frames"][0]["visible_bbox"] = [1, 2, 3, 4]
    elif fault == "duplicate_path":
        manifest["frame_paths"][1] = manifest["frame_paths"][0]
    elif fault == "duplicate_id":
        manifest["frame_ids"][1] = manifest["frame_ids"][0]
    else:
        for key in ("frame_paths", "frames", "frame_ids", "original_indices"):
            manifest[key] += deepcopy(manifest[key][:3])
    source.write_text(json.dumps(manifest), encoding="utf-8")
    retry = output / "retry"
    retry.mkdir()
    with pytest.raises(ValueError):
        materialize_sequence_fixture(source, retry)


def test_native_split_requires_three_construction_frames_before_inference(sequence_case):
    from dataclasses import replace
    fixture = sequence_case[0]
    with pytest.raises(ValueError, match="three construction"):
        require_native_sequence_split(fixture)
    native = replace(fixture, frame_paths=fixture.frame_paths + (
        fixture.frame_paths[0].with_name("frame-08.png"), fixture.frame_paths[0].with_name("frame-09.png")),
        build_end=2, withheld_start=3)
    require_native_sequence_split(native)
    with pytest.raises(ValueError, match="exactly three"):
        require_native_sequence_split(replace(native, build_end=3, withheld_start=4))


def test_withheld_geometry_and_mask_tracker_are_scored_independently(sequence_case):
    fixture, oracle_path, _oracle, rows, identities, _source, _output = sequence_case
    result = evaluate_sequence_tracking(fixture, oracle_path, rows, identities)
    assert result["passed"] and result["frames"] == 4
    assert result["mean_visible_bbox_iou"] == 1 and result["displacement_px"] == 24
    assert result["coordinate_contract_valid"] and result["source_identities_valid"]


@pytest.mark.parametrize("fault", ["missing_contract", "wrong_size", "wrong_units", "wrong_kind", "preview_space"])
def test_tracker_labels_cannot_hide_invalid_coordinate_contract(sequence_case, fault):
    fixture, oracle_path, _oracle, rows, identities, _source, _output = sequence_case
    rows = deepcopy(rows)
    geometry = rows[0]["geometry"]
    if fault == "missing_contract":
        geometry.pop("contract")
    elif fault == "wrong_size":
        geometry["contract"]["image_size_px"] = {"width": 1024, "height": 614}
    elif fault == "wrong_units":
        geometry["contract"]["units"] = "normalized"
    elif fault == "wrong_kind":
        geometry["kind"] = "overlay"
    else:
        geometry["coordinate_space"] = "preview_px"
    result = evaluate_sequence_tracking(fixture, oracle_path, rows, identities)
    assert not result["passed"] and not result["coordinate_contract_valid"]


@pytest.mark.parametrize("fault", ["wrong_frame", "constant_box", "predicted", "ambiguous"])
def test_external_oracle_rejects_semantically_wrong_tracking(sequence_case, fault):
    fixture, oracle_path, _oracle, rows, identities, _source, _output = sequence_case
    rows = deepcopy(rows)
    if fault == "wrong_frame":
        rows[0]["source_frame_ref"] = identities[3]
    elif fault == "constant_box":
        for row in rows:
            row["geometry"]["bbox"] = [32, 10, 20, 12]
    elif fault == "predicted":
        for row in rows:
            row["state"] = "predicted"
    else:
        rows.append(deepcopy(rows[0]))
    result = evaluate_sequence_tracking(fixture, oracle_path, rows, identities)
    assert not result["passed"]
    if fault == "predicted":
        assert result["predicted_rows_excluded"] == 4 and result["mean_visible_bbox_iou"] == 0


def test_duplicate_oracle_index_is_rejected(sequence_case):
    fixture, oracle_path, oracle, rows, identities, _source, _output = sequence_case
    oracle["observations"].append(oracle["observations"][-1])
    oracle_path.write_text(json.dumps(oracle), encoding="utf-8")
    with pytest.raises(ValueError, match="Oracle frame index"):
        evaluate_sequence_tracking(fixture, oracle_path, rows, identities)


def test_program_requires_the_agents_own_completed_exact_graph_run():
    from types import SimpleNamespace
    from application_test_lab.journeys.sequence_agent import _prepared_program_artifact
    artifact = {"original_run_id": "own-run", "compiled_plan_digest": "own-graph", "artifact_ref": "manifest"}
    requests = []

    def apply(request):
        requests.append(request)
        return SimpleNamespace(output_payload={"state": "completed", "artifact": artifact})

    window = SimpleNamespace(runtime=SimpleNamespace(apply_action=apply), context=None)
    records = [{"event": "action_apply", "action_kind": "cv.sequence.prepare_replay_program", "status": "applied",
                "output_payload": {"original_run_id": "own-run", "job_id": "own-job"}}]
    result = _prepared_program_artifact(window, records, {"runtime_run_id": "own-run"},
                                        SimpleNamespace(compiled_plan_digest="own-graph"))
    assert result == artifact and len(requests) == 1
    assert requests[0].kind == "cv.sequence.replay_status" and requests[0].input_payload == {"job_id": "own-job"}


@pytest.mark.parametrize("fault", ["no_preparation", "foreign_run", "duplicate", "pending", "stale", "other_graph"])
def test_program_self_report_cannot_replace_exact_owner_receipt(fault):
    from types import SimpleNamespace
    from application_test_lab.journeys.sequence_agent import _prepared_program_artifact
    record = {"event": "action_apply", "action_kind": "cv.sequence.prepare_replay_program", "status": "applied",
              "output_payload": {"original_run_id": "own-run", "job_id": "own-job"}}
    records = [] if fault == "no_preparation" else [deepcopy(record)]
    if fault == "foreign_run":
        records[0]["output_payload"]["original_run_id"] = "foreign-run"
    if fault == "duplicate":
        records.append(deepcopy(record))
    artifact = {"original_run_id": "own-run", "compiled_plan_digest": "other" if fault == "other_graph" else "own-graph"}
    state = fault if fault in {"pending", "stale"} else "completed"
    window = SimpleNamespace(runtime=SimpleNamespace(
        apply_action=lambda _request: SimpleNamespace(output_payload={"state": state, "artifact": artifact})), context=None)
    with pytest.raises(AssertionError):
        _prepared_program_artifact(window, records, {"runtime_run_id": "own-run"},
                                   SimpleNamespace(compiled_plan_digest="own-graph"))


@pytest.mark.parametrize("indices", [None, [0, 1, 2, 3], [0, 2, 4]])
def test_code_authoring_rejects_unapproved_source_before_native_dispatch(tmp_path, indices, monkeypatch):
    from types import SimpleNamespace
    from application_test_lab.journeys.sequence_agent import _author_sequence_program
    from ide_interaction.codegen.agent_core import workspace_actions
    def forbidden(**kwargs):
        pytest.fail("Unapproved Code source must fail before native model admission")
    monkeypatch.setattr(workspace_actions, "get_codegen_llm_status", forbidden)
    inspected = None if indices is None else {"source_indices": indices}
    with pytest.raises(ValueError, match="three-frame closure"):
        next(_author_sequence_program(SimpleNamespace(), SimpleNamespace(), tmp_path, inspected))
