"""Finite isolated entry point and receipt checks for owner-published replay."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import re
import runpy
import sys


def validate_saved_sequence_project(saved_receipt, compiled_artifact):
    """Read the canonical project and its graph through the production loader."""
    from screen_selector.selector.persistence.project_location import read_project_document
    from screen_selector.selector.persistence.named_graph_artifacts import load_named_graph_project_artifact
    path = Path(saved_receipt["canonical_path"]).resolve(strict=True)
    payload, digest = read_project_document(path)
    if ("sha256:" + digest != saved_receipt["canonical_sha256"]
            or payload.get("project_info", {}).get("project_id") != saved_receipt["project_id"]):
        raise ValueError("Sequence saved project no longer matches its owner receipt")
    loaded = load_named_graph_project_artifact(project_payload=payload, project_dir=str(path.parent),
        artifact_root_rel=payload.get("artifact_root", ""))
    if loaded.error or loaded.library is None:
        raise ValueError("Sequence saved graph cannot be reopened: " + loaded.error)
    exact = [item for item in loaded.library.artifacts if item.artifact_ref == compiled_artifact.artifact_ref]
    if len(exact) != 1 or exact[0] != compiled_artifact:
        raise ValueError("Sequence saved project contains another temporal graph version")
    return {"canonical_path": str(path), "canonical_sha256": saved_receipt["canonical_sha256"],
            "graph_artifact_ref": exact[0].artifact_ref, "graph_artifact_digest": exact[0].artifact_digest,
            "compiled_plan_digest": exact[0].compiled_plan_digest, "production_loader_verified": True}


def validate_sequence_receipt(receipt: dict, manifest: dict, result_store: Path) -> None:
    """Bind the driver's receipt to the fresh committed runtime result."""
    from project_core.storage import ArtifactStore
    from screen_selector.capture.application.frozen_source_catalog import canonical_bytes, verify_source_objects
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.temporal.execution_recipe import validate_temporal_execution_recipe

    fields = {"run_id", "original_run_id", "result_store", "status", "input_snapshot_hash",
              "source_catalog_digest", "authored_recipe_digest", "compiled_plan_digest", "coverage"}
    if not isinstance(receipt, dict) or set(receipt) != fields:
        raise ValueError("Sequence program receipt has invalid fields")
    run_id = receipt["run_id"]
    if (not isinstance(run_id, str) or not re.fullmatch(r"replay_[0-9a-f]{32}", run_id)
            or run_id == manifest["original_run_id"]):
        raise ValueError("Sequence program receipt does not identify a fresh replay run")
    recipe = manifest["recipe"]
    source, execution = recipe["source"], recipe["execution"]
    expected = {
        "original_run_id": manifest["original_run_id"], "status": "completed",
        "input_snapshot_hash": source["input_snapshot_hash"],
        "source_catalog_digest": source["source_catalog"]["catalog_sha256"],
        "authored_recipe_digest": execution["authored_recipe_digest"],
        "compiled_plan_digest": execution["compiled_plan_digest"],
    }
    if (any(receipt[key] != value for key, value in expected.items())
            or not isinstance(receipt["result_store"], str)
            or Path(receipt["result_store"]).resolve() != result_store.resolve()):
        raise ValueError("Sequence program receipt differs from the published manifest")
    query = TemporalRunStoreService(result_store).query_service()
    runs = query.list_runs()
    if len(runs) != 1 or runs[0].run_id != run_id:
        raise ValueError("Sequence program result store does not contain exactly one fresh run")
    record = query.get_run(run_id)
    query.validate_terminal_commit(run_id, required_indexes=("frame_locations", "result_catalog"))
    if (record.status.value != "completed" or record.stale
            or record.processor_id != recipe["processor_id"]
            or record.parameter_revision != execution["parameter_revision"]
            or record.input_snapshot_id != source["input_snapshot_id"]
            or record.config_hash != manifest["config_hash"]
            or record.input_snapshot_hash != source["input_snapshot_hash"]):
        raise ValueError("Sequence program committed record differs from the published run")
    if canonical_bytes(query.get_run_input_snapshot(run_id)) != canonical_bytes(manifest["input_snapshot"]):
        raise ValueError("Sequence program input closure changed")
    verify_source_objects(source["source_catalog"], ArtifactStore(result_store))
    config = dict(query.get_run_config(run_id))
    actual_recipe = validate_temporal_execution_recipe(config["execution_recipe"])
    if (actual_recipe["recipe_id"] != f"temporal:{run_id}"
            or config["execution_recipe_hash"] != actual_recipe["recipe_hash"]):
        raise ValueError("Sequence program fresh recipe identity is invalid")
    # Fresh run identity changes recipe_id/hash, while the executable recipe stays exact.
    recipe_fields = set(recipe) - {"recipe_id", "recipe_hash"}
    if (set(actual_recipe) != set(recipe)
            or any(canonical_bytes(actual_recipe[key]) != canonical_bytes(recipe[key]) for key in recipe_fields)):
        raise ValueError("Sequence program executed a different recipe")
    expected_config = {
        "processor_id": recipe["processor_id"], "params": recipe["provider_params"],
        "project_binding": ({"project_ref": source["project_ref"],
                             "project_generation": source["project_generation"]} if source["project_ref"] else None),
        **{key: execution[key] for key in ("gap_policy", "scope", "parameter_revision", "direction", "stride",
                                         "processing_scale", "pre_roll_frames", "post_roll_frames",
                                         "authored_recipe_digest", "compiled_plan_digest", "capability_plan", "budget")},
        "execution_definition": execution["definition"], "execution_recipe": actual_recipe,
        "execution_recipe_hash": actual_recipe["recipe_hash"],
    }
    if canonical_bytes(config) != canonical_bytes(expected_config):
        raise ValueError("Sequence program execution config changed")
    provenance = dict(query.get_run_provenance(run_id))
    expected_provenance = {
        "runtime_id": "screph.cv.temporal.sequential.v1",
        "decoder_implementation_id": source["source_catalog"]["reader_implementation_id"],
        **recipe["implementation_provenance"], "source_verification": source["source_verification"],
    }
    if canonical_bytes(provenance) != canonical_bytes(expected_provenance):
        raise ValueError("Sequence program implementation provenance changed")
    coverage = asdict(record.coverage)
    count = len(manifest["input_snapshot"]["entries"])
    if (canonical_bytes(receipt["coverage"]) != canonical_bytes(coverage)
            or coverage["requested_count"] != count or coverage["visited_count"] != count
            or coverage["gap_count"] != 0 or coverage["failed_count"] != 0):
        raise ValueError("Sequence program did not complete the exact frozen input coverage")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--program-sha256", required=True)
    parser.add_argument("--result-store", required=True)
    args = parser.parse_args()
    # -I supplies the interpreter's trusted libraries; admit only this checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from PySide6.QtCore import QCoreApplication
    from screen_selector.cv.temporal.replay import PROGRAM_BYTES, read_temporal_replay_files

    manifest = Path(args.manifest).resolve(strict=True)
    if manifest.name != "manifest.json":
        raise ValueError("Sequence program requires the original published manifest")
    files = read_temporal_replay_files(manifest, expected_digest=args.expected_digest)
    program = manifest.with_name("program.py")
    if (files["program.py"] != PROGRAM_BYTES
            or sha256(files["program.py"]).hexdigest() != args.program_sha256
            or program.read_bytes() != PROGRAM_BYTES):
        raise ValueError("Sequence program changed before execution")
    if QCoreApplication.instance() is not None:
        raise RuntimeError("Sequence program must execute without a Qt application")
    sys.argv = [str(program), "--result-store", str(Path(args.result_store).resolve())]
    runpy.run_path(str(program), run_name="__main__")
    if QCoreApplication.instance() is not None:
        raise RuntimeError("Sequence program created a Qt application")


if __name__ == "__main__":
    main()
