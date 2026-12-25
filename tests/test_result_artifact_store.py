import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

import project_core.storage as artifact_store_module
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ExtraOutputRecord,
    ResultManifest,
    SourceSelection,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    join_artifact_ref,
    make_run_dir_name,
    make_selection_dir_name,
    sanitize_artifact_part,
)
from project_core.storage import ArtifactStore


def test_artifact_store_flushes_file_before_atomic_replace(
    tmp_path,
    monkeypatch,
):
    fsync_calls = []

    monkeypatch.setattr(
        artifact_store_module.os,
        "fsync",
        lambda descriptor: fsync_calls.append(descriptor),
    )

    path = ArtifactStore(tmp_path).write_bytes(
        "runs/run-1/metrics.bin",
        b"durable",
    )

    assert fsync_calls
    assert (tmp_path / path.artifact_ref).read_bytes() == b"durable"
    assert not (tmp_path / f"{path.artifact_ref}.tmp").exists()


def test_artifact_store_writes_readable_layout_files(tmp_path):
    store = ArtifactStore(tmp_path)
    layout = build_run_artifact_layout(
        selection_id="sel-1",
        source_kind="element_region",
        element_id="12",
        run_id="run-1",
        run_kind="advanced_method_flow",
        method_key="Pipeline",
        runtime="advanced_method_flow",
    )

    snapshot_record = store.write_json(
        layout.config_snapshot_ref,
        {"version": 1, "steps": [{"id": "step-1", "type": "canny"}]},
        producer="test",
    )
    mask_record = store.write_bytes(
        layout.mask_ref,
        b"\x89PNG\r\n\x1a\n",
        media_type="image/png",
        producer="test",
    )
    extra_ref = layout.extra_output_ref("contours_json")
    store.write_json(
        extra_ref,
        {"contours": [[1, 2], [3, 4]]},
        producer="test",
    )

    selection_dir_name = make_selection_dir_name(
        "sel-1",
        source_kind="element_region",
        element_id="12",
    )
    run_dir_name = make_run_dir_name(
        "run-1",
        run_kind="advanced_method_flow",
        method_key="Pipeline",
        runtime="advanced_method_flow",
        max_length=max(20, 48 - len(selection_dir_name)),
    )
    assert layout.selection_dir_ref == f"selections/{selection_dir_name}"
    assert layout.run_dir_ref == (
        f"selections/{selection_dir_name}/runs/{run_dir_name}"
    )
    assert snapshot_record.artifact_ref == (
        f"selections/{selection_dir_name}/runs/{run_dir_name}/config_snapshot.json"
    )
    assert snapshot_record.to_mapping()["artifact_ref"] == snapshot_record.artifact_ref
    assert snapshot_record.to_mapping()["content_sha256"] == snapshot_record.content_sha256
    assert snapshot_record.to_mapping()["media_type"] == "application/json"
    assert mask_record.artifact_ref.endswith("/outputs/mask.png")
    assert extra_ref.endswith("/extra/contours_json.json")
    assert store.has_artifact(layout.config_snapshot_ref) is True
    assert not hasattr(store, "has_blob")
    assert not hasattr(store, "get_blob_path")
    assert store.load_json(extra_ref) == {"contours": [[1, 2], [3, 4]]}
    assert (Path(tmp_path) / "blobs").exists() is False


def test_run_artifact_layout_compacts_long_directory_names_deterministically():
    args = {
        "selection_id": "selection-" + "s" * 180,
        "source_kind": "element_region_with_long_context_name",
        "element_id": "element-" + "e" * 120,
        "run_id": "run-" + "r" * 180,
        "run_kind": "advanced_method_flow_with_long_profile_name",
        "method_key": "Pipeline-" + "m" * 100,
        "runtime": "runtime-" + "t" * 100,
    }

    first = build_run_artifact_layout(**args)
    second = build_run_artifact_layout(**args)
    other = build_run_artifact_layout(
        **{**args, "run_id": "run-" + "x" * 180}
    )

    selection_dir = first.selection_dir_ref.rsplit("/", 1)[-1]
    run_dir = first.run_dir_ref.split("/runs/", 1)[-1]
    assert len(selection_dir) <= 28
    assert len(run_dir) <= 32
    assert len(selection_dir) + len(run_dir) <= 48
    assert first == second
    assert first.run_dir_ref != other.run_dir_ref
    assert len(first.cutout_ref) <= 104


