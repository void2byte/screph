from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time

import numpy as np
import pytest

import screen_selector.cv.result_store.store as result_store_module
from screen_selector.cv.result_store.contracts import ConfigSnapshot, ResultManifest
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNode,
    CVExecutionRecipeNodeKind,
    CVExecutionRecipeStep,
    CVRecipeInputSource,
)
from screen_selector.cv.result_store.recipe_persistence import (
    CVRecipePersistenceError,
    load_codegen_recipe_ir_from_run,
    prepare_config_snapshot_for_persistence,
)
from screen_selector.cv.result_store.store import save_result
from project_core.storage import ArtifactStore


def _recipe(*, threshold: int = 40, recipe_id: str = "recipe-a"):
    lineage = CVExecutionLineage("source:canvas", 3, 7)
    input_contract = CVExecutionRecipeInput(
        "input",
        CVRecipeInputSource.CANONICAL_SOURCE,
        "image",
        "source:canvas",
        3,
        7,
        pixel_format="uint8x3",
        color_space="bgr",
        shape=(4, 5, 3),
        dtype="uint8",
        coordinate_space="source_image_px",
        mapping_ref="identity",
    )
    return CVExecutionRecipeGraph(
        recipe_id=recipe_id,
        cv_mode="Edges",
        lineage=lineage,
        inputs=(input_contract,),
        nodes=(
            CVExecutionRecipeNode(
                "source",
                CVExecutionRecipeNodeKind.SOURCE,
                ("input",),
            ),
            CVExecutionRecipeNode(
                "main",
                CVExecutionRecipeNodeKind.METHOD,
                ("source",),
                (
                    CVExecutionRecipeStep(
                        "step-0",
                        "canny",
                        {
                            "threshold1": threshold,
                            "threshold2": threshold * 3,
                            "output_mode": ["binary"],
                        },
                        settings_scope="declared_none",
                    ),
                ),
                output_kind="mask",
            ),
        ),
        reproducibility={
            "status": "reproducible",
            "settings_scope": "descriptor_declared",
            "catalog_identity": "test-catalog:sha256:resolved",
            "issues": [],
        },
    )


def _snapshot(recipe: CVExecutionRecipeGraph) -> dict:
    return ConfigSnapshot(
        schema_version=2,
        run_kind="single_method",
        method_key="Edges",
        execution_recipe_graph=recipe.to_dict(),
        execution_recipe_hash=recipe.recipe_hash,
        reproducibility_status="reproducible",
    ).to_dict()


@pytest.mark.parametrize(
    "snapshot",
    (
        ConfigSnapshot(schema_version=2),
        ConfigSnapshot(reproducibility_status="reproducible"),
    ),
)
def test_recipe_less_snapshot_cannot_claim_current_or_reproducible(
    snapshot,
):
    with pytest.raises(CVRecipePersistenceError, match="missing"):
        prepare_config_snapshot_for_persistence(snapshot)


def test_recipe_less_snapshot_normalizes_unknown_claim_to_lineage_unknown():
    prepared = prepare_config_snapshot_for_persistence(
        ConfigSnapshot(
            schema_version=1,
            reproducibility_status="best_effort",
            execution_recipe_hash="invented",
            root_recipe_node_id="invented",
            lineage_refs={"invented": True},
        )
    )

    assert prepared.schema_version == 1
    assert prepared.reproducibility_status == "lineage_unknown"
    assert prepared.execution_recipe_hash == ""
    assert prepared.root_recipe_node_id == ""
    assert prepared.lineage_refs == {}


def test_save_result_serializes_manifest_publication(monkeypatch):
    active_calls = 0
    max_active_calls = 0
    counter_lock = threading.Lock()

    def _record_unlocked_call(*args, **kwargs):
        nonlocal active_calls, max_active_calls
        with counter_lock:
            active_calls += 1
            max_active_calls = max(max_active_calls, active_calls)
        time.sleep(0.02)
        with counter_lock:
            active_calls -= 1
        return object()

    monkeypatch.setattr(
        result_store_module,
        "_save_result_unlocked",
        _record_unlocked_call,
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                result_store_module.save_result,
                "session",
                {},
                {},
                None,
                None,
                {},
            )
            for _index in range(2)
        ]
        for future in futures:
            future.result()

    assert max_active_calls == 1