def test_historical_verbose_cv_ids_fit_bounded_artifact_layout():
    layout = build_run_artifact_layout(
        selection_id=(
            "sel_2__63372313-ed4a-40e7-9df7-7286b7fba5cd"
            "__20260712_220603_529551"
        ),
        source_kind="element_region",
        element_id="2",
        run_id="run_cv_result__20260712_220603_529551",
        run_kind="linear_pipeline",
        method_key="Pipeline",
        runtime="linear_pipeline",
    )
    preview_ref = join_artifact_ref(
        layout.extra_dir_ref,
        "steps",
        "step_999.png",
    )

    selection_dir = layout.selection_dir_ref.rsplit("/", 1)[-1]
    run_dir = layout.run_dir_ref.split("/runs/", 1)[-1]
    assert len(selection_dir) <= 28
    assert len(selection_dir) + len(run_dir) <= 48
    assert len(preview_ref) <= 90
    assert "63372313-ed4a-40e7-9df7-7286b7fba5cd" not in preview_ref
    assert "linear_pipeline__Pipeline__linear_pipeline" not in preview_ref


def test_long_artifact_filename_keeps_extension():
    filename = sanitize_artifact_part(f"{'preview_' * 20}.png")

    assert len(filename) <= 48
    assert filename.endswith(".png")


def test_artifact_ref_join_rejects_empty_parts_instead_of_sanitizing():
    with pytest.raises(ValueError):
        join_artifact_ref("selections", "")


def test_artifact_envelope_keeps_ref_aliases_and_lifecycle(tmp_path):
    store = ArtifactStore(tmp_path)
    record = store.write_bytes(
        "features/feat_1/source_crop.png",
        b"png",
        media_type="image/png",
        producer="test",
        metadata={"feature_id": "feat_1"},
    )

    envelope = ArtifactEnvelope.from_record(
        record,
        kind="crop",
        role="source_crop",
        path="project_artifacts/features/feat_1/source_crop.png",
        size_px={"w": 10, "h": 8},
        source={"created_from_screenshot_sha256": "shot_hash"},
        lifecycle={"stale": False, "generated_at": "2026-04-26T00:00:00+00:00"},
    ).to_dict()
    restored = ArtifactEnvelope.from_dict(envelope)

    assert envelope["ref"] == "features/feat_1/source_crop.png"
    assert envelope["artifact_ref"] == envelope["ref"]
    assert envelope["mime"] == "image/png"
    assert envelope["sha256"] == record.content_sha256.removeprefix("sha256:")
    assert envelope["lifecycle"]["stale"] is False
    assert restored.artifact_ref == envelope["ref"]
    assert restored.lifecycle["generated_at"] == "2026-04-26T00:00:00+00:00"


def test_result_manifest_roundtrip_preserves_assets_first_outputs(tmp_path):
    layout = build_run_artifact_layout(
        selection_id="sel-1",
        source_kind="element_region",
        element_id="12",
        run_id="run-1",
        run_kind="advanced_method_flow",
        method_key="Pipeline",
        runtime="advanced_method_flow",
    )
    manifest = ResultManifest(
        schema_version=3,
        selections=[
            SourceSelection(
                selection_id="sel-1",
                source_kind="element_region",
                element_id="12",
                region_id="region-a",
                bbox={"x": 10, "y": 20, "w": 30, "h": 40},
                source_image_artifact_ref=layout.source_image_ref,
            )
        ],
        cv_runs=[
            CvRunRecord(
                run_id="run-1",
                selection_id="sel-1",
                run_kind="advanced_method_flow",
                method_key="Pipeline",
                runtime="advanced_method_flow",
                config_snapshot_ref=layout.config_snapshot_ref,
                metrics_ref=layout.metrics_ref,
                outputs=CvRunOutputs(
                    extra=[
                        ExtraOutputRecord(
                            kind="contours_json",
                            artifact_ref=layout.extra_output_ref("contours_json"),
                            mime="application/json",
                        )
                    ],
                    assets=[
                        ArtifactEnvelope(
                            kind="mask",
                            role="standard_output",
                            artifact_ref=layout.mask_ref,
                            mime="image/png",
                            sha256="mask-hash",
                            size_px={"w": 30, "h": 40},
                        ),
                        ArtifactEnvelope(
                            kind="grayscale",
                            role="standard_output",
                            artifact_ref=layout.grayscale_ref,
                            mime="image/png",
                        ),
                        ArtifactEnvelope(
                            kind="cutout",
                            role="standard_output",
                            artifact_ref=layout.cutout_ref,
                            mime="image/png",
                        ),
                        ArtifactEnvelope(
                            kind="contours_json",
                            role="structured_result",
                            artifact_ref=layout.extra_output_ref("contours_json"),
                            mime="application/json",
                        )
                    ],
                    primary_output_kind="cutout",
                ),
                human_note="Use this run as the confirmed mask source.",
            )
        ],
    )

    store = ArtifactStore(tmp_path)
    manifest_path = store.write_manifest(
        "result_manifest",
        manifest.to_dict(),
        expected_current_digest=None,
    )
    manifest_payload = store.load_manifest("result_manifest")
    manifest_schema = json.loads(
        Path("schemas/screph-cv-result-manifest-0.1.0.schema.json").read_text(
            encoding="utf-8",
        )
    )
    Draft202012Validator(manifest_schema).validate(manifest_payload)

    restored = ResultManifest.from_dict(manifest_payload)

    assert manifest_path.exists()
    assert manifest_payload["json_role"] == "cv_result_manifest"
    assert manifest_payload["schema_version_semver"] == "0.1.0"
    assert manifest_payload["producer"] == "Screph"
    assert manifest_payload["selections"][0]["coordinate_contract"]["space"] == "source_image_px"
    assert manifest_payload["selections"][0]["coordinate_contract"]["units"] == "px"
    assert "standard" not in manifest_payload["cv_runs"][0]["outputs"]
    assert "extra" not in manifest_payload["cv_runs"][0]["outputs"]
    assert manifest_payload["cv_runs"][0]["outputs"]["assets"][0]["ref"].endswith(
        "/outputs/mask.png"
    )
    assert manifest_payload["cv_runs"][0]["outputs"]["assets"][0]["sha256"] == "mask-hash"
    assert (
        manifest_payload["cv_runs"][0]["human_note"]
        == "Use this run as the confirmed mask source."
    )
    assert restored.schema_version == 3
    assert restored.selections[0].region_id == "region-a"
    assert restored.selections[0].source_image_artifact_ref == layout.source_image_ref
    assert restored.cv_runs[0].outputs.standard.mask_ref.endswith("/outputs/mask.png")
    assert restored.cv_runs[0].outputs.standard.grayscale_ref.endswith(
        "/outputs/grayscale.png"
    )
    assert restored.cv_runs[0].outputs.standard.cutout_ref.endswith(
        "/outputs/cutout.png"
    )
    assert restored.cv_runs[0].outputs.extra[0].artifact_ref.endswith(
        "/extra/contours_json.json"
    )
    assert restored.cv_runs[0].outputs.assets[0].kind == "mask"
    assert restored.cv_runs[0].outputs.primary_output_kind == "cutout"
    assert restored.cv_runs[0].human_note == "Use this run as the confirmed mask source."