def test_save_result_manifest_failure_keeps_previous_publication(
    tmp_path,
    monkeypatch,
):
    first = save_result(
        "session",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "first", "mode_key": "first"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )
    published = first.manifest_path.read_bytes()

    def _fail_manifest(*args, **kwargs):
        raise OSError("simulated publication failure")

    monkeypatch.setattr(ArtifactStore, "write_manifest", _fail_manifest)
    with pytest.raises(OSError, match="publication failure"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "second", "mode_key": "second"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            session_dir=tmp_path,
        )

    assert first.manifest_path.read_bytes() == published
    manifest = ResultManifest.from_dict(
        json.loads(first.manifest_path.read_text(encoding="utf-8"))
    )
    assert [run.method_key for run in manifest.cv_runs] == ["first"]
    selection_dirs = list((tmp_path / "selections").iterdir())
    assert len(selection_dirs) == 1
    assert not list(
        (tmp_path / "selections").glob(
            "*/unpublished_cv_result.json"
        )
    )


def test_save_result_rejects_corrupt_output_before_publication_and_cleans_run(
    tmp_path,
    monkeypatch,
):
    original_read_bytes = ArtifactStore.read_bytes

    def _corrupt_mask(self, artifact_ref):
        payload = original_read_bytes(self, artifact_ref)
        if str(artifact_ref).endswith("/outputs/mask.png"):
            return payload + b"corrupt"
        return payload

    monkeypatch.setattr(ArtifactStore, "read_bytes", _corrupt_mask)

    with pytest.raises(RuntimeError, match="readback digest mismatch"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()
    selections = tmp_path / "selections"
    assert not selections.exists() or not list(selections.iterdir())


def test_save_result_recovers_marked_unpublished_selection(tmp_path):
    store = ArtifactStore(tmp_path)
    marker_ref = (
        "selections/abandoned/unpublished_cv_result.json"
    )
    store.write_json(
        marker_ref,
        {
            "json_role": "cv_unpublished_result",
            "schema_version": 1,
            "selection_id": "abandoned-selection",
            "run_id": "abandoned-run",
            "selection_dir_ref": "selections/abandoned",
        },
    )
    store.write_bytes("selections/abandoned/orphan.bin", b"orphan")

    save_result(
        "session",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "edges", "mode_key": "Edges"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )

    assert not (tmp_path / "selections" / "abandoned").exists()
    manifest = ResultManifest.from_dict(
        store.load_manifest("result_manifest")
    )
    assert len(manifest.cv_runs) == 1


def test_save_result_recovers_interrupted_marker_write(tmp_path):
    interrupted = tmp_path / "selections" / "interrupted"
    interrupted.mkdir(parents=True)
    (interrupted / "unpublished_cv_result.json.tmp").write_bytes(b"{")

    save_result(
        "session",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "edges", "mode_key": "Edges"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )

    assert not interrupted.exists()


def test_save_result_recovery_preserves_already_published_selection(tmp_path):
    first = save_result(
        "session",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "first", "mode_key": "first"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )
    store = ArtifactStore(tmp_path)
    manifest = ResultManifest.from_dict(
        store.load_manifest("result_manifest")
    )
    selection = manifest.selections[0]
    run = manifest.cv_runs[0]
    selection_dir = first.run_dir.parents[1]
    marker_ref = (
        f"{selection_dir.relative_to(tmp_path).as_posix()}"
        "/unpublished_cv_result.json"
    )
    store.write_json(
        marker_ref,
        {
            "json_role": "cv_unpublished_result",
            "schema_version": 1,
            "selection_id": selection.selection_id,
            "run_id": run.run_id,
            "selection_dir_ref": selection_dir.relative_to(
                tmp_path
            ).as_posix(),
        },
    )

    save_result(
        "session",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "second", "mode_key": "second"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )

    assert selection_dir.is_dir()
    assert first.meta_path.is_file()
    assert not store.resolve_ref(marker_ref).exists()
    assert len(
        ResultManifest.from_dict(
            store.load_manifest("result_manifest")
        ).cv_runs
    ) == 2


def test_save_result_rejects_extra_output_outside_current_run(tmp_path):
    with pytest.raises(ValueError, match="inside the current run"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            extra_outputs=[
                {
                    "kind": "debug",
                    "artifact_ref": "shared/debug.json",
                    "payload": {"value": 1},
                }
            ],
            session_dir=tmp_path,
        )

    assert not (tmp_path / "shared" / "debug.json").exists()
    assert not (tmp_path / "manifests" / "result_manifest.json").exists()
    selections = tmp_path / "selections"
    assert not selections.exists() or not list(selections.iterdir())


def test_save_result_rejects_duplicate_output_artifact_refs(tmp_path):
    with pytest.raises(RuntimeError, match="duplicate output artifact refs"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            extra_outputs=[
                {"kind": "debug", "payload": {"value": 1}},
                {"kind": "debug", "payload": {"value": 2}},
            ],
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()
    selections = tmp_path / "selections"
    assert not selections.exists() or not list(selections.iterdir())


def test_save_result_publishes_verified_recipe_before_completed_manifest(tmp_path):
    recipe = _recipe()
    saved = save_result(
        "session",
        {"x": 1, "y": 2, "w": 5, "h": 4, "source_image_id": "canvas"},
        {"type": "edges", "mode_key": "Edges"},
        np.full((4, 5), 255, dtype=np.uint8),
        None,
        {},
        source_image=np.zeros((4, 5, 3), dtype=np.uint8),
        config_snapshot=_snapshot(recipe),
        primary_output_kind="mask",
        session_dir=tmp_path,
    )

    manifest = ResultManifest.from_dict(
        json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    )
    run = manifest.cv_runs[0]
    assert run.status == "completed"
    assert run.execution_recipe_ref.endswith("/execution_recipe.json")
    assert run.metadata["execution_recipe_hash"] == recipe.recipe_hash
    assert run.metadata["reproducibility_status"] == "reproducible"

    store = ArtifactStore(tmp_path)
    persisted = store.load_json(run.execution_recipe_ref)
    assert persisted == recipe.to_dict()
    ir = load_codegen_recipe_ir_from_run(store, run)
    assert [node.node_id for node in ir.nodes] == ["source", "main"]
    assert ir.nodes[-1].steps[0].params["threshold1"] == 40

    run_record = json.loads(saved.meta_path.read_text(encoding="utf-8"))
    assert run_record["artifacts"]["execution_recipe_ref"] == run.execution_recipe_ref


def test_recipe_hash_mismatch_cannot_publish_manifest(tmp_path):
    recipe = _recipe()
    snapshot = _snapshot(recipe)
    snapshot["execution_recipe_hash"] = "0" * 64

    with pytest.raises(CVRecipePersistenceError, match="does not match"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            config_snapshot=snapshot,
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()


def test_recipe_readback_failure_cannot_publish_manifest(tmp_path, monkeypatch):
    recipe = _recipe()
    original_load_json = ArtifactStore.load_json

    def corrupt_recipe(self, artifact_ref):
        payload = original_load_json(self, artifact_ref)
        if str(artifact_ref).endswith("execution_recipe.json"):
            payload["nodes"][1]["steps"][0]["params"]["threshold1"] = 999
        return payload

    monkeypatch.setattr(ArtifactStore, "load_json", corrupt_recipe)
    with pytest.raises(CVRecipePersistenceError, match="readback failed"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            config_snapshot=_snapshot(recipe),
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()


def test_config_snapshot_readback_failure_cannot_publish_manifest(
    tmp_path, monkeypatch
):
    recipe = _recipe()
    original_load_json = ArtifactStore.load_json

    def corrupt_snapshot(self, artifact_ref):
        payload = original_load_json(self, artifact_ref)
        if str(artifact_ref).endswith("config_snapshot.json"):
            payload["execution_recipe_hash"] = "f" * 64
        return payload

    monkeypatch.setattr(ArtifactStore, "load_json", corrupt_snapshot)
    with pytest.raises(CVRecipePersistenceError, match="snapshot readback failed"):
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            config_snapshot=_snapshot(recipe),
            session_dir=tmp_path,
        )

    assert not (tmp_path / "manifests" / "result_manifest.json").exists()


def test_two_applied_recipes_persist_distinct_hashes_and_parameters(tmp_path):
    for threshold in (20, 80):
        recipe = _recipe(threshold=threshold, recipe_id=f"recipe-{threshold}")
        save_result(
            "session",
            {"x": 0, "y": 0, "w": 2, "h": 2},
            {"type": "edges", "mode_key": "Edges"},
            np.ones((2, 2), dtype=np.uint8),
            None,
            {},
            config_snapshot=_snapshot(recipe),
            session_dir=tmp_path,
        )

    manifest = ResultManifest.from_dict(
        json.loads(
            (tmp_path / "manifests" / "result_manifest.json").read_text(
                encoding="utf-8"
            )
        )
    )
    assert len(manifest.cv_runs) == 2
    store = ArtifactStore(tmp_path)
    persisted = [
        store.load_json(run.execution_recipe_ref) for run in manifest.cv_runs
    ]
    assert len({payload["recipe_hash"] for payload in persisted}) == 2
    assert [
        payload["nodes"][-1]["steps"][0]["params"]["threshold1"]
        for payload in persisted
    ] == [20, 80]


def test_recipe_less_archive_is_explicit_legacy_not_false_reproducible(tmp_path):
    saved = save_result(
        "legacy",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "segment_export", "mode_key": "Segmentation Segment"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        session_dir=tmp_path,
    )
    manifest = ResultManifest.from_dict(
        json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    )
    run = manifest.cv_runs[0]
    assert run.execution_recipe_ref == ""
    assert run.metadata["reproducibility_status"] == "lineage_unknown"
    snapshot = json.loads(
        (tmp_path / run.config_snapshot_ref).read_text(encoding="utf-8")
    )
    assert snapshot["schema_version"] == 1
    assert snapshot["reproducibility_status"] == "lineage_unknown"


def test_incomplete_recipe_is_saved_as_non_reproducible_and_blocked_from_codegen(
    tmp_path,
):
    lineage = CVExecutionLineage("source:unknown-format", 1, 1)
    incomplete = CVExecutionRecipeGraph(
        recipe_id="incomplete",
        cv_mode="Edges",
        lineage=lineage,
        inputs=(
            CVExecutionRecipeInput(
                "input",
                CVRecipeInputSource.CANONICAL_SOURCE,
                "image",
                "source:unknown-format",
                1,
                1,
            ),
        ),
        nodes=(
            CVExecutionRecipeNode(
                "source", CVExecutionRecipeNodeKind.SOURCE, ("input",)
            ),
            CVExecutionRecipeNode(
                "main",
                CVExecutionRecipeNodeKind.METHOD,
                ("source",),
                (CVExecutionRecipeStep("step", "canny", {"threshold1": 1}),),
            ),
        ),
    )
    saved = save_result(
        "incomplete",
        {"x": 0, "y": 0, "w": 2, "h": 2},
        {"type": "edges", "mode_key": "Edges"},
        np.ones((2, 2), dtype=np.uint8),
        None,
        {},
        config_snapshot=ConfigSnapshot(
            schema_version=2,
            method_key="Edges",
            execution_recipe_graph=incomplete.to_dict(),
        ).to_dict(),
        session_dir=tmp_path,
    )
    manifest = ResultManifest.from_dict(
        json.loads(saved.manifest_path.read_text(encoding="utf-8"))
    )
    run = manifest.cv_runs[0]
    assert run.status == "completed_non_reproducible"
    assert run.execution_recipe_ref
    assert run.metadata["reproducibility_status"] == "non_reproducible"
    with pytest.raises(CVRecipePersistenceError, match="not codegen-ready"):
        load_codegen_recipe_ir_from_run(ArtifactStore(tmp_path), run)