def test_manifest_write_is_atomic_and_preserves_previous_file_on_replace_error(
    tmp_path,
    monkeypatch,
):
    store = ArtifactStore(tmp_path)
    manifest_path = store.write_manifest(
        "result_manifest",
        {"revision": 1},
        expected_current_digest=None,
    )
    original_payload = manifest_path.read_bytes()
    from project_core.safe_fs import PinnedDirectory

    original_replace = PinnedDirectory.replace_from

    failed = False

    def _fail_manifest_replace(directory, source, source_name, target_name):
        nonlocal failed
        if directory.child_path(target_name) == manifest_path and not failed:
            failed = True
            raise OSError("simulated manifest replace failure")
        return original_replace(directory, source, source_name, target_name)

    monkeypatch.setattr(PinnedDirectory, "replace_from", _fail_manifest_replace)

    try:
        store.write_manifest(
            "result_manifest",
            {"revision": 2},
            expected_current_digest=store.current_digest(
                "manifests/result_manifest.json"
            ),
        )
    except OSError as exc:
        assert str(exc) == "simulated manifest replace failure"
    else:
        raise AssertionError("Atomic manifest replacement failure was not surfaced.")

    assert manifest_path.read_bytes() == original_payload
    assert json.loads(manifest_path.read_text(encoding="utf-8")) == {"revision": 1}


def test_result_manifest_loader_ignores_legacy_output_aliases_without_assets():
    restored = ResultManifest.from_dict(
        {
            "schema_version": 3,
            "cv_runs": [
                {
                    "run_id": "run-legacy",
                    "selection_id": "sel-legacy",
                    "run_kind": "segmentation",
                    "outputs": {
                        "standard": {
                            "mask_ref": "cv/run-legacy/outputs/mask.png",
                            "cutout_ref": "cv/run-legacy/outputs/cutout.png",
                        },
                        "extra": [
                            {
                                "kind": "debug_overlay",
                                "artifact_ref": (
                                    "cv/run-legacy/extra/debug_overlay.png"
                                ),
                            }
                        ],
                    },
                }
            ],
        }
    )

    outputs = restored.cv_runs[0].outputs
    assert outputs.assets == []
    assert outputs.standard.to_dict() == {}
    assert outputs.extra == []


def test_build_config_snapshot_supports_single_method_and_pipeline_modes():
    single = build_config_snapshot(
        mode="Edges",
        applied_config={"threshold1": 50, "threshold2": 150},
    )

    assert single.run_kind == "single_method"
    assert single.to_dict()["json_role"] == "cv_config_snapshot"
    assert single.to_dict()["schema_version_semver"] == "0.1.0"
    assert single.method_key == "Edges"
    assert single.single_method_params["threshold1"] == 50
    assert single.canonical_params["threshold2"] == 150

    pipeline = build_config_snapshot(
        mode="Pipeline",
        applied_config={
            "linear_pipeline": {
                "version": 2,
                "steps": [{"id": "step-1", "type": "canny", "params": {"blur": 3}}],
            },
            "advanced_runtime_selected": True,
            "advanced_method_flow": {
                "version": 1,
                "nodes": [{"id": "node-1", "node_type": "canny"}],
                "edges": [],
            },
            "advanced_linear_export": {
                "version": 2,
                "steps": [{"id": "step-1", "type": "canny", "params": {"blur": 3}}],
            },
            "advanced_linear_export_report": {
                "schema_version": "0.2.0",
                "category": "lossless",
                "compatible": True,
                "parity_proven": True,
            },
        },
        runtime_name="advanced_method_flow",
    )

    assert pipeline.run_kind == "advanced_method_flow"
    assert pipeline.method_key == "Pipeline"
    assert pipeline.runtime == "advanced_method_flow"
    assert pipeline.linear_pipeline_spec["version"] == 2
    assert pipeline.advanced_method_flow_spec["nodes"][0]["node_type"] == "canny"
    assert pipeline.metadata["advanced_runtime_selected"] is True
    assert pipeline.metadata["advanced_linear_export"]["steps"][0]["params"]["blur"] == 3
    assert (
        pipeline.metadata["advanced_linear_export_report"]["parity_proven"]
        is True
    )
